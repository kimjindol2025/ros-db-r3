#!/usr/bin/env python3
import os, sys, shutil, tempfile, json, binascii
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minidb_v2 as m

def fresh():
    d = tempfile.mkdtemp(prefix="pm_")
    db = m.MiniDB(d); db.recover()
    return d, db

print("=== P1: leftover stale .tmp does not corrupt next recover/snapshot ===")
d, db = fresh()
db.insert("x", 1); db.snapshot()
db.insert("x", 2)
# simulate a half-written tmp from a prior crashed snapshot
open(os.path.join(d, "data.snap.tmp"), "w").write('{"format":2,"crc":"deadbeef","payload":"GARBAGE')
db.close()
db2 = m.MiniDB(d); info = db2.recover()
print("  recover after stale tmp present:", db2.get("x"), "info=", {k:info[k] for k in ('snapshot','replayed','keys')})
# next snapshot should overwrite tmp cleanly
db2.snapshot()
print("  snapshot succeeded, tmp gone?", "data.snap.tmp" not in os.listdir(d), "files=", sorted(os.listdir(d)))
print("  x after re-snapshot+recover:", end=" ")
db2.close(); db3=m.MiniDB(d); db3.recover(); print(db3.get("x")); db3.close()
shutil.rmtree(d, ignore_errors=True)

print("=== P2: torn snapshot file (crc mismatch) -> recover refuses to treat as empty truth ===")
d, db = fresh()
db.insert("safe", "data"); db.snapshot(); db.insert("more","stuff")
db.close()
# corrupt the snapshot body so crc fails
raw = open(os.path.join(d,"data.snap")).read()
env = json.loads(raw); env["payload"] = env["payload"].replace("safe","SAFE")  # body changed, crc stale
open(os.path.join(d,"data.snap"),"w").write(json.dumps(env))
db2 = m.MiniDB(d); info = db2.recover()
print("  snap_status:", info["snapshot"], "| snapshot_corrupt:", info["snapshot_corrupt"])
print("  data after corrupt-snap recover:", {m._dec_key(k):v for k,v in db2.data.items()})
print("  >> DANGER if 'safe' silently lost AND no corrupt flag")
db2.close(); shutil.rmtree(d, ignore_errors=True)

print("=== P3: snapshot file truncated to 0 bytes (torn rename emulation) ===")
d, db = fresh()
db.insert("k","v"); db.snapshot(); db.insert("k2","v2"); db.close()
open(os.path.join(d,"data.snap"),"w").write("")  # 0-byte snap
db2 = m.MiniDB(d);
try:
    info = db2.recover()
    print("  recover ok, snap_status:", info["snapshot"], "data:", {m._dec_key(k):v for k,v in db2.data.items()})
except Exception as e:
    print("  recover CRASHED:", type(e).__name__, e)
db2.close(); shutil.rmtree(d, ignore_errors=True)
