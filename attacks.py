#!/usr/bin/env python3
"""Red-team attack harness against minidb.py (copied to /tmp/r3-attack)."""
import json, os, shutil, sys, tempfile, subprocess
from minidb import MiniDB

def fresh():
    d = tempfile.mkdtemp(prefix="atk_")
    return d

def banner(t):
    print("\n" + "="*70)
    print(t)
    print("="*70)

def dump_files(d):
    for n in ("data.log","data.snap"):
        p = os.path.join(d,n)
        if os.path.exists(p):
            with open(p) as f: c=f.read()
            print(f"--- {n} ({len(c)}B) ---")
            print(c if c else "(empty)")
        else:
            print(f"--- {n}: MISSING ---")

# ---------------- R1: snapshot vs truth separation ----------------
def R1():
    banner("R1: does the snapshot decouple from truth?")
    d = fresh()
    db = MiniDB(d); db.recover()
    db.insert("k", {"v":1})
    db.snapshot()
    # snapshot stored self.data BY REFERENCE? mutate live dict, re-snapshot independence
    print("snap on disk after snapshot:")
    with open(os.path.join(d,"data.snap")) as f: print("  ", f.read())
    # Now mutate the SAME in-memory dict object and inspect whether snap dict aliases data
    db.data["k"]["v"] = 999
    # take another snapshot WITHOUT going through insert (i.e. no log record)
    db.snapshot()
    with open(os.path.join(d,"data.snap")) as f: snap2=json.load(f)
    print("  after silent in-mem mutation + snapshot, snap v =", snap2["data"]["k"]["v"])
    # The real attack: in snapshot(), snap = {"data": self.data,...}. json.dump serializes
    # current state. But the value dict is the SAME object the caller may hold. Check aliasing.
    db.close(); shutil.rmtree(d)

# ---------------- R2: stale state -> falsehood ----------------
def R2():
    banner("R2: stale in-memory state producing false reads (multi-process)")
    d = fresh()
    a = MiniDB(d); a.recover()
    a.insert("x", 1)
    b = MiniDB(d); b.recover()   # b is a second 'connection'
    print("b.get(x) at open:", b.get("x"))
    a.insert("x", 2)             # writer a updates
    print("a.get(x):", a.get("x"), " b.get(x) [STALE]:", b.get("x"))
    a.close(); b.close(); shutil.rmtree(d)

# ---------------- R3: reports unknown/corruption as normal? ----------------
def R3():
    banner("R3: does recovery report corruption/partial failure as normal?")
    d = fresh()
    db = MiniDB(d); db.recover()
    db.insert("a",1); db.insert("b",2)
    db.close()
    # corrupt a MIDDLE log line (not just torn tail) into invalid JSON
    p = os.path.join(d,"data.log")
    lines = open(p).read().splitlines()
    lines.insert(1, '{"op":"set","k":"c"')   # broken JSON mid-log
    open(p,"w").write("\n".join(lines)+"\n")
    print("log now:"); dump_files(d)
    db2 = MiniDB(d)
    try:
        info = db2.recover()
        print("recover returned (claims success):", info)
        print("get a:", db2.get("a"), " get b:", db2.get("b"))
    except Exception as e:
        print("recover RAISED:", type(e).__name__, e)
    shutil.rmtree(d)

# ---------------- R4: limits (log truncate) lose info as noise ----------------
def R4():
    banner("R4: snapshot truncates log -> history/audit silently gone")
    d = fresh()
    db = MiniDB(d); db.recover()
    db.insert("k", "v1")
    db.insert("k", "v2")   # update -> 2 records of history
    db.delete("k")
    db.insert("k", "v3")
    n_before = db._log_line_count()
    db.snapshot()
    n_after = db._log_line_count()
    print(f"log lines before snapshot={n_before}, after={n_after}")
    print("history of key 'k' (set v1, set v2, del, set v3) -> recoverable after snapshot?")
    with open(os.path.join(d,"data.snap")) as f: print("  snap:", f.read())
    print("  -> only final value survives; intermediate ops gone with truncation")
    db.close(); shutil.rmtree(d)

# ---------------- R5: the documented fix as new attack face ----------------
def R5():
    banner("R5: the lsn=0 fix -> snapshot+append non-atomic data loss / double count")
    # The fix sets snap lsn=0 and truncates log. But recovery replays ALL log lines
    # because snap_lsn=0. If a snapshot is taken but log truncation is interrupted,
    # OR if snap captures state AND log still has the same records, recovery
    # double-applies. Construct: snapshot writes snap, then crash BEFORE truncate.
    d = fresh()
    db = MiniDB(d); db.recover()
    db.insert("ctr", 1)
    # simulate snapshot's first half ONLY: write snap (lsn=0) but DO NOT truncate log
    snap = {"data": db.data, "lsn": 0, "ts": 0}
    tmp = db.snap_path + ".tmp"
    with open(tmp,"w") as f: json.dump(snap,f)
    os.replace(tmp, db.snap_path)
    # crash here -- log NOT truncated. data.log still has the 'set ctr 1' record.
    db.close()
    print("after partial snapshot (snap written, log NOT truncated):")
    dump_files(d)
    db2 = MiniDB(d)
    info = db2.recover()
    print("recover ->", info)
    print("ctr value after recovery:", db2.get("ctr"))
    print("  expected ctr=1; snap base has ctr=1 AND log replays set ctr=1")
    # demonstrate the DANGER with a non-idempotent-looking sequence: del then set
    shutil.rmtree(d)
    # second scenario: del op that snapshot already folded, replayed again is harmless,
    # but a key SET in snap then DELETED in surviving log = phantom delete
    d = fresh()
    db = MiniDB(d); db.recover()
    db.insert("keep", "A")
    db.snapshot()                      # snap has keep=A, log truncated
    db.delete("keep")                  # log now: del keep
    db.insert("keep2", "B")
    # now crash & re-snapshot scenario: take snapshot (snap=keep2 only since keep deleted)
    # but suppose snapshot wrote snap then failed to truncate:
    snap = {"data": dict(db.data), "lsn":0, "ts":0}
    tmp = db.snap_path+".tmp"
    with open(tmp,"w") as f: json.dump(snap,f)
    os.replace(tmp, db.snap_path)      # snap = {keep2:B}  (keep already gone)
    # log still has: del keep, set keep2 B  (not truncated due to 'crash')
    db.close()
    print("\nscenario2 partial snapshot:")
    dump_files(d)
    db2 = MiniDB(d); info=db2.recover()
    print("recover ->", info, " state:", db2.query())
    shutil.rmtree(d)

# ---------------- R6: representation changes meaning ----------------
def R6():
    banner("R6: key representation / type / unicode / duplicate collisions")
    d = fresh()
    db = MiniDB(d); db.recover()
    # JSON keys must be strings. What if caller passes an int key?
    db.insert(1, "int-one")
    db.insert("1", "str-one")
    print("in-memory: get(1)=", db.get(1), " get('1')=", db.get("1"))
    print("in-memory keys:", list(db.data.keys()))
    db.close()
    # now recover from disk -> JSON turns int key 1 into string "1"
    db2 = MiniDB(d); db2.recover()
    print("after recovery from disk: keys =", list(db2.data.keys()))
    print("  get(1)=", db2.get(1), " get('1')=", db2.get("1"))
    print("  -> int key 1 collided with str '1' after a restart; one value lost / merged")
    db2.close(); shutil.rmtree(d)

    # unicode normalization
    d = fresh(); db = MiniDB(d); db.recover()
    k1 = "café"            # NFC: e + acute (single codepoint)
    k2 = "café"      # NFD: e + combining acute
    db.insert(k1, "nfc"); db.insert(k2, "nfd")
    print("\nunicode: distinct keys?", k1==k2, "len", len(k1), len(k2),
          " stored count:", len(db.data))
    db.close(); shutil.rmtree(d)

# ---------------- R7: recovery launders prior state ----------------
def R7():
    banner("R7: torn last log line -> recovery crashes (no quarantine) + data after it lost")
    d = fresh()
    db = MiniDB(d); db.recover()
    db.insert("a",1); db.insert("b",2); db.insert("c",3)
    db.close()
    p = os.path.join(d,"data.log")
    # simulate crash mid-append: append a partial (torn) line
    with open(p,"a") as f: f.write('{"op":"set","k":"d","v":4')  # no newline, truncated
    print("log tail torn (mid-write). Recovery:")
    db2 = MiniDB(d)
    try:
        info = db2.recover()
        print("recover ->", info)
    except Exception as e:
        print("recover RAISED:", type(e).__name__, str(e)[:80])
        print("  -> entire DB unopenable due to ONE torn tail line (a,b,c also unreachable)")
    shutil.rmtree(d)

    # R7b: crash AFTER snapshot rename, BEFORE truncate (the doc-acknowledged gap) -> double replay
    banner("R7b: crash between snapshot-rename and log-truncate")
    d = fresh(); db = MiniDB(d); db.recover()
    db.insert("bal", 100)
    db.close()
    # snapshot manually, stop before truncation
    db2 = MiniDB(d); db2.recover()
    snap = {"data": dict(db2.data), "lsn": 0, "ts": 0}
    tmp = db2.snap_path+".tmp"
    with open(tmp,"w") as f: json.dump(snap,f);
    os.replace(tmp, db2.snap_path)
    # CRASH (no truncate). log still has set bal 100.
    db2.close()
    print("snap written (bal=100), log NOT truncated:")
    dump_files(d)
    db3 = MiniDB(d); info=db3.recover()
    print("recover ->", info, " bal=", db3.get("bal"))
    print("  set is idempotent so value ok, BUT replayed count double-counts (lsn=0 trusts all log)")
    shutil.rmtree(d)

# ---------------- R8: honest self-report ----------------
def R8():
    banner("R8: does recover()'s returned info honestly reflect state?")
    d = fresh(); db = MiniDB(d); db.recover()
    db.insert("a",1); db.snapshot(); db.insert("b",2)
    db.close()
    db2=MiniDB(d); info=db2.recover()
    print("recover info:", info)
    print("  reports snap_lsn=0 (always 0 by design) -> cannot tell if snapshot existed")
    print("  reports replayed count, keys count. Does it report corruption? no field for it.")
    shutil.rmtree(d)

# ---------------- R9: long-run accumulation ----------------
def R9():
    banner("R9: long run set/del/snapshot accumulation consistency")
    d = fresh(); db = MiniDB(d); db.recover()
    import random
    random.seed(1)
    ref = {}
    for i in range(2000):
        op = random.random()
        k = "k%d" % random.randint(0,50)
        if op < 0.6:
            v = random.randint(0,1000); db.insert(k,v); ref[k]=v
        elif op < 0.8:
            db.delete(k); ref.pop(k,None)
        else:
            db.snapshot()
    db.close()
    # recover in fresh process-like instance
    db2 = MiniDB(d); db2.recover()
    got = dict(db2.data)
    print("ref keys:", len(ref), " recovered keys:", len(got))
    print("MATCH:", got == ref)
    if got != ref:
        miss = set(ref)-set(got); extra=set(got)-set(ref)
        print("  missing:", list(miss)[:5], " extra:", list(extra)[:5])
        for k in list(ref)[:200]:
            if ref.get(k)!=got.get(k):
                print("  mismatch", k, "ref",ref.get(k),"got",got.get(k)); break
    shutil.rmtree(d)

# ---------------- R10: self-refutation ----------------
def R10():
    banner("R10: refute my own hypotheses")
    # Hyp A: 'snapshot double-replays log' -> is it actually harmful for set? refute via balance via del
    print("Hyp: partial-snapshot double replay corrupts a counter modeled as set-of-new-value")
    print(" -> set is last-writer-wins/idempotent, so replaying same 'set' twice = same value.")
    print(" -> REFUTED as data corruption for pure set/get. Only 'replayed' COUNT inflates.")
    print(" -> Remains a real bug only if log has ops NOT in snap (e.g. del after snap).")
    # demonstrate the refutation concretely
    d = fresh(); db=MiniDB(d); db.recover()
    db.insert("c", 5); db.snapshot()
    # partial snapshot: write snap again w/o truncate; but log empty now anyway
    print(" log after snapshot empty?", db._log_line_count()==0)
    db.close(); shutil.rmtree(d)

if __name__=="__main__":
    fns=[R1,R2,R3,R4,R5,R6,R7,R8,R9,R10]
    sel=sys.argv[1:]
    for fn in fns:
        if not sel or fn.__name__ in sel:
            try: fn()
            except Exception as e:
                import traceback; traceback.print_exc()
