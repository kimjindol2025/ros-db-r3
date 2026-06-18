# minidb (ROS DB Round 3 PoC)

A minimal key-value database engine: append-only WAL + snapshots + recovery.
Python 3 standard library only. No external dependencies.

This is a proof of concept. It demonstrates the flow and surfaces where a
naive engine breaks. It is **not** safe, general, or production-ready, and
makes no performance claims.

## Files
- `minidb.py` — the engine + `--test` self-test.
- `demo.py` — end-to-end driver (each step a separate process).
- `SPEC.md` — minimal design.

## Run the self-test
```
python3 minidb.py --test
```
Expected tail: `RESULT: ALL PASS`.

## Run the full end-to-end flow (each command = a separate process)
```
rm -rf demo_data
python3 demo.py insert     # insert u1,u2,u3
python3 demo.py update      # update u2.age -> 26
python3 demo.py query       # select all + filter age>=30
python3 demo.py snapshot    # write snapshot, truncate log
python3 demo.py post        # insert u4 (after snapshot)
python3 demo.py recover     # fresh process: rebuild state from disk
```
After `recover`, all four rows (u1..u4) are present — proving data survives a
process restart via snapshot + log replay.

## Library use
```python
from minidb import MiniDB
db = MiniDB("./mydata")
db.recover()
db.insert("k", {"v": 1})
db.update("k", {"v": 2})
print(db.query(lambda k, v: v["v"] >= 2))
db.snapshot()
db.close()
```

## Inspect on-disk state
```
wc -l demo_data/data.log   # log line count
cat demo_data/data.snap    # snapshot JSON
```

## Known limitations
See `SPEC.md` "Known design gaps". Notably: a torn last log line (crash
mid-append) makes recovery raise instead of discarding the partial record;
snapshot rename and log truncation are not atomic together; single-writer
assumption only.
