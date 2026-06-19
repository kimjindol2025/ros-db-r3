#!/usr/bin/env python3
"""
Crash-injection child. Performs a real snapshot() but monkeypatches the
durability primitives so we can SIGKILL ourselves at a precise stage of the
temp -> fsync(file) -> rename -> fsync(dir) -> verify -> truncate sequence.

Usage: crash_child.py <datadir> <stage>
  stage in:
    after_temp_fsync   - kill right after temp file written+fsync'd, before replace
    after_replace      - kill right after os.replace, before dir fsync
    after_dir_fsync    - kill after dir fsync, before durability verify read
    after_verify       - kill after verify passes, before WAL truncate
    during_truncate    - kill after WAL opened "w" (emptied) but before its fsync
    none               - run snapshot fully (control)
The parent populates state first; the child only recovers + snapshots.
"""
import os, sys, signal
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minidb_v2 as m

datadir = sys.argv[1]
stage = sys.argv[2]

db = m.MiniDB(datadir)
db.recover()

# We want to crash mid-snapshot. The real snapshot() is monolithic, so we
# replay its exact sequence here but plant a hard kill (os.kill SIGKILL on self,
# uncatchable, no atexit, no buffer flush) at the requested stage.
import binascii, json, time

if not db._recovered:
    raise SystemExit("not recovered")

new_gen = db.generation + 1
body = json.dumps({"data": db.data, "generation": new_gen},
                  ensure_ascii=False, sort_keys=True)
crc = "%08x" % (binascii.crc32(body.encode("utf-8")) & 0xFFFFFFFF)
env = json.dumps({"format": m.SNAP_FORMAT, "crc": crc,
                  "ts": time.time(), "payload": body}, ensure_ascii=False)

tmp = db.snap_path + ".tmp"
with open(tmp, "w", encoding="utf-8") as fh:
    fh.write(env); fh.flush(); os.fsync(fh.fileno())

if stage == "after_temp_fsync":
    os.kill(os.getpid(), signal.SIGKILL)

os.replace(tmp, db.snap_path)

if stage == "after_replace":
    os.kill(os.getpid(), signal.SIGKILL)

db._fsync_dir(db.datadir)

if stage == "after_dir_fsync":
    os.kill(os.getpid(), signal.SIGKILL)

with open(db.snap_path, encoding="utf-8") as fh:
    check = json.loads(fh.read())
if check.get("crc") != crc:
    raise SystemExit("durability check failed")

if stage == "after_verify":
    os.kill(os.getpid(), signal.SIGKILL)

db.generation = new_gen
if db._log_fh is not None:
    db._log_fh.close(); db._log_fh = None

# Open WAL "w" => this is the destructive moment: file is now truncated to 0.
fh = open(db.log_path, "w", encoding="utf-8")
if stage == "during_truncate":
    # WAL is now empty on disk (open "w" truncates immediately) but new snapshot
    # is already durable. Kill before fsync of the emptied log.
    os.kill(os.getpid(), signal.SIGKILL)
fh.flush(); os.fsync(fh.fileno())
fh.close()
db._fsync_dir(db.datadir)
print("snapshot completed gen", db.generation)
