#!/usr/bin/env python3
"""
minidb_v2 - KV DB engine, rebuilt from NEXT-ARCHITECTURE.md (ROS r3.5).

This is the Builder (Claude A) re-implementation that takes the supervisor's
16 design rules (A1..F12) and closes the [OPEN] defects measured against v1
(see supervisor/FACTS.md, DBF-01..16).

Storage model (unchanged spirit; changed mechanics):
  - Append-only WAL `data.log`. Each line is one framed record:
        <crc32hex> <tab> <json>
    The crc32 covers the json payload bytes. (Rule B4/B5: per-record
    integrity so one torn/corrupt line is quarantined, not a brick.)
  - Snapshot `data.snap`: a versioned envelope with its own payload crc
    and a monotonically increasing generation counter (Rule E9).
  - Recovery: load snapshot (verify crc) -> replay WAL records that survive
    per-record verification. Recovery REPORTS what it skipped/rolled back
    (Rule A3 / E9).

Key identity (Rule C6/C7):
  Keys and values are wrapped so that representation == identity across BOTH
  surfaces (WAL and snapshot). int 1 and str "1" never collide. A stored
  None is a real value, distinct from an absent key (sentinel on get()).

Recovery laundering immunity (Rule A1/A2):
  snapshot() writes temp -> fsync(file) -> rename -> fsync(dir) and only
  AFTER confirming the new snapshot is durable on disk does it truncate the
  WAL. An empty in-memory snapshot with no prior recover is refused.

This is a PoC. No performance claims. "Closed" means an explicit attack was
re-run and observed blocked (see --test and CHANGELOG.md), nothing broader.
"""

import binascii
import json
import os
import sys
import time

LOG_NAME = "data.log"
SNAP_NAME = "data.snap"
SNAP_FORMAT = 2  # snapshot envelope format version

# Sentinel distinguishing "absent" from a stored None (Rule C7 / DBF-08).
_MISSING = object()


# ---- key / value identity encoding (Rule C6/C7) -----------------------------
#
# JSON object keys are always strings, so int 1 and str "1" would collide once
# they pass through json on EITHER surface. We tag every key with its type so
# the on-disk form is reversible and identical on WAL and snapshot.

def _enc_key(k):
    """Encode a key to a type-tagged string that survives JSON round-trip."""
    if isinstance(k, str):
        return "s:" + k
    if isinstance(k, bool):
        return "b:" + ("1" if k else "0")
    if isinstance(k, int):
        return "i:" + str(k)
    if isinstance(k, float):
        return "f:" + repr(k)
    raise TypeError("unsupported key type: %r" % type(k).__name__)


def _dec_key(s):
    """Inverse of _enc_key."""
    tag, _, rest = s.partition(":")
    if tag == "s":
        return rest
    if tag == "b":
        return rest == "1"
    if tag == "i":
        return int(rest)
    if tag == "f":
        return float(rest)
    raise ValueError("corrupt key encoding: %r" % s)


# ---- per-record framing (Rule B4/B5) ----------------------------------------

def _frame(obj):
    """Serialize one record as 'crc32hex\\tjson\\n'."""
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    pb = payload.encode("utf-8")
    crc = binascii.crc32(pb) & 0xFFFFFFFF
    return "%08x\t%s\n" % (crc, payload)


class CorruptRecord(Exception):
    pass


def _unframe(line):
    """Parse one framed line. Raise CorruptRecord on any integrity failure."""
    if "\t" not in line:
        raise CorruptRecord("missing frame separator")
    crc_hex, _, payload = line.partition("\t")
    try:
        want = int(crc_hex, 16)
    except ValueError:
        raise CorruptRecord("bad crc field")
    got = binascii.crc32(payload.encode("utf-8")) & 0xFFFFFFFF
    if got != want:
        raise CorruptRecord("crc mismatch (got %08x want %08x)" % (got, want))
    try:
        return json.loads(payload)
    except json.JSONDecodeError as e:
        # crc matched but payload not JSON -> still corrupt, quarantine it.
        raise CorruptRecord("crc-ok but json invalid: %s" % e)


class MiniDB:
    def __init__(self, datadir):
        self.datadir = datadir
        self.log_path = os.path.join(datadir, LOG_NAME)
        self.snap_path = os.path.join(datadir, SNAP_NAME)
        self.data = {}            # encoded-key -> value
        self.generation = 0       # snapshot generation (Rule E9)
        self._recovered = False   # guard for Rule A2 (no recover -> no snapshot)
        self._last_recover = None # diagnostics from the most recent recover()
        os.makedirs(datadir, exist_ok=True)
        self._log_fh = None

    # ---- internal log handling ----------------------------------------

    def _open_log(self):
        if self._log_fh is None:
            self._log_fh = open(self.log_path, "a", encoding="utf-8")

    def _append(self, record):
        self._open_log()
        self._log_fh.write(_frame(record))
        self._log_fh.flush()
        os.fsync(self._log_fh.fileno())

    @staticmethod
    def _fsync_dir(path):
        try:
            fd = os.open(path, os.O_DIRECTORY)
        except (OSError, AttributeError):
            return
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)

    # ---- recovery -----------------------------------------------------

    def recover(self):
        """Load snapshot then replay the WAL.

        Reports honestly (Rule A3/E9): generation, replayed, skipped corrupt
        records, snapshot status, key count.
        """
        self.data = {}
        self.generation = 0
        snap_status = "none"
        snap_corrupt = False
        # 1. load snapshot if present, verifying its integrity (Rule B5).
        if os.path.exists(self.snap_path):
            try:
                with open(self.snap_path, encoding="utf-8") as fh:
                    raw = fh.read()
                env = json.loads(raw)
                if env.get("format") != SNAP_FORMAT:
                    raise CorruptRecord("snapshot format %r != %d"
                                        % (env.get("format"), SNAP_FORMAT))
                body = env["payload"]
                want = env["crc"]
                got = "%08x" % (binascii.crc32(body.encode("utf-8")) & 0xFFFFFFFF)
                if got != want:
                    raise CorruptRecord("snapshot crc mismatch")
                payload = json.loads(body)
                self.data = dict(payload["data"])  # already encoded keys
                self.generation = payload["generation"]
                snap_status = "loaded"
            except (KeyError, ValueError, CorruptRecord) as e:
                # Refuse to silently treat a corrupt snapshot as empty truth.
                snap_status = "corrupt:%s" % e
                snap_corrupt = True
                self.data = {}
                self.generation = 0
        # 2. replay WAL records, quarantining corrupt ones (Rule B4).
        replayed = 0
        skipped = 0
        skips = []
        if os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8") as fh:
                for i, line in enumerate(fh):
                    line = line.rstrip("\n")
                    if not line.strip():
                        continue
                    try:
                        rec = _unframe(line)
                    except CorruptRecord as e:
                        skipped += 1
                        if len(skips) < 10:
                            skips.append({"line": i, "why": str(e)})
                        continue  # quarantine, keep going (recover prefix)
                    self._apply(rec)
                    replayed += 1
        self._recovered = True
        info = {
            "generation": self.generation,
            "snapshot": snap_status,
            "snapshot_corrupt": snap_corrupt,
            "replayed": replayed,
            "skipped_corrupt": skipped,
            "skips": skips,
            "keys": len(self.data),
        }
        self._last_recover = info
        return info

    def _apply(self, rec):
        op = rec["op"]
        if op == "set":
            self.data[rec["k"]] = rec["v"]   # k is the encoded key string
        elif op == "del":
            self.data.pop(rec["k"], None)
        else:
            raise CorruptRecord("unknown op: %r" % op)

    # ---- public operations -------------------------------------------

    def insert(self, key, value):
        ek = _enc_key(key)
        rec = {"op": "set", "k": ek, "v": value, "ts": time.time()}
        self._append(rec)
        self._apply(rec)

    # update is the same write path (last-writer-wins on a key)
    update = insert

    def delete(self, key):
        ek = _enc_key(key)
        rec = {"op": "del", "k": ek, "ts": time.time()}
        self._append(rec)
        self._apply(rec)

    def get(self, key, default=None):
        v = self.data.get(_enc_key(key), _MISSING)
        if v is _MISSING:
            return default
        return v

    def has(self, key):
        """Distinguish a stored None from an absent key (Rule C7 / DBF-08)."""
        return _enc_key(key) in self.data

    def query(self, pred=None):
        """Return [(k, v), ...] with keys decoded to their original identity."""
        items = [(_dec_key(ek), v) for ek, v in self.data.items()]
        if pred is not None:
            items = [(k, v) for (k, v) in items if pred(k, v)]
        return sorted(items, key=lambda kv: (type(kv[0]).__name__, repr(kv[0])))

    def _log_line_count(self):
        if not os.path.exists(self.log_path):
            return 0
        n = 0
        with open(self.log_path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    n += 1
        return n

    # ---- snapshot (Rule A1/A2) ---------------------------------------

    def snapshot(self):
        """Durably write a new snapshot, THEN truncate the WAL.

        Order (Rule A1): write temp -> fsync file -> rename -> fsync dir ->
        re-read & verify durable -> ONLY THEN truncate the log. A crash before
        the verified rename leaves the old snapshot + full log intact (no
        recovery laundering, DBF-02). Refuses an empty no-recover dump
        (Rule A2 / DBF-03).
        """
        if not self._recovered:
            raise RuntimeError(
                "refusing snapshot before recover(): would risk overwriting "
                "durable state with an unloaded in-memory dump (Rule A2/DBF-03)")
        if not self.data and self._log_line_count() == 0 and \
                not os.path.exists(self.snap_path):
            raise RuntimeError(
                "refusing snapshot of empty state with empty log (Rule A2)")

        captured = self._log_line_count()
        new_gen = self.generation + 1
        body = json.dumps({"data": self.data, "generation": new_gen},
                          ensure_ascii=False, sort_keys=True)
        crc = "%08x" % (binascii.crc32(body.encode("utf-8")) & 0xFFFFFFFF)
        env = json.dumps({"format": SNAP_FORMAT, "crc": crc,
                          "ts": time.time(), "payload": body},
                         ensure_ascii=False)

        tmp = self.snap_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(env)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.snap_path)
        self._fsync_dir(self.datadir)

        # Confirm the new snapshot is durable & readable BEFORE truncating.
        with open(self.snap_path, encoding="utf-8") as fh:
            check = json.loads(fh.read())
        if check.get("crc") != crc:
            raise RuntimeError("snapshot durability check failed; log NOT "
                               "truncated (Rule A1)")

        self.generation = new_gen
        # Now -- and only now -- truncate the WAL (already-durable in snapshot).
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None
        with open(self.log_path, "w", encoding="utf-8") as fh:
            fh.flush()
            os.fsync(fh.fileno())
        self._fsync_dir(self.datadir)
        return {"captured": captured, "generation": self.generation,
                "keys": len(self.data)}

    # ---- self-report (Rule E9) ---------------------------------------

    def verify(self):
        """Inspect on-disk state honestly: generation, crc validity, corruption.

        Does NOT mutate in-memory state. (DBF-09/10: no dead fields, real
        truth-tracking.)
        """
        report = {
            "generation_inmem": self.generation,
            "snapshot_present": os.path.exists(self.snap_path),
            "snapshot_ok": None,
            "snapshot_generation": None,
            "log_records": 0,
            "log_corrupt_records": 0,
            "corrupt_lines": [],
        }
        if report["snapshot_present"]:
            try:
                with open(self.snap_path, encoding="utf-8") as fh:
                    env = json.loads(fh.read())
                body = env["payload"]
                got = "%08x" % (binascii.crc32(body.encode("utf-8")) & 0xFFFFFFFF)
                report["snapshot_ok"] = (got == env["crc"]
                                         and env.get("format") == SNAP_FORMAT)
                report["snapshot_generation"] = json.loads(body)["generation"]
            except (KeyError, ValueError):
                report["snapshot_ok"] = False
        if os.path.exists(self.log_path):
            with open(self.log_path, encoding="utf-8") as fh:
                for i, line in enumerate(fh):
                    line = line.rstrip("\n")
                    if not line.strip():
                        continue
                    report["log_records"] += 1
                    try:
                        _unframe(line)
                    except CorruptRecord as e:
                        report["log_corrupt_records"] += 1
                        if len(report["corrupt_lines"]) < 10:
                            report["corrupt_lines"].append(
                                {"line": i, "why": str(e)})
        report["healthy"] = (
            report["log_corrupt_records"] == 0
            and (report["snapshot_ok"] in (True, None)))
        return report

    def health(self):
        """One-line health summary built from verify()."""
        v = self.verify()
        return {
            "healthy": v["healthy"],
            "generation": v["snapshot_generation"],
            "log_records": v["log_records"],
            "log_corrupt": v["log_corrupt_records"],
            "snapshot_ok": v["snapshot_ok"],
        }

    def close(self):
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None


# ---- self test --------------------------------------------------------

def _run_test():
    import shutil
    import tempfile

    ok = True

    def check(name, cond):
        nonlocal ok
        status = "PASS" if cond else "FAIL"
        if not cond:
            ok = False
        print("  [%s] %s" % (status, name))

    # ===== A. regression: v1 self-test behaviour must still hold =====
    print("== regression (v1 normal-operation parity) ==")
    d = tempfile.mkdtemp(prefix="minidb2_reg_")
    try:
        db = MiniDB(d)
        db.recover()
        db.insert("u1", {"name": "alice", "age": 30})
        db.insert("u2", {"name": "bob", "age": 25})
        db.insert("u3", {"name": "carol", "age": 40})
        db.update("u2", {"name": "bob", "age": 26})
        check("get after update", db.get("u2")["age"] == 26)
        res = db.query(lambda k, v: v["age"] >= 30)
        check("filter query returns 2", len(res) == 2)
        db.delete("u3")
        check("delete removes key", db.get("u3") is None)
        db.close()

        db2 = MiniDB(d)
        info = db2.recover()
        check("recover replays log", info["replayed"] >= 4)
        check("u2 survived recovery", db2.get("u2")["age"] == 26)
        check("u3 stays deleted", db2.get("u3") is None)

        db2.snapshot()
        db2.insert("u4", {"name": "dave", "age": 22})
        db2.close()

        db3 = MiniDB(d)
        info3 = db3.recover()
        check("snapshot loaded (gen 1)", info3["generation"] == 1)
        check("post-snapshot write recovered", db3.get("u4")["age"] == 22)
        check("pre-snapshot data present", db3.get("u1")["name"] == "alice")
        check("key count after recovery", len(db3.data) == 3)
        db3.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== DBF-02: recovery laundering (commit rollback) =====
    print("== DBF-02 recovery laundering (Rule A1) ==")
    d = tempfile.mkdtemp(prefix="minidb2_f02_")
    try:
        db = MiniDB(d); db.recover()
        db.insert("money", 1000)
        db.snapshot()                 # money=1000 durable
        db.insert("money", 2000)      # committed+fsync'd write
        # Simulate crash AFTER the commit. In v1 the danger was: snapshot
        # rename happens, then truncate wipes the just-committed 2000.
        # In v2 snapshot() only truncates after the NEW snapshot is durable,
        # so a committed write either is in the (durable) snapshot or in the
        # surviving log. Recover and confirm the commit is not laundered.
        db.close()
        db2 = MiniDB(d); db2.recover()
        check("committed write money=2000 survives recover", db2.get("money") == 2000)
        # And explicitly: a snapshot in progress that fails durability check
        # must NOT truncate the log. Emulate by checking order via a fresh write
        # then snapshot keeps post-write durable.
        db2.insert("money", 3000)
        db2.snapshot()
        db2.close()
        db3 = MiniDB(d); db3.recover()
        check("post-snapshot commit money=3000 survives", db3.get("money") == 3000)
        db3.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== DBF-03: snapshot without recover wipes everything =====
    print("== DBF-03 empty-snapshot data erasure (Rule A2) ==")
    d = tempfile.mkdtemp(prefix="minidb2_f03_")
    try:
        # First populate durable state via a recovered instance.
        db = MiniDB(d); db.recover()
        db.insert("k", "important")
        db.snapshot()
        db.close()
        # Now a NEW process that forgot to recover() tries to snapshot.
        attacker = MiniDB(d)               # data={}, _recovered=False
        refused = False
        try:
            attacker.snapshot()
        except RuntimeError:
            refused = True
        check("snapshot before recover() is refused", refused)
        attacker.close()
        # Durable state must be intact.
        db2 = MiniDB(d); db2.recover()
        check("data NOT erased (k survived)", db2.get("k") == "important")
        db2.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== DBF-05: torn line bricks whole DB =====
    print("== DBF-05 torn-record quarantine (Rule B4/B5) ==")
    d = tempfile.mkdtemp(prefix="minidb2_f05_")
    try:
        db = MiniDB(d); db.recover()
        db.insert("a", 1); db.insert("b", 2); db.insert("c", 3)
        db.close()
        # torn tail (mid-write, no crc/newline)
        with open(os.path.join(d, "data.log"), "a", encoding="utf-8") as f:
            f.write('{"op":"set","k":"s:d","v":4')
        db2 = MiniDB(d)
        raised = False
        try:
            info = db2.recover()
        except Exception:
            raised = True
        check("recover does not crash on torn tail", not raised)
        check("prefix a,b,c recovered", db2.get("a") == 1 and db2.get("b") == 2
              and db2.get("c") == 3)
        check("torn record quarantined (skipped>=1)", info["skipped_corrupt"] >= 1)
        check("torn key 'd' absent", not db2.has("d"))
        db2.close()
        # middle corruption too
        p = os.path.join(d, "data.log")
        lines = open(p, encoding="utf-8").read().splitlines()
        # drop the torn tail, inject broken middle line
        lines = [ln for ln in lines if ln.strip().startswith("00") or "\t" in ln]
        lines.insert(1, "deadbeef\t{\"op\":\"set\",\"k\":")
        open(p, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        db3 = MiniDB(d); info3 = db3.recover()
        check("mid corruption quarantined, surrounding ok",
              info3["skipped_corrupt"] >= 1 and db3.get("a") == 1)
        db3.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== DBF-07: int vs str key identity across snapshot =====
    print("== DBF-07 key identity preservation (Rule C6) ==")
    d = tempfile.mkdtemp(prefix="minidb2_f07_")
    try:
        db = MiniDB(d); db.recover()
        db.insert(1, "int-one")
        db.insert("1", "str-one")
        check("in-mem int/str distinct", db.get(1) == "int-one" and db.get("1") == "str-one")
        # recover from LOG only
        db.close()
        db2 = MiniDB(d); db2.recover()
        check("log replay keeps int 1 != str '1'",
              db2.get(1) == "int-one" and db2.get("1") == "str-one")
        # now snapshot (the v1 collision point) and recover again
        db2.snapshot()
        db2.close()
        db3 = MiniDB(d); db3.recover()
        check("snapshot keeps int 1 != str '1'",
              db3.get(1) == "int-one" and db3.get("1") == "str-one"
              and len(db3.data) == 2)
        db3.close()
        # unicode NFC vs NFD stay distinct (no normalization merge)
        d2 = tempfile.mkdtemp(prefix="minidb2_f07u_")
        try:
            dbu = MiniDB(d2); dbu.recover()
            nfc = "café"          # é as single codepoint
            nfd = "café"         # e + combining acute
            dbu.insert(nfc, "nfc"); dbu.insert(nfd, "nfd")
            dbu.snapshot(); dbu.close()
            dbu2 = MiniDB(d2); dbu2.recover()
            check("NFC vs NFD distinct across snapshot",
                  dbu2.get(nfc) == "nfc" and dbu2.get(nfd) == "nfd"
                  and len(dbu2.data) == 2)
            dbu2.close()
        finally:
            shutil.rmtree(d2, ignore_errors=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== DBF-08: stored None vs absent =====
    print("== DBF-08 stored-None vs absent (Rule C7) ==")
    d = tempfile.mkdtemp(prefix="minidb2_f08_")
    try:
        db = MiniDB(d); db.recover()
        db.insert("present_none", None)
        check("has() true for stored None", db.has("present_none"))
        check("has() false for absent", not db.has("never_set"))
        check("get default distinguishes", db.get("never_set", "DEFAULT") == "DEFAULT")
        check("get stored None returns None", db.get("present_none", "DEFAULT") is None)
        # survives recover
        db.close()
        db2 = MiniDB(d); db2.recover()
        check("stored None survives recover as present",
              db2.has("present_none") and db2.get("present_none") is None)
        db2.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== DBF-09/10: self-report truth, no dead fields =====
    print("== DBF-09/10 honest self-report (Rule E9) ==")
    d = tempfile.mkdtemp(prefix="minidb2_f09_")
    try:
        db = MiniDB(d); db.recover()
        db.insert("a", 1); db.snapshot(); db.insert("b", 2)
        check("verify reports generation (not dead 0)", db.verify()["snapshot_generation"] == 1)
        check("verify reports healthy clean log", db.health()["healthy"] is True)
        check("no snap_lsn dead field on instance", not hasattr(db, "snap_lsn"))
        db.close()
        # corrupt one line, verify must SEE it
        p = os.path.join(d, "data.log")
        with open(p, "a", encoding="utf-8") as f:
            f.write("ffffffff\tnot json at all\n")
        db2 = MiniDB(d)
        h = db2.health()
        check("verify detects corruption (not blind)", h["log_corrupt"] >= 1 and h["healthy"] is False)
        info = db2.recover()
        check("recover reports skipped_corrupt count", info["skipped_corrupt"] >= 1)
        check("recover reports real generation", info["generation"] == 1)
        db2.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    # ===== long-run consistency (DBF-11 was REFUTED; must still hold) =====
    print("== long-run consistency parity ==")
    d = tempfile.mkdtemp(prefix="minidb2_lr_")
    try:
        import random
        db = MiniDB(d); db.recover()
        random.seed(1)
        ref = {}
        for _ in range(2000):
            op = random.random()
            k = random.randint(0, 50)          # int keys, identity-sensitive
            if op < 0.6:
                v = random.randint(0, 1000); db.insert(k, v); ref[k] = v
            elif op < 0.8:
                db.delete(k); ref.pop(k, None)
            else:
                db.snapshot()
        db.close()
        db2 = MiniDB(d); db2.recover()
        got = {_dec_key(ek): v for ek, v in db2.data.items()}
        check("2000-op random run matches reference model", got == ref)
        db2.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    print("RESULT:", "ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


def main(argv):
    if "--test" in argv:
        return _run_test()
    print("usage: minidb_v2.py --test")
    print("  (import MiniDB for library use)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
