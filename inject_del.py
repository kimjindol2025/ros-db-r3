#!/usr/bin/env python3
"""
Probe the double-state window (snapshot durable + WAL not yet truncated).
Scenario where naive replay could RESURRECT a deleted key or revert a value.

Baseline: gen1 snapshot has acct="OLD". Then committed WAL writes: acct="NEW",
then DELETE acct. So intended final state: acct ABSENT.
If snapshot captured the post-delete state (acct absent) into gen2, but WAL
(replayed on top) ... well WAL replay would re-apply set NEW then del => absent.
Let's also test the inverse: snapshot taken, THEN nothing — pure double of a
value, and a case where the WAL has an OLDER value than the snapshot to detect
stale-revert.
"""
import os, sys, subprocess, shutil, tempfile, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minidb_v2 as m

def run(stage, builder, expect_desc, expect_fn):
    d = tempfile.mkdtemp(prefix="injd_")
    try:
        builder(d)
        p = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__),"crash_child.py"), d, stage],
                           capture_output=True, text=True)
        db = m.MiniDB(d); info = db.recover()
        got = {m._dec_key(ek): v for ek, v in db.data.items()}
        ok = expect_fn(db)
        db.close()
        print("stage=%-16s killed=%-5s OK=%-5s state=%s  (%s)" % (
            stage, p.returncode == -9, ok, got, expect_desc))
        return ok
    finally:
        shutil.rmtree(d, ignore_errors=True)

# Scenario 1: set OLD -> snap(gen1) -> set NEW -> DELETE.  intended: acct absent.
def b1(d):
    db = m.MiniDB(d); db.recover()
    db.insert("acct","OLD"); db.snapshot()
    db.insert("acct","NEW"); db.delete("acct")
    db.close()
e1 = lambda db: not db.has("acct")

# Scenario 2: classic double — set V -> snap(gen1) -> set V2(committed).
# intended after any crash: acct == V2.
def b2(d):
    db = m.MiniDB(d); db.recover()
    db.insert("acct","V"); db.snapshot()
    db.insert("acct","V2")
    db.close()
e2 = lambda db: db.get("acct") == "V2"

stages = ["after_replace","after_dir_fsync","after_verify","during_truncate","none","after_temp_fsync"]
allok = True
print("--- Scenario 1: set/snap/set/DELETE, expect acct absent ---")
for s in stages:
    allok &= run(s, b1, "acct must be ABSENT", e1)
print("--- Scenario 2: set/snap/set, expect acct=V2 ---")
for s in stages:
    allok &= run(s, b2, "acct must be V2", e2)
print("ALL OK:", allok)
