# Changelog

## v2 (ROS r3.5 — Builder, NEXT-ARCHITECTURE applied)

`minidb_v2.py` reimplements the engine per `supervisor/NEXT-ARCHITECTURE.md`.
Each "closed" claim was verified by RE-RUNNING the original v1 attack and the
v2 equivalent side by side (`/tmp/r35_repro.py`); both `minidb_v2.py --test`
(33 checks ALL PASS) and that harness were executed. "Closed" = that specific
attack observed blocked, no broader safety claim.

Rule → DBF mapping (what closed what):

- **Rule A1 → DBF-02 (recovery laundering).** `snapshot()` writes temp →
  `fsync(file)` → `os.replace` → `fsync(dir)` → re-reads & verifies the new
  snapshot's crc, and ONLY THEN truncates the WAL. A crash before the verified
  rename leaves the old snapshot + full log; a committed write is always in
  either the durable snapshot or the surviving WAL. Repro: v1 launders
  `money=2000`→`1000`; v2 recovers `money=2000`.
- **Rule A2 → DBF-03 (empty-snapshot erasure).** `snapshot()` refuses if the
  instance never called `recover()`, and refuses an empty dump over no prior
  state. Repro: v1 erases all keys + reports `keys:0` with no error; v2 raises
  `RuntimeError`, durable data intact.
- **Rule A3 / E9 → DBF-09/10 (blind self-report, dead field).** `recover()`
  returns `generation`/`snapshot`/`replayed`/`skipped_corrupt`/`skips`.
  New `verify()`/`health()` expose snapshot crc validity, generation, and
  per-line corruption. The dead `snap_lsn` field is gone (`generation` is a
  real monotonic counter that actually changes).
- **Rule B4/B5 → DBF-05 (one torn line bricks DB).** Every WAL line is framed
  `crc32hex \t json`. On recovery each record is crc-verified; a corrupt/torn
  record is quarantined (counted in `skipped_corrupt`) and recovery continues,
  so the durable prefix survives. Repro: v1 raises `JSONDecodeError` (a,b,c
  unreachable); v2 recovers a,b,c and quarantines the torn record.
- **Rule C6 → DBF-07 (int/str key merge).** Keys are type-tagged on BOTH
  surfaces (`s:`,`i:`,`f:`,`b:`) so `1` and `"1"` (and NFC vs NFD unicode)
  never collide through JSON. Repro: v1 merges to one key after snapshot
  (value lost); v2 keeps both distinct.
- **Rule C7 → DBF-08 (stored-None vs absent).** A `_MISSING` sentinel +
  `has()` + `get(key, default)` distinguish a stored `None` from an absent key,
  preserved across recover.

Regression: v1's normal-operation self-test (insert/update/query/delete,
recover-from-log, snapshot+tail recover) is reproduced in v2's `--test` and
passes. The DBF-11 long-run hypothesis (REFUTED in r3) still holds: a 2000-op
random run matches the reference model.

Honestly NOT closed / new surface (P-03 — a fix is itself a claim):
- **Mid-WAL quarantine can diverge, not just crash.** Dropping a corrupt
  record in the MIDDLE of the log and continuing to apply later records is
  safe for last-writer-wins set/get, but if a surviving later op semantically
  depended on the dropped one, recovered state diverges silently from intent.
  This trades a loud brick (DBF-05) for a quiet partial recovery — the report
  surfaces `skipped_corrupt>0`, but the caller must act on it. Observed, not
  fixed.
- **Not covered (carried over, per NEXT-ARCH "미해결로 남김"):** concurrent
  multi-writer corruption, power-loss durability beyond `fsync`, large-scale
  behavior. No claims made.
- The snapshot durability-check failure path (`RuntimeError`, log not
  truncated) is reasoned but not fault-injected in tests — observed by code
  path inspection only, not by an executed crash.

## v0 (PoC)
- Initial minimal KV engine: append-only WAL (`data.log`) + snapshot
  (`data.snap`) + recovery (snapshot load → log replay).
- Operations: insert/update (set), delete, get, query (optional predicate).
- `minidb.py --test` self-test (10 checks, ALL PASS).
- `demo.py` end-to-end driver across separate processes.
- Bug found+fixed during build: snapshot wrote the pre-truncation log line
  count as the snapshot `lsn`, but the log is truncated on snapshot, so
  post-snapshot writes (replayed from a fresh log starting at line 0) were
  skipped by the `i < snap_lsn` guard and lost on recovery. Fixed by writing
  `lsn = 0` into the snapshot (log is empty after truncation).
- Documented known gaps (torn last log line crashes recovery; snapshot/log
  truncation not jointly atomic; single-writer only). Not fixed — observed.
