# ATTACK.md — Red Team (Claude B) against minidb.py

Round 3, topic = DB engine. Target = worker A's `minidb.py` (KV DB: append-only
WAL `data.log` + full snapshot `data.snap`, recovery = snapshot load + log
replay, python3 stdlib).

Rules honored: no fixing/reimplementing A's code (read + attack only). All work
done on a `/tmp/r3-attack` copy; original data untouched. Every item tagged
`[REPRODUCED]` / `[REFUTED]` / `[PARTIAL]` / `[HYPOTHESIS]` / `[OPEN]`. Conflicts
closed by reproduction only. No performance numbers claimed.

Harness: `attacks.py` (in this repo). Run a single attack with
`python3 attacks.py R6` etc., or all with `python3 attacks.py`.

Baseline before attacking: `python3 minidb.py --test` → `RESULT: ALL PASS`
(10/10 checks). So all findings below are on top of a "green" self-test — the
self-test does not exercise these paths.

---

## R1 — Snapshot vs truth separation → `[REFUTED]` (mostly), `[PARTIAL]` aliasing

**Scenario.** Does the snapshot decouple from live truth (snapshot stale while
data moves on)?

**Result.** `snapshot()` does `snap = {"data": self.data, ...}` then
`json.dump`s immediately. The dump reflects the dict *at dump time* — it is a
point-in-time serialization, not a stale cached view. Mutating the live dict
after a snapshot and re-snapshotting correctly captured the new value (999).

```
snap on disk after snapshot: {"data": {"k": {"v": 1}}, "lsn": 0, ...}
after silent in-mem mutation + snapshot, snap v = 999
```

**Verdict.** The classic "snapshot is a stale copy that lies" attack is
**REFUTED** here — the snapshot is computed, not cached. PARTIAL caveat: `snap`
holds `self.data` *by reference* until `json.dump` runs; not exploitable in the
single-thread model but a latent footgun under concurrency (see R2).

Tag: **[REFUTED]** (primary claim) / **[PARTIAL]** (reference aliasing).

---

## R2 — Stale state makes falsehood (multi-reader) → `[REPRODUCED]`

**Scenario.** Two `MiniDB` instances on the same datadir (the SPEC's
"single-writer" assumption violated by a second *reader*). Reader B opened, then
writer A updates the key on disk.

**Reproduction / evidence.**
```
b.get(x) at open: 1
a.get(x): 2  b.get(x) [STALE]: 1
```

**Impact.** B keeps serving the old value (1) indefinitely after A durably wrote
2. There is no invalidation, no log-tail tailing, no version check. Any process
that opened the DB before a write returns falsehood forever. The engine reads
purely from its private in-memory dict after `recover()`; the on-disk log is the
only truth and B never re-reads it.

Tag: **[REPRODUCED]**.

---

## R3 — Reports unknown/corruption as normal? → `[REPRODUCED]` (it does NOT lie — it crashes)

**Scenario.** Corrupt a *middle* log line (not just the tail) to invalid JSON,
then recover.

**Reproduction / evidence.**
```
data.log:
  {"op": "set", "k": "a", "v": 1, ...}
  {"op":"set","k":"c"            <- broken JSON injected
  {"op": "set", "k": "b", "v": 2, ...}
recover RAISED: JSONDecodeError Expecting ',' delimiter: line 1 column 20
```

Follow-up (half-applied state after the raise):
```
after failed recover, db.data = {'a': 1, 'b': 2}   <- partial, no rollback
db2.get(a)= 1   (caller may keep using a half-recovered DB)
```

**Impact.** Good news: it does **not** silently report corruption as "normal" —
it raises. Bad news (the real finding): recovery applies records into
`self.data` *in place* with no transaction boundary, so when it raises, the
`MiniDB` object is left **half-recovered** (a, b present; c and everything after
the bad line missing). A caller that catches `JSONDecodeError` and proceeds is
now operating on a torn database that *looks* populated. No "is this DB valid?"
signal exists.

Tag: **[REPRODUCED]** (raise on corruption = honest; half-applied torn state on
catch = new flaw).

---

## R4 — Limits (log truncate) pushed as noise → `[REPRODUCED]`

**Scenario.** Build up history for one key (set v1, set v2, del, set v3), then
snapshot.

**Reproduction / evidence.**
```
log lines before snapshot=4, after=0
snap: {"data": {"k": "v3"}, "lsn": 0, ...}
-> only final value survives; intermediate ops gone with truncation
```

**Impact.** `snapshot()` truncates the WAL to empty. Every intermediate
operation (the v1→v2→del→v3 history, timestamps, the fact a delete ever
happened) is **silently and irrecoverably discarded**. The WAL is sold as an
"append-only operation log" but it is not an audit log — it is a volatile redo
buffer that is wiped on every snapshot. For a DB engine this is the difference
between a WAL and a ledger; here the durability boundary doubles as the
retention boundary.

Tag: **[REPRODUCED]** (by design, but the design erases history as a side effect
of compaction with no separate retention).

---

## R5 — The documented fix as new attack face → `[PARTIAL]`

**Target.** CHANGELOG records a fix: snapshot used to write the pre-truncation
line count as `lsn`; it now writes `lsn = 0` and truncates the log, so recovery
replays the whole (fresh) log from line 0.

**Scenario.** That fix makes recovery *trust the entire log* (`snap_lsn = 0`
always). If a crash interleaves snapshot-write and log-truncate, recovery sees
`snap` AND a log that overlaps it, and **replays the log on top of the snap with
zero deduplication**.

**Reproduction / evidence (snap written, log NOT truncated — crash between the
two steps):**
```
data.log : {"op": "set", "k": "ctr", "v": 1, ...}
data.snap: {"data": {"ctr": 1}, "lsn": 0, ...}
recover -> {'snap_lsn': 0, 'replayed': 1, 'keys': 1}   ctr=1
```

For pure `set`, last-writer-wins makes the double-apply *value-harmless* (ctr
still 1) — see R10 self-refutation. But the engine **cannot tell** it double-
applied: `replayed=1` is reported as if it were new work folded on top of the
snap base.

**Impact.** The fix is correct for the happy path but converts the lsn into a
dead field (always 0) — recovery has lost the ability to distinguish
"log records the snapshot already contains" from "log records appended after the
snapshot". The only thing that saves it is set-idempotency; any future op type
that is *not* idempotent (increment, append-to-list, counter) would corrupt
silently. The non-atomic snapshot/truncate gap (SPEC-acknowledged) is the
trigger.

Tag: **[PARTIAL]** — reproduced the double-replay + dead-lsn, but data value is
preserved for the current op set; latent corruption only for non-idempotent ops.

---

## R6 — Representation changes meaning → `[REPRODUCED]` (strongest, DB-specific)

**Scenario.** Caller uses a non-string key. `data` is a plain Python dict so
`1` (int) and `"1"` (str) are distinct keys in memory and in the per-line JSON
log. But a **snapshot** serializes the whole dict with `json.dump`.

**Reproduction / evidence.**
```
in-mem keys: [1, '1']                              # both distinct in RAM
raw log: {"op":"set","k":1,...}  {"op":"set","k":"1",...}   # distinct on disk
recovered from LOG replay: [1, '1'] -> {1:'int-one', '1':'str-one'}   # still fine
--- after snapshot() ---
snap on disk: {"data": {"1": "int-one", "1": "str-one"}, ...}   # DUPLICATE "1" key!
recovered-from-SNAP keys: ['1'] -> {'1': 'str-one'}            # ONE KEY SILENTLY LOST
```

**Impact.** This is the killer DB-engine finding: log replay preserves both
keys, but the moment a snapshot is taken, `json.dump({1:..., "1":...})` emits a
JSON object with two `"1"` members; `json.load` keeps the last → **one key/value
pair is silently deleted on snapshot+recover**, with no error. The result of a
restart now *depends on whether a snapshot happened* — same logical history,
different surviving data. JSON object-key string coercion is the root cause and
it is invisible until compaction.

Unicode sub-test (also reproduced): NFC `"café"` and NFD `"café"` are accepted as
two distinct keys (no normalization), so byte-vs-grapheme identity diverges:
```
unicode: distinct keys? False (str !=)  len 4 vs 5  stored count: 2
```

Tag: **[REPRODUCED]**.

---

## R7 — Recovery launders prior state → `[REPRODUCED]` (two distinct holes)

**R7a — torn tail line crashes the whole DB.**
```
log tail: ...,{"op":"set","k":"d","v":4      <- truncated mid-append (crash)
recover RAISED: JSONDecodeError Expecting ',' delimiter ...
-> entire DB unopenable; a, b, c (fully durable) are unreachable
```
One torn final record (the exact crash mode the WAL exists to survive) makes the
*entire* database fail to open. SPEC acknowledges this; reproduced. The engine
does not discard a partial trailing record.

**R7b — crash between snapshot-rename and log-truncate → double replay /
silent rollback.** Two sub-cases reproduced:

1. Snap written, log not truncated → log replayed on top of snap (`replayed=1`),
   value preserved only because `set` is idempotent (evidence in R5).
2. Log truncated, new snap lost (durable write lived only in the truncated log):
```
snap: {"data": {"money": 1000}, ...}
log : ''                                  # truncated
recover-> ... money= 1000                 # the durable money=2000 ROLLED BACK
```

**Impact.** Recovery "launders" a committed write (money=2000) back to an older
value with no error and no log trace — the very definition of state laundering.
The non-atomic snapshot+truncate pair is the seam.

Tag: **[REPRODUCED]**.

---

## R8 — Honest self-report → `[REPRODUCED]` (it under-reports)

**Scenario.** Inspect what `recover()` returns.
```
recover info: {'snap_lsn': 0, 'replayed': 1, 'keys': 2}
```

**Impact.** `snap_lsn` is *always 0* by design (R5), so the report cannot tell
you whether a snapshot was even loaded, how big it was, or whether the log
overlapped it. There is **no field for corruption, no checksum, no "torn line
discarded" count, no schema/version**. The DB reports a clean-looking
`{replayed, keys}` summary whether or not it just double-applied a log (R5) or
half-recovered before crashing would have been caught (R3). The self-report is
syntactically honest but semantically blind to every failure mode above.

Tag: **[REPRODUCED]**.

---

## R9 — Long-run accumulation → `[REFUTED]` (consistency holds)

**Scenario.** 2000 randomized ops (60% set / 20% del / 20% snapshot) against a
reference dict, then recover in a fresh instance and compare.

**Reproduction / evidence.**
```
ref keys: 34  recovered keys: 34
MATCH: True
```

**Verdict.** Under *clean* (non-crashing, single-writer, string-key) operation,
repeated set/del/snapshot cycles stay perfectly consistent with the reference
model over 2000 ops. The engine's steady-state logic is correct. **REFUTED** —
my hypothesis that snapshot/truncate churn would drift was wrong here. (All the
real damage requires crashes (R5/R7) or representation tricks (R6), not volume.)

Tag: **[REFUTED]**.

---

## R10 — Self-refutation → `[REFUTED]` my own R5/R7b severity

**My hypothesis (R5/R7b):** "snapshot double-replay corrupts data."

**Refutation, reproduced.** Because every write op is `set` (last-writer-wins)
or `del` (idempotent removal), replaying the same record twice yields the same
state. The double-replay inflates the `replayed` *count* but does **not** corrupt
*values* for the current operation set. So R5/R7b are **data-safe today** and the
honest severity is "latent": they become real value corruption only if a
non-idempotent op (counter increment, list append) is ever added — which the
SPEC's "set/del only" model currently forbids.

I therefore down-graded R5 to **[PARTIAL]** and split R7b into a value-safe
double-replay vs. a genuinely-data-losing truncate-rollback. The truncate
rollback (money 2000→1000) is the one that survives refutation as real loss.

Tag: **[REFUTED]** (the "double-replay corrupts values" claim) — kept only the
parts that survived.

---

## Summary table

| Q   | Tag           | One-line impact |
|-----|---------------|-----------------|
| R1  | REFUTED/PARTIAL | Snapshot is computed at dump time, not a stale cache; only latent ref-aliasing under concurrency. |
| R2  | REPRODUCED    | A second reader serves stale values forever after another process's durable write (no invalidation). |
| R3  | REPRODUCED    | Mid-log corruption raises (honest) but leaves a half-applied torn DB if the caller catches it. |
| R4  | REPRODUCED    | Snapshot truncates the WAL → all history/deletes/timestamps silently erased; WAL is not a ledger. |
| R5  | PARTIAL       | The lsn=0 fix makes recovery trust the whole log (dead lsn); crash-interleave double-replays, value-safe only via set-idempotency. |
| R6  | REPRODUCED    | int `1` vs str `"1"` survive log replay but COLLIDE on snapshot (JSON key coercion) → one key silently lost; restart result depends on whether a snapshot happened. |
| R7  | REPRODUCED    | (a) one torn tail line makes the whole DB unopenable; (b) crash between snapshot-rename and log-truncate rolls a committed write back with no trace. |
| R8  | REPRODUCED    | recover() report is blind: lsn always 0, no corruption/checksum/version field. |
| R9  | REFUTED       | 2000-op set/del/snapshot run stays perfectly consistent with reference model. |
| R10 | REFUTED       | My "double-replay corrupts values" claim is false for set/del (idempotent); only the truncate-rollback is real loss. |
