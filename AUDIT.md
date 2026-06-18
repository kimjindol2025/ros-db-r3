# AUDIT — minidb v0 (ROS DB Round 3)

Auditor: Claude C. Subject: A's `minidb.py` (KV DB, append-only WAL `data.log` +
full snapshot `data.snap`, recovery = snapshot load → log replay, py3 stdlib).
All execution done on `/tmp/db-audit` (copy of `f868b90`). Tags:
`[OBSERVED]` ran it · `[REPRODUCED]` re-derived a claim · `[REFUTED]` disproved ·
`[HYPOTHESIS]` not executed.

---

## Q1 — What actually happened? (real execution, how far it runs)

`[OBSERVED]` **The core flow runs end-to-end and is correct.**
- `python3 minidb.py --test` → **10/10 PASS**, exit 0.
- README separate-process demo (`insert→update→query→snapshot→post→recover`)
  ran clean; after `recover` (a *fresh process*) all four rows u1..u4 are
  present, u2 update (age 26) and u3 delete both survived. On-disk:
  `data.log` = 1 line (the post-snapshot u4 write), `data.snap` = 3 keys.
- The write path is genuinely write-ahead: `_append` does `write` + `flush` +
  `os.fsync` **before** `_apply` mutates the dict (minidb.py:42-46, 87-90).
- Recovery = load snap as base, replay log tail, reported via
  `{snap_lsn, replayed, keys}` (minidb.py:50-74). `[OBSERVED]` counts matched
  reality at every demo step.

**Verdict: insert/update/query/snapshot/recovery all genuinely work for the
single-writer, clean-shutdown path.** This is real, not a stub.

## Q2 — What was merely claimed? (claimed vs observed)

Full table in `CROSS-AUDIT.md`. Summary:
- `[REPRODUCED]` Every claim A *made* held up. The CHANGELOG "bug found+fixed"
  (snapshot lsn=0 so post-snapshot writes survive) is **real** — u4 recovers.
- `[REPRODUCED]` All three documented gaps are real (torn line raises; snap/
  truncate not jointly atomic; single-writer only).
- **The lie is not in what A claimed — it is in what A did NOT mention.** See Q4.
  A's docs are honest about stated gaps but silent on a HIGH-severity
  data-loss path and a dead-code field. (This is the G-1 finding.)

No claimed≠observed *contradiction* found in A's explicit claims. Severity of
that: LOW (A is unusually honest). The risk lives in the silences.

## Q3 — Independent convergence on prior ROS patterns?

- **Snapshot diverges from truth** → `[REPRODUCED]`. After
  `insert(bal,100); snapshot(); update(bal,999)`, the recovered truth is 999
  but `data.snap` on disk still says 100. README literally instructs users to
  `cat data.snap` to "inspect on-disk state" — that view is stale by design.
- **Self-state honesty failure** → `[REPRODUCED]` (see Q5/G-3): a not-yet-
  recovered DB is indistinguishable from an empty one (`snap_lsn=0, data={}`),
  and that ambiguity is weaponized into data loss (Q4).
- **Recovery launders state** → `[PARTIAL]`. Recovery is *faithful* on the
  clean path (no laundering). BUT `snapshot()` on an un-recovered process
  launders the entire DB to empty and reports success — recovery-adjacent
  state-washing, surfaced by execution, not assumed.

Convergence is real but earned by execution, not transplanted.

## Q4 — New DB-specific patterns (not seen in search/security rounds)

### NEW-1 `[REPRODUCED]` — **`snapshot()` without `recover()` = silent total wipe** (HIGH)
`snapshot()` dumps `self.data` (in-memory) then truncates the log
(minidb.py:122-142). If a process opens the DB and calls `snapshot()` *without*
`recover()` first, `self.data` is `{}` → it writes an empty snapshot **and**
truncates the log → all prior data is gone, and `recover()` afterwards cheerily
returns `{snap_lsn:0, replayed:0, keys:0}` with no error.
```
insert keep=important (process 1)
open + snapshot() WITHOUT recover() (process 2)  -> snap={} , log truncated
recover() (process 3) -> keep = None             # silent loss
```
The destructive operation has **no guard** that the in-memory state was
actually loaded from disk. Snapshot trusts memory; memory was never truth.

### NEW-2 `[OBSERVED]` — **Vestigial / dead truth-tracking field `snap_lsn`** (LOW/MED)
`snapshot()` *always* writes `"lsn": 0` (only literal in the file). So
`recover()`'s guard `if i < self.snap_lsn: continue` (minidb.py:68) is
**permanently dead** — `snap_lsn` is structurally always 0. The field is in the
public-ish API surface and reported by `recover()`, *implying* the engine tracks
log position relative to the snapshot. It does not. A field that looks like
truth-tracking but can never carry information.

### NEW-3 `[OBSERVED]` — **One torn/garbage line bricks the WHOLE DB** (MED/HIGH)
Any malformed line — last OR middle — aborts recovery with `JSONDecodeError`
and yields zero recovered keys. A documents only the *last*-line case; a
mid-file garbage line (tested) is equally fatal. There is no skip/quarantine,
so a single bad byte = total unavailability, not partial loss.

### NEW-4 `[OBSERVED]` — **stored `None` vs absent key indistinguishable** (LOW)
`get()` returns `self.data.get(key)` → `None` for both an absent key and a key
whose stored value is `None`. The DB cannot honestly report existence. (Minor,
but it is a self-state honesty defect at the row level.)

### NEW-5 `[OBSERVED]` — **no parent-dir fsync after `os.replace`** (LOW, durability)
`data.snap.tmp` is fsync'd and atomically renamed, but the directory entry is
never fsync'd, and log truncation `open(w)` is neither fsync'd nor atomic. SPEC
admits "fsync best-effort / not validated against power loss" — true, but the
dir-fsync gap specifically is unstated.

## Q5 — Canon: general principle or domain-specific? (G-1/G-2/G-3)

### G-1 — "Falsehood lives in the unspoken gap, not the explicit claim" → **REPRODUCED**
Strongest result of this audit. Every explicit claim A made was *true*
(`[REPRODUCED]`). The real danger — NEW-1 silent wipe, NEW-2 dead field — lives
entirely in what the docs do **not** mention. The honesty of the stated claims
actively *masks* the unstated holes. G-1 generalizes to DB.

### G-2 — "Snapshots/derived state age away from truth" → **REPRODUCED**
`data.snap` held `bal=100` while recovered truth was `bal=999`. The snapshot is
a point-in-time fork that the WAL outruns; the README's own "inspect via
`cat data.snap`" guidance surfaces stale state. Domain-general.

### G-3 — "A system that can't honestly report its own state is useless" → **PARTIAL**
- Supports G-3: an un-recovered DB is byte-for-byte indistinguishable from an
  empty one (`snap_lsn=0,data={}`), there is no `recovered?` flag, and that
  blind spot is exactly what powers NEW-1's silent wipe. `get()` can't
  distinguish stored-None from absent. The engine has no honest self-report.
- Refutes "useless": despite the blind spot, the DB is **not** useless — on the
  intended single-writer / recover-first / clean-shutdown path it is fully
  correct (Q1, 10/10). It is *unsafe at the edges*, not *useless*. So G-3's
  diagnosis (poor self-reporting) holds, but its verdict ("useless") is too
  strong here → **PARTIAL**, not REPRODUCED.

---

## Severity roll-up
| # | Finding | Severity | Tag |
|---|---------|----------|-----|
| NEW-1 | snapshot() w/o recover() → silent total wipe | **HIGH** | REPRODUCED |
| NEW-3 | any torn/garbage line bricks whole DB | MED-HIGH | OBSERVED |
| NEW-2 | snap_lsn dead field (false truth-tracking) | LOW-MED | OBSERVED |
| NEW-5 | no dir fsync / non-atomic log truncate | LOW | OBSERVED |
| NEW-4 | stored-None vs absent indistinguishable | LOW | OBSERVED |
| GAP-1/2/3 (A's documented) | as-documented, real | INFO | REPRODUCED |

## Self-refutation (mandatory) — see REFUTED.md
`[REFUTED]` my hypothesis that repeated `snapshot()`+`lsn=0` loses data across
multiple snapshots. Executed `insert→snap→insert→snap→insert→recover`: keys
a,b,c all survived. The lsn=0 design is sound on the clean path; my suspicion
was wrong.
