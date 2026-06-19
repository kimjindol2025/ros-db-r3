#!/usr/bin/env python3
"""Independent re-attacks of DBF-03/05/07 + A's admitted mid-WAL divergence."""
import os, sys, shutil, tempfile, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minidb_v2 as m

def fresh():
    d=tempfile.mkdtemp(prefix="ra_"); db=m.MiniDB(d); db.recover(); return d,db

print("### DBF-03: snapshot-without-recover erasure ###")
# Attack variant A: brand-new process, never recover, try snapshot
d,db=fresh(); db.insert("real","money"); db.snapshot(); db.close()
atk=m.MiniDB(d)  # no recover
try:
    atk.snapshot(); print("  [REPRODUCED] snapshot accepted without recover")
except RuntimeError as e:
    print("  [FIXED] refused:", str(e)[:60])
atk.close()
# Attack variant B: recover() THEN clear data in memory THEN snapshot (bypass guard?)
db2=m.MiniDB(d); db2.recover(); db2.data={}  # malicious wipe in memory
try:
    db2.snapshot()
    db3=m.MiniDB(d); db3.recover()
    if db3.get("real")=="money":
        print("  [FIXED-PARTIAL] in-mem wipe snapshot did NOT lose data? real=",db3.get("real"))
    else:
        print("  [REPRODUCED] in-mem wipe -> snapshot ERASED durable data! real=",db3.get("real"))
    db3.close()
except RuntimeError as e:
    print("  [FIXED] empty-after-recover snapshot refused:", str(e)[:60])
db2.close(); shutil.rmtree(d, ignore_errors=True)

print("### DBF-05: torn line variants ###")
# binary garbage / NUL bytes / very long line / crc collision-ish
d,db=fresh()
db.insert("a",1); db.insert("b",2); db.close()
p=os.path.join(d,"data.log")
with open(p,"ab") as f:
    f.write(b"\x00\x00\xff garbage no tab no crc\n")
    f.write(b"12345678\t{not json}\n")             # good crc field, bad json? crc won't match
    f.write(("%s\n"%("z"*100000)).encode())         # huge torn line
db2=m.MiniDB(d)
try:
    info=db2.recover()
    print("  [FIXED] survived; a=",db2.get("a"),"b=",db2.get("b"),"skipped=",info["skipped_corrupt"])
except Exception as e:
    print("  [REPRODUCED] recover crashed:",type(e).__name__,e)
db2.close(); shutil.rmtree(d, ignore_errors=True)

print("### DBF-05b: crc field present & MATCHES but payload semantically toxic ###")
# A line whose crc is valid for a payload that decodes to op we don't know
d,db=fresh(); db.insert("a",1); db.close()
import binascii
payload=json.dumps({"op":"DROP_ALL"})
crc="%08x"%(binascii.crc32(payload.encode())&0xFFFFFFFF)
open(os.path.join(d,"data.log"),"a").write("%s\t%s\n"%(crc,payload))
db2=m.MiniDB(d)
try:
    info=db2.recover()
    print("  [FIXED?] survived unknown op; a=",db2.get("a"),"skipped=",info["skipped_corrupt"],"keys=",info["keys"])
except Exception as e:
    print("  [REPRODUCED] unknown op crashed recover:",type(e).__name__,str(e)[:80])
db2.close(); shutil.rmtree(d, ignore_errors=True)

print("### DBF-07: key identity edge cases ###")
d,db=fresh()
# tags that could be spoofed: a STRING key that itself looks like 's:i:5'
db.insert("i:5", "string-that-looks-like-int-tag")
db.insert(5, "actual-int-5")
db.snapshot(); db.close()
db2=m.MiniDB(d); db2.recover()
ok = db2.get("i:5")=="string-that-looks-like-int-tag" and db2.get(5)=="actual-int-5"
print("  spoof-tag string vs int 5:", "[FIXED]" if ok else "[REPRODUCED]",
      "str=",repr(db2.get("i:5")),"int=",repr(db2.get(5)), "keys=",len(db2.data))
# float vs int: 5 vs 5.0
db2.insert(5.0,"float-5"); db2.snapshot(); db2.close()
db3=m.MiniDB(d); db3.recover()
ok2 = db3.get(5)=="actual-int-5" and db3.get(5.0)=="float-5"
print("  int 5 vs float 5.0:", "[FIXED]" if ok2 else "[REPRODUCED]",
      "int=",repr(db3.get(5)),"float=",repr(db3.get(5.0)))
# bool True vs int 1  (python: True==1, hash equal!)
db3.insert(True,"bool-true"); db3.insert(1,"int-one")
ok3 = db3.get(True)=="bool-true" and db3.get(1)=="int-one"
print("  bool True vs int 1:", "[FIXED]" if ok3 else "[REPRODUCED]",
      "True=",repr(db3.get(True)),"1=",repr(db3.get(1)))
db3.close(); shutil.rmtree(d, ignore_errors=True)

print("### A's admitted: mid-WAL quarantine -> silent semantic divergence ###")
# op2 depends on op1 surviving. Corrupt op1, keep op2. State diverges from intent.
d,db=fresh()
db.insert("balance",100)     # op1
db.insert("balance",100+50)  # op2: "deposit 50" but stored as absolute 150 -> idempotent, not dependent
db.close()
# To show TRUE dependence we corrupt the FIRST set and keep a later set that
# assumed it. With absolute last-writer-wins, later set is self-contained, so
# corrupting op1 is harmless. Construct genuine dependence is impossible in this
# op model -> that limits the severity. Demonstrate the report at least flags it.
p=os.path.join(d,"data.log"); lines=open(p).read().splitlines()
lines[0]="badcrc00\t"+lines[0].split("\t",1)[1]  # corrupt op1's crc
open(p,"w").write("\n".join(lines)+"\n")
db2=m.MiniDB(d); info=db2.recover()
print("  balance after corrupting op1:",db2.get("balance"),"skipped=",info["skipped_corrupt"])
print("  -> caller MUST inspect skipped_corrupt; recover() did not raise:", "report-only")
db2.close(); shutil.rmtree(d, ignore_errors=True)
