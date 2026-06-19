# REPRO-v2.md — copy-paste reproduction (Claude B vs minidb_v2)

All commands on a **copy**, never repo live data.

## 0. Sandbox + green baseline
```bash
rm -rf /tmp/r35b && mkdir -p /tmp/r35b
cp /root/kim/ros-db-r3/minidb_v2.py /root/kim/ros-db-r3/crash_child.py \
   /root/kim/ros-db-r3/inject.py /root/kim/ros-db-r3/inject_del.py \
   /root/kim/ros-db-r3/reattack.py /root/kim/ros-db-r3/probe_misc.py /tmp/r35b/
cd /tmp/r35b
python3 minidb_v2.py --test     # -> RESULT: ALL PASS  (33 checks)
```

## 1. Snapshot crash-injection (DBF-02, headline) — all stages FIXED
```bash
python3 inject.py        # SUMMARY: every stage INTACT=True acct=B flag=live
python3 inject_del.py    # double-state delete/resurrect: ALL OK True
```
Defense holds because recovery = snapshot-load + idempotent WAL replay; the
double-state window between `replace` and `truncate` re-applies the same
last-writer-wins ops.

## 2. Independent DBF re-attacks
```bash
python3 reattack.py
```
Expected output (abridged):
```
### DBF-03 ###
  [FIXED] refused: refusing snapshot before recover() ...
  [REPRODUCED] in-mem wipe -> snapshot ERASED durable data! real= None   <- P-03-A
### DBF-05 ###
  [REPRODUCED] recover crashed: UnicodeDecodeError ...                     <- P-03-B (binary torn)
### DBF-05b ###
  [REPRODUCED] unknown op crashed recover: CorruptRecord unknown op       <- P-03-B (unknown op)
### DBF-07 ###  (all [FIXED]: spoof-tag, int/float, bool/int)
### A's admitted mid-WAL divergence ###
  balance after corrupting op1: 150 skipped= 1  (report-only, low severity)
```

## 3. New defect P-03-B isolated (DBF-05 not fully closed)
```bash
python3 - <<'PY'
import os, tempfile, shutil, minidb_v2 as m
d=tempfile.mkdtemp(); db=m.MiniDB(d); db.recover()
db.insert("a",1); db.insert("b",2); db.close()
open(os.path.join(d,"data.log"),"ab").write(b"\xff\xfe torn binary tail\n")
db2=m.MiniDB(d)
try: db2.recover(); print("survived")
except Exception as e: print("BRICK:", type(e).__name__)   # -> UnicodeDecodeError
shutil.rmtree(d, ignore_errors=True)
PY
```

## 4. Self-refutation #1: brick is self-reachable (DB's own write, torn mid-char)
```bash
python3 - <<'PY'
import os, tempfile, shutil, minidb_v2 as m
d=tempfile.mkdtemp(); db=m.MiniDB(d); db.recover(); db.insert("a",1)
fb=m._frame({"op":"set","k":"s:greeting","v":"안녕"}).encode("utf-8")  # korean=3B/char
open(os.path.join(d,"data.log"),"ab").write(fb[:-3][:-1])  # crash mid-multibyte
db2=m.MiniDB(d)
try: db2.recover(); print("decoded ok")
except UnicodeDecodeError: print("CONFIRMS: self-reachable BRICK")
shutil.rmtree(d, ignore_errors=True)
PY
```

## 5. Self-refutation #2: P-03-A via public API only
```bash
python3 - <<'PY'
import os, json, tempfile, shutil, minidb_v2 as m
d=tempfile.mkdtemp(); db=m.MiniDB(d); db.recover()
db.insert("important","KEEP"); db.snapshot(); db.close()
p=os.path.join(d,"data.snap"); env=json.loads(open(p).read())
env["payload"]=env["payload"].replace("KEEP","LOST"); open(p,"w").write(json.dumps(env))
db2=m.MiniDB(d); i=db2.recover()
print("recover important=",db2.get("important"),"corrupt=",i["snapshot_corrupt"])  # None, True
db2.snapshot(); db2.close()                                   # launders loss
db3=m.MiniDB(d); j=db3.recover()
print("after re-snapshot important=",db3.get("important"),"corrupt=",j["snapshot_corrupt"])  # None, False
shutil.rmtree(d, ignore_errors=True)
PY
```

## 6. Corrupt-snapshot honesty + generation disagreement (P-03-C)
```bash
python3 probe_misc.py    # P2/P3: corruption detected (snapshot_corrupt=True),
                         # but pre-snapshot data silently dropped; gen mismatch.
```
