#!/usr/bin/env python3
"""
minidb - a minimal key-value DB engine PoC.

Storage model:
  - Append-only log of operations (the WAL). Each line is one JSON record.
  - Periodic snapshot: full dump of the in-memory dict to a snapshot file,
    after which the log can be truncated.
  - Recovery: load latest snapshot (if any), then replay log records that
    came after the snapshot.

Values are stored as a single table of key -> value (value is any JSON type).

This is a PoC. It demonstrates the flow; it makes no safety/performance claims.
"""

import json
import os
import sys
import time

LOG_NAME = "data.log"
SNAP_NAME = "data.snap"


class MiniDB:
    def __init__(self, datadir):
        self.datadir = datadir
        self.log_path = os.path.join(datadir, LOG_NAME)
        self.snap_path = os.path.join(datadir, SNAP_NAME)
        self.data = {}          # key -> value
        self.snap_lsn = 0       # number of log records captured by the snapshot
        os.makedirs(datadir, exist_ok=True)
        self._log_fh = None

    # ---- internal log handling ----------------------------------------

    def _open_log(self):
        if self._log_fh is None:
            self._log_fh = open(self.log_path, "a")

    def _append(self, record):
        self._open_log()
        self._log_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._log_fh.flush()
        os.fsync(self._log_fh.fileno())

    # ---- recovery -----------------------------------------------------

    def recover(self):
        """Load snapshot then replay the log to rebuild in-memory state."""
        self.data = {}
        self.snap_lsn = 0
        # 1. load snapshot if present
        if os.path.exists(self.snap_path):
            with open(self.snap_path) as fh:
                snap = json.load(fh)
            self.data = snap["data"]
            self.snap_lsn = snap["lsn"]
        # 2. replay log records beyond snapshot lsn
        replayed = 0
        if os.path.exists(self.log_path):
            with open(self.log_path) as fh:
                for i, line in enumerate(fh):
                    line = line.strip()
                    if not line:
                        continue
                    if i < self.snap_lsn:
                        continue  # already in snapshot
                    rec = json.loads(line)
                    self._apply(rec)
                    replayed += 1
        return {"snap_lsn": self.snap_lsn, "replayed": replayed,
                "keys": len(self.data)}

    def _apply(self, rec):
        op = rec["op"]
        if op == "set":
            self.data[rec["k"]] = rec["v"]
        elif op == "del":
            self.data.pop(rec["k"], None)
        else:
            raise ValueError("unknown op: %r" % op)

    # ---- public operations -------------------------------------------

    def insert(self, key, value):
        rec = {"op": "set", "k": key, "v": value, "ts": time.time()}
        self._append(rec)
        self._apply(rec)

    # update is the same write path (last-writer-wins on a key)
    update = insert

    def delete(self, key):
        rec = {"op": "del", "k": key, "ts": time.time()}
        self._append(rec)
        self._apply(rec)

    def get(self, key):
        return self.data.get(key)

    def query(self, pred=None):
        """Return [(k, v), ...]. pred is a function (k, v) -> bool."""
        items = self.data.items()
        if pred is not None:
            items = [(k, v) for (k, v) in items if pred(k, v)]
        else:
            items = list(items)
        return sorted(items)

    def _log_line_count(self):
        if not os.path.exists(self.log_path):
            return 0
        n = 0
        with open(self.log_path) as fh:
            for line in fh:
                if line.strip():
                    n += 1
        return n

    def snapshot(self):
        """Dump current state, then truncate the log.

        Because the log is truncated, the snapshot's lsn is 0: a later
        recovery replays the (now fresh) log from its first line.
        """
        captured = self._log_line_count()  # lines folded into this snapshot
        snap = {"data": self.data, "lsn": 0, "ts": time.time()}
        tmp = self.snap_path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(snap, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.snap_path)
        # truncate the log now that it is captured in the snapshot
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None
        open(self.log_path, "w").close()
        self.snap_lsn = 0  # log is now empty; future replays start at line 0
        return {"captured": captured, "keys": len(self.data)}

    def close(self):
        if self._log_fh is not None:
            self._log_fh.close()
            self._log_fh = None


# ---- self test --------------------------------------------------------

def _run_test():
    import shutil
    import tempfile

    d = tempfile.mkdtemp(prefix="minidb_test_")
    ok = True

    def check(name, cond):
        nonlocal ok
        status = "PASS" if cond else "FAIL"
        if not cond:
            ok = False
        print("  [%s] %s" % (status, name))

    try:
        # phase 1: insert + update + query
        db = MiniDB(d)
        db.recover()
        db.insert("u1", {"name": "alice", "age": 30})
        db.insert("u2", {"name": "bob", "age": 25})
        db.insert("u3", {"name": "carol", "age": 40})
        db.update("u2", {"name": "bob", "age": 26})  # update
        check("get after update", db.get("u2")["age"] == 26)
        res = db.query(lambda k, v: v["age"] >= 30)
        check("filter query returns 2", len(res) == 2)
        db.delete("u3")
        check("delete removes key", db.get("u3") is None)
        db.close()

        # phase 2: recovery from log only (no snapshot yet)
        db2 = MiniDB(d)
        info = db2.recover()
        check("recover replays log", info["replayed"] >= 4)
        check("u2 survived recovery", db2.get("u2")["age"] == 26)
        check("u3 stays deleted", db2.get("u3") is None)

        # phase 3: snapshot then more writes
        db2.snapshot()
        db2.insert("u4", {"name": "dave", "age": 22})
        db2.close()

        # phase 4: recover from snapshot + tail log
        db3 = MiniDB(d)
        info3 = db3.recover()
        check("snapshot lsn loaded", info3["snap_lsn"] == 0)  # log truncated
        check("post-snapshot write recovered", db3.get("u4")["age"] == 22)
        check("pre-snapshot data present", db3.get("u1")["name"] == "alice")
        check("key count after recovery", len(db3.data) == 3)
        db3.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

    print("RESULT:", "ALL PASS" if ok else "SOME FAILED")
    return 0 if ok else 1


# ---- cli demo ---------------------------------------------------------

def _demo(datadir):
    db = MiniDB(datadir)
    info = db.recover()
    print("recover ->", info)
    return db


def main(argv):
    if "--test" in argv:
        return _run_test()
    print("usage: minidb.py --test")
    print("  (import MiniDB for library use; see README/demo.py)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
