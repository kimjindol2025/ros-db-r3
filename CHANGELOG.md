# Changelog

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
