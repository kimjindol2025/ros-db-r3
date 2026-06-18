# minidb — minimal design (PoC)

## Goal
Show that the flow **insert → update → query → snapshot → recovery** can be
implemented from scratch with the Python standard library only, and surface
where a naive implementation breaks. Not a product. No safety or performance
claims.

## Data model
- A single table: `key -> value`.
- `key` is a string. `value` is any JSON-serializable value.
- Last-writer-wins per key (update == insert on an existing key).

## On-disk layout (in `datadir/`)
- `data.log` — append-only operation log (the WAL). One JSON record per line:
  - `{"op": "set", "k": ..., "v": ..., "ts": ...}`
  - `{"op": "del", "k": ..., "ts": ...}`
- `data.snap` — snapshot: `{"data": {...full dict...}, "lsn": 0, "ts": ...}`.

## Write path
1. Build the operation record.
2. Append it to `data.log`, then `flush()` + `os.fsync()`.
3. Apply it to the in-memory dict.

Write-ahead order: durable on disk **before** the in-memory dict reflects it.

## Snapshot
1. Dump the full in-memory dict to `data.snap.tmp`, fsync, `os.replace()` to
   `data.snap` (atomic rename).
2. Truncate `data.log` to empty.

Because the log is truncated on snapshot, the snapshot's `lsn` is always `0`:
recovery replays the (now fresh) log from its first line.

## Recovery
1. If `data.snap` exists, load it as the base state.
2. Replay every record in `data.log` (records appended after the snapshot).
3. Result is the reconstructed in-memory dict.

## Known design gaps (intentionally not papered over)
- **Torn last log line**: if a process dies mid-append, the last log line can
  be partial; recovery currently raises `JSONDecodeError` instead of
  discarding the incomplete record. Observed, not fixed.
- **Snapshot is not crash-atomic w.r.t. the log**: the snapshot rename and the
  log truncation are two separate steps. A crash between them is not handled.
- **No concurrency control**: assumes a single writer process. Two writers
  appending to the same log is undefined.
- **Full-dict snapshot**: O(state size) per snapshot; no incremental snapshot.
- **fsync** is best-effort durability; not validated against power loss here.
