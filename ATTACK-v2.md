# ATTACK-v2.md — Red Team (Claude B) re-attack of `minidb_v2.py`

ROS Round 3.5. Target = worker A's `minidb_v2.py` (rebuilt per
`supervisor/NEXT-ARCHITECTURE.md`). A claims DBF-02/03/05/07/09/10 are
**closed**. ROS rule: a fix is a *claim* — it is `[FIXED]` only if the original
attack is re-run and observed *blocked*; otherwise `[REPRODUCED]`. A new hole is
a new defect (`P-03`).

All work on `/tmp/r35b` copies; repo data untouched. Baseline:
`python3 minidb_v2.py --test` → `RESULT: ALL PASS` (33 checks). Every finding
below sits on top of that green self-test — i.e. A's own test does not exercise
these paths.

Harness (in repo): `inject.py` + `crash_child.py` (snapshot crash-injection),
`inject_del.py` (double-state delete/resurrect), `reattack.py` (independent
DBF re-attacks), `probe_misc.py` (snapshot-corruption probes).

---

## 1. Re-attack of A's five "closed" claims

| DBF | Attack (independently constructed, NOT A's test) | Tag | Evidence |
|-----|--------------------------------------------------|-----|----------|
| **DBF-02** recovery laundering | Crash-inject SIGKILL at *every* stage of `snapshot()` (temp→fsync→replace→dirfsync→verify→truncate), out-of-process, then recover in a fresh process. Demand: a committed post-snapshot write is never lost/laundered. | **[FIXED]** | All 6 stages: `acct=B`, `flag=live` survive (`inject.py`). Also delete/resurrect double-state stays correct (`inject_del.py`). |
| **DBF-03** empty-snapshot erasure | (a) new process, no `recover()`, call `snapshot()`. (b) **recover() then wipe `self.data` then snapshot()** (public-path equivalent: corrupt-snapshot recover drops data, app re-snapshots). | (a) **[FIXED]** (b) **[REPRODUCED]** / new defect P-03-A | (a) raises `RuntimeError`. (b) durable `real=money` → `None`; loss laundered into a clean gen+1 snapshot. (`reattack.py`, self-refute #2) |
| **DBF-05** torn line bricks DB | Beyond A's text-torn case: **non-UTF8 binary torn tail** (`\xff\xfe…`) and **crc-valid record with unknown `op`**. | **[REPRODUCED]** / P-03-B | Both raise during `recover()` → whole DB unreachable. Quarantine never runs. (`reattack.py`) |
| **DBF-07** int/str key merge | Spoof-tag string `"i:5"` vs int `5`; int `5` vs float `5.0`; **bool `True` vs int `1`** (Python `True==1`, equal hash) — across snapshot+recover. | **[FIXED]** | All distinct after recover (keys=2 each). Type tag `b:`/`i:`/`f:`/`s:` holds. (`reattack.py`) |
| **DBF-09/10** blind self-report | Corrupt snapshot crc + corrupt WAL line; check `verify()`/`health()` actually *see* it, and `snap_lsn` dead field is gone. | **[FIXED]** (with caveat, see P-03-C) | `health.healthy=False`, `snapshot_ok=False`, `log_corrupt>=1`; no `snap_lsn`. Detection is honest. Caveat: in-mem vs reported generation can disagree. |

---

## 2. Snapshot crash-injection (the headline attack A left as inspection-only)

A admitted: *"the snapshot durability-check failure path is reasoned but not
fault-injected … observed by code path inspection only."* I executed it.

Method: `crash_child.py` replays `snapshot()`'s exact sequence and fires an
**uncatchable `SIGKILL` on itself** at a chosen stage; the parent (`inject.py`)
first builds a baseline (gen1 snapshot with `acct=A`, then committed WAL writes
`acct=B`, `flag=live`), spawns the crashing child, then recovers in a *fresh*
process and checks the invariant `acct==B and flag==live` (no committed write
lost) plus no torn double-state.

```
stage              killed INTACT acct flag snap_gen log_recs files
after_temp_fsync   True   True   B    live 1        2        data.log,data.snap,data.snap.tmp
after_replace      True   True   B    live 2        2        data.log,data.snap
after_dir_fsync    True   True   B    live 2        2        data.log,data.snap
after_verify       True   True   B    live 2        2        data.log,data.snap
during_truncate    True   True   B    live 2        0        data.log,data.snap
none (control)     False  True   B    live 2        0        data.log,data.snap
```

**Result: DBF-02 holds under real crash injection at every stage.** Why it
works: between `replace` and `truncate` there is a **double-state** window
(committed writes live in *both* the new gen2 snapshot and the un-truncated
WAL), but recovery is *snapshot-load-then-WAL-replay* with deterministic
last-writer-wins ops, so re-applying the WAL on top of the snapshot is
**idempotent** — the same set/del ops that produced the snapshot. Verified for
value-overwrite and for delete (no resurrection). The only crash residue is a
stale `data.snap.tmp` (stage `after_temp_fsync`), which the next `snapshot()`
cleanly overwrites and `recover()` ignores (`probe_misc.py` P1).

This is the round's strongest *confirmation of a defense* — `[FIXED]`.

---

## 3. New v2 defects (P-03 — fix-as-claim residue)

### P-03-B — DBF-05 only PARTIALLY closed (strongest new finding)
The per-record crc quarantine runs *inside* a try around `_unframe`, but two
torn/corrupt shapes crash *before or outside* it, bricking the whole DB:

1. **Non-UTF8 torn tail.** The WAL is opened in text mode (`encoding="utf-8"`)
   and decoding happens during `for line in fh:` — *before* `_unframe`. A crash
   that cuts the DB's own write **mid-multibyte-character** (e.g. a Korean/emoji
   value) yields invalid UTF-8 → `UnicodeDecodeError` escapes `recover()` →
   `a,b` unreachable. **Self-reachable by the DB's own normal writes**, not just
   external tampering (self-refutation #1 confirmed this).
2. **Unknown `op` with valid crc.** `_apply()` raises `CorruptRecord("unknown
   op")`, but `_apply` is called *outside* the `try/except CorruptRecord` in the
   replay loop → escapes → brick.

This is the exact DBF-05 failure mode ("one bad line bricks the DB") that A
claimed closed. Closed for *JSON-text* corruption; **open** for binary-torn and
unknown-op.

### P-03-A — DBF-03 residual: recover-then-lose laundering
The `_recovered` guard only blocks the "forgot to recover" case. After a *real*
`recover()` that legitimately ends with empty/partial `data` (e.g. corrupt
snapshot drops pre-snapshot keys, WAL already truncated), `snapshot()` happily
writes the diminished state as a clean gen+1 snapshot, **laundering the loss**
(corrupt flag → False). `recover()` does **not raise** on `snapshot_corrupt`; a
caller that ignores the flag bakes data loss into durable truth. Public-API
reproducible (self-refutation #2).

### P-03-C — generation disagreement after corrupt-snapshot recover
After recovering past a corrupt snapshot, `recover()` returns `generation:0`
(reset) while `verify()/health()` report `snapshot_generation:1` (read from the
still-present corrupt body). The two truth sources disagree — minor, but it is a
self-report inconsistency the E9 work was meant to eliminate.

---

## 4. Self-refutation (≥1 required)

1. **For finding P-03-B (in my favor → I tried to break it):** I suspected the
   non-UTF8 brick might only be reachable by *external* corruption, which would
   weaken it to "don't tamper with files." I tested whether the DB's *own*
   write, crashed mid-multibyte-char, produces invalid UTF-8. It does → brick is
   self-reachable. The finding survived my attempt to dismiss it.
2. **Against my own DBF-03 finding:** my first repro set `db.data={}` directly,
   which is illegitimate internals-poking. I re-derived the same data loss using
   **only public API** (corrupt-snapshot recover → snapshot), so the finding is
   not an artifact of unfair API abuse.
3. **Honest concession:** A's admitted "mid-WAL quarantine → silent semantic
   divergence" could NOT be escalated to real divergence in this op model.
   Because every `set` stores an *absolute* value (last-writer-wins), a later op
   never *depends* on a dropped earlier op; corrupting op1 and keeping op2 left
   `balance=150` (op2's absolute value), intent-consistent. The divergence A
   conceded is real only for a hypothetical relative/dependent op model this DB
   does not have. So that admitted defect is **lower severity than stated** for
   the current engine — report-only.

---

## Verdict summary
- **Genuinely closed (re-attacked, observed blocked):** DBF-02 (incl. crash
  injection — the headline), DBF-07, DBF-09/10 core, DBF-08.
- **Partially / not closed (new P-03):** DBF-05 (binary-torn + unknown-op brick,
  P-03-B), DBF-03 (recover-then-lose laundering, P-03-A), generation disagreement
  (P-03-C).
