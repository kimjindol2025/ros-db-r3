# REFUTED — my own hypotheses that execution disproved

Mandatory self-attack. An auditor who only confirms is propaganda. Below are
hypotheses *I* formed and then killed (or weakened) by running them.

## R-1 `[REFUTED]` — "repeated snapshot with lsn=0 loses data across snapshots"
**My hypothesis:** Since `snapshot()` always hard-codes `lsn=0` and truncates
the log, a sequence of snapshots interleaved with writes would drop records —
the lsn=0 trick only works for the *first* snapshot.

**Test (executed):**
```
insert a → snapshot → insert b → snapshot → insert c → close
recover() → keys = ['a','b','c']
```
**Result:** All three survived. Each snapshot folds current `self.data`
(which includes a, then a+b) into the snap base; the post-snap write goes to a
fresh log replayed from line 0. **The lsn=0 design is correct on the clean
path. My hypothesis was wrong.** This is why NEW-1 (the real wipe bug) is about
*missing recover()*, not about lsn=0 itself — I initially blamed the wrong
mechanism.

## R-2 `[PARTIAL-REFUTED]` — "the snapshot/truncate non-atomicity corrupts data"
**My hypothesis:** A crash between `os.replace(snap)` and log-truncate would
corrupt state (A lists it as a gap, so I expected to demonstrate corruption).

**Test (executed):** simulated commit-snap-then-crash-before-truncate with an
`insert x; delete x` history. Recovery loaded snap (`{}`) then **re-replayed**
the full old log (`set x`, `del x`) → x=None. **Converged correctly.**
Because every op (`set`/`del`) is idempotent, double-application is harmless.
The gap is *real* (extra replay happens) but my "corrupts data" framing was too
strong for this engine's op set. It would bite only with non-idempotent ops
(e.g. counters/append), which minidb doesn't have. Weakened, not confirmed.

## R-3 `[REFUTED]` — "G-3 verdict 'such a system is useless' applies cleanly"
**My hypothesis:** The self-state blind spot (can't tell recovered-vs-empty)
makes the DB useless, a clean G-3 REPRODUCED.

**Test (executed):** On the intended path (recover-first, single writer, clean
shutdown) the engine is fully correct — 10/10 self-test, demo intact, no data
loss. **It is unsafe at the edges, not useless.** So I downgraded G-3 to
**PARTIAL**: the *diagnosis* (no honest self-report) holds, the *verdict*
("useless") does not. I refused to inflate the finding to match the canon.

---
**Net:** I went in expecting to catch A in claimed≠observed contradictions and
found none in A's *explicit* claims (R-1, R-2 humbled me). The genuine findings
(NEW-1, NEW-2) came from the *unspoken* gaps — which is itself the G-1 lesson,
arrived at the hard way after my first two guesses were wrong.
