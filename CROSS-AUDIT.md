# CROSS-AUDIT — A's claims (claimed) vs my execution (observed)

Subject `f868b90`. Executed on `/tmp/db-audit`. Conflicts closed by reproduction.

| # | A claimed (README/SPEC/CHANGELOG) | My observed result | Verdict |
|---|-----------------------------------|--------------------|---------|
| 1 | "`--test` … 10 checks, ALL PASS" | `RESULT: ALL PASS`, 10/10, exit 0 | `[REPRODUCED]` match |
| 2 | demo: "after `recover`, all four rows u1..u4 present … data survives restart" | fresh-process recover shows u1..u4, u2.age=26, u3 deleted | `[REPRODUCED]` match |
| 3 | "Write-ahead order: durable on disk **before** in-memory reflects it" | `_append` flush+fsync precedes `_apply`; code order confirms | `[OBSERVED]` match |
| 4 | CHANGELOG: bug — snapshot wrote pre-truncation line count as lsn → post-snap writes lost; "Fixed by writing lsn=0" | `post` write u4 recovered correctly; lsn=0 in snap file | `[REPRODUCED]` fix is real |
| 5 | GAP: "torn last log line … recovery raises JSONDecodeError instead of discarding" | partial tail line → `JSONDecodeError: Unterminated string` | `[REPRODUCED]` real |
| 6 | GAP: "snapshot rename and log truncation are two separate steps … crash between not handled" | simulated crash between rename & truncate → double replay; idempotent set/del converged here | `[REPRODUCED]` real (benign for idempotent ops) |
| 7 | GAP: "single-writer assumption only; two writers undefined" | two MiniDB objs same dir → in-memory views diverge; on-disk log replay reconciles to {x,x2,y} | `[REPRODUCED]` real |
| 8 | SPEC: "fsync best-effort durability; not validated against power loss" | confirmed: no parent-dir fsync after os.replace; log truncate not fsync'd/atomic | `[OBSERVED]` understated (dir-fsync gap unstated) |
| 9 | (implicit) `snap_lsn` is meaningful recovery state, returned by recover() | snapshot always writes lsn=0 → field structurally always 0 → guard line 68 dead | `[OBSERVED]` **misleading** — vestigial field |
| 10 | (unstated) snapshot safety | `snapshot()` w/o prior `recover()` writes empty snap + truncates log → silent total wipe, reports keys:0 no error | `[REPRODUCED]` **UNCLAIMED HIGH gap** |
| 11 | (unstated) torn line is only a *last-line* problem | a *middle* garbage line is equally fatal — whole DB unrecoverable | `[OBSERVED]` broader than claimed |
| 12 | "Inspect on-disk state: `cat data.snap`" | snap shows stale value (bal=100) while truth=999 | `[REPRODUCED]` stale-truth surface |

## Reading
A's **explicit** claims are unusually honest — rows 1-8 all reproduce as stated;
zero false-positive claims. The audit risk is concentrated in **rows 9-12**:
the field that *implies* truth-tracking but can't (9), and the destructive paths
A never mentioned (10-12). This is the G-1 pattern in cross-audit form:
truth in the said, danger in the unsaid.
