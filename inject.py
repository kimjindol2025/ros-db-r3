#!/usr/bin/env python3
import os, sys, subprocess, shutil, tempfile, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minidb_v2 as m

STAGES = ["after_temp_fsync", "after_replace", "after_dir_fsync",
          "after_verify", "during_truncate", "none"]

def setup(d):
    # Build durable baseline: gen1 snapshot with k=A, then a committed write k=B
    db = m.MiniDB(d); db.recover()
    db.insert("acct", "A")          # will be in gen1 snapshot
    db.snapshot()                   # gen1 durable, log truncated
    db.insert("acct", "B")          # COMMITTED write after snapshot (in WAL)
    db.insert("flag", "live")       # another committed write
    db.close()
    # invariant we demand: after ANY crash during the NEXT snapshot,
    #   acct == "B" and flag == "live"  (no committed write lost / laundered)

results = []
for stage in STAGES:
    d = tempfile.mkdtemp(prefix="inj_%s_" % stage)
    try:
        setup(d)
        # spawn child that snapshots and crashes at `stage`
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "crash_child.py"), d, stage],
                           capture_output=True, text=True)
        killed = (p.returncode == -9)
        # now recover in a fresh process
        db = m.MiniDB(d)
        info = db.recover()
        acct = db.get("acct"); flag = db.get("flag")
        intact = (acct == "B" and flag == "live")
        # double-state check: is there a stale .tmp lying around that could be
        # mistaken later? and does snapshot+log together hold each committed key
        # exactly once (no resurrection of old value)?
        files = sorted(os.listdir(d))
        v = db.verify()
        results.append({
            "stage": stage,
            "child_rc": p.returncode,
            "killed_by_sigkill": killed,
            "child_stdout": p.stdout.strip(),
            "child_stderr": p.stderr.strip()[:200],
            "recovered_acct": acct,
            "recovered_flag": flag,
            "INTACT": intact,
            "gen_inmem": db.generation,
            "snapshot_ok": v["snapshot_ok"],
            "snapshot_gen": v["snapshot_generation"],
            "log_records": v["log_records"],
            "files": files,
            "recover_info": {kk: info[kk] for kk in ("generation","snapshot","replayed","skipped_corrupt","keys")},
        })
        db.close()
    finally:
        shutil.rmtree(d, ignore_errors=True)

print(json.dumps(results, indent=2))
print("\n=== SUMMARY ===")
for r in results:
    print("%-18s killed=%-5s INTACT=%-5s acct=%-4s flag=%-5s snap_gen=%s log_recs=%s files=%s" % (
        r["stage"], r["killed_by_sigkill"], r["INTACT"], r["recovered_acct"],
        r["recovered_flag"], r["snapshot_gen"], r["log_records"],
        [f for f in r["files"]]))
