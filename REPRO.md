# REPRO.md — copy-paste reproduction

All commands run on a **copy** of the target, never the repo's live data.

## 0. Sandbox + baseline (proves attacks sit on top of a green self-test)
```bash
mkdir -p /tmp/r3-attack
cp /root/kim/ros-db-r3/minidb.py /root/kim/ros-db-r3/demo.py \
   /root/kim/ros-db-r3/attacks.py /tmp/r3-attack/
cd /tmp/r3-attack
python3 minidb.py --test        # -> RESULT: ALL PASS  (10/10)
```

## 1. Run all attacks
```bash
cd /tmp/r3-attack
python3 attacks.py              # runs R1..R10, prints evidence per section
```

## 2. Run one attack
```bash
cd /tmp/r3-attack
python3 attacks.py R6           # any of R1 R2 R3 R4 R5 R6 R7 R8 R9 R10
```

## 3. R6 — int/str key collision on snapshot (strongest, standalone)
```bash
cd /tmp/r3-attack
python3 - <<'PY'
import json, os, tempfile, shutil
from minidb import MiniDB
d = tempfile.mkdtemp()
db = MiniDB(d); db.recover()
db.insert(1, "int-one"); db.insert("1", "str-one")
print("in-mem keys:", list(db.data.keys()))          # [1, '1'] distinct
db.close()
db2 = MiniDB(d); db2.recover()
print("after LOG replay:", db2.data)                 # {1:'int-one','1':'str-one'} both kept
db2.snapshot()
print("snap on disk:", open(os.path.join(d,"data.snap")).read())  # duplicate "1" key
db3 = MiniDB(d); db3.recover()
print("after SNAP recover:", db3.data)               # {'1':'str-one'} -> ONE KEY LOST
shutil.rmtree(d)
PY
```
Expected: the int key `1` is silently lost after snapshot+recover (only `'1'`
survives). Restart outcome depends on whether a snapshot happened.

## 4. R7b — committed write rolled back by truncate/snapshot non-atomicity
```bash
cd /tmp/r3-attack
python3 - <<'PY'
import os, tempfile, shutil
from minidb import MiniDB
d = tempfile.mkdtemp()
db = MiniDB(d); db.recover()
db.insert("money", 1000); db.snapshot()   # snap=1000, log empty
db.insert("money", 2000)                  # durable write to log
# simulate crash: log truncated but new snapshot lost
db._log_fh.close(); db._log_fh = None
open(db.log_path, "w").close()            # truncate (the 2000 update lived only here)
db.close()
db2 = MiniDB(d); db2.recover()
print("money after recovery:", db2.get("money"))   # 1000 -> the 2000 commit is GONE
shutil.rmtree(d)
PY
```

## 5. R7a — one torn tail line bricks the whole DB
```bash
cd /tmp/r3-attack
python3 - <<'PY'
import os, tempfile, shutil
from minidb import MiniDB
d = tempfile.mkdtemp()
db = MiniDB(d); db.recover()
db.insert("a",1); db.insert("b",2); db.insert("c",3); db.close()
with open(os.path.join(d,"data.log"),"a") as f:
    f.write('{"op":"set","k":"d","v":4')   # torn mid-append, no newline
db2 = MiniDB(d)
try:
    db2.recover()
except Exception as e:
    print("recover RAISED:", type(e).__name__, "-> a,b,c also unreachable")
shutil.rmtree(d)
PY
```

## 6. Cleanup
```bash
rm -rf /tmp/r3-attack
```
