# OPEN.md — unresolved / residual risk

Tags: `[REPRODUCED]` confirmed, `[HYPOTHESIS]` plausible but not driven to a
reproduction, `[OPEN]` undecided.

## Confirmed residual risks (reproduced, not fixed — out of scope to fix)
- **[REPRODUCED] Non-string keys are a data-loss landmine on snapshot.** int/str
  (and any non-str JSON key) survive log replay but collide via JSON key
  coercion at snapshot time → silent key loss. Restart outcome is
  *snapshot-history-dependent*. (R6)
- **[REPRODUCED] No Unicode normalization.** NFC vs NFD forms of the same
  grapheme are distinct keys; round-trips are byte-stable but human-surprising
  and can split a logical key into two. (R6)
- **[REPRODUCED] Snapshot+truncate non-atomicity launders committed writes.** A
  crash between snapshot rename and log truncate can roll a durable write back to
  an older value with no error. SPEC acknowledges the gap; the *silent rollback
  consequence* is reproduced here. (R7b)
- **[REPRODUCED] One torn tail record bricks the entire DB.** No partial-record
  quarantine; recovery raises and the whole dataset is unreachable. (R7a)
- **[REPRODUCED] Half-applied recovery on mid-log corruption.** Recovery mutates
  `self.data` in place with no transaction; on raise the object is left torn but
  usable if the caller swallows the exception. (R3)
- **[REPRODUCED] Blind self-report.** `recover()` returns no corruption /
  checksum / version / snapshot-presence signal; `lsn` is always 0. (R8)
- **[REPRODUCED] WAL is not a ledger.** Snapshot truncation erases all
  operational history, deletes, and timestamps. No retention boundary separate
  from the compaction boundary. (R4)
- **[REPRODUCED] Stale multi-reader.** A second opener serves old values forever
  after another process's write; no invalidation. (R2)

## Hypotheses not yet driven to reproduction
- **[HYPOTHESIS] Non-idempotent op type would turn R5/R7b double-replay into real
  value corruption.** Today only set/del exist (idempotent), so double-replay is
  value-safe (refuted as corruption in R10). Adding increment/append/CAS without
  fixing the lsn semantics would corrupt on crash. Not reproducible against the
  current op set.
- **[HYPOTHESIS] `data.snap.tmp` leftover after a crash mid-snapshot.** Recovery
  only reads `data.snap`, so a leftover `.tmp` is harmless, but it accumulates
  and there is no cleanup; under repeated crash-during-snapshot it could fill
  disk. Not reproduced (would need a crash injection mid-dump).
- **[HYPOTHESIS] Concurrent two-writer log interleaving.** SPEC declares
  single-writer; two processes appending could interleave partial lines under
  buffering. `_append` does flush+fsync per record so torn interleave is
  unlikely on a local FS, but ordering/last-writer races are undefined. Not
  reproduced (no concurrency harness built).
- **[HYPOTHESIS] Very large value / deep nesting.** `json.dumps` of a huge or
  deeply recursive value could blow recursion limit or memory; the whole dict is
  re-serialized every snapshot (O(state)). Not measured (no perf claims made).

## Open questions
- **[OPEN] fsync durability vs real power loss.** SPEC says fsync is best-effort
  and unvalidated against power loss. Cannot be reproduced in this environment
  (no fault-injecting FS). Left open and honestly unverified.
- **[OPEN] Empty-line tolerance vs torn-line intolerance asymmetry.** Recovery
  skips blank lines (`if not line: continue`) but a torn JSON line raises. Why
  blank-tolerant but not partial-tolerant? Behavioral inconsistency; not a proven
  exploit.
