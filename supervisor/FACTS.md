# FACTS — DB 엔진 도메인, 실측 확인 사실만

> ROS 라운드 3 · 감독관(D) 취합 · 2026-06-18 · 출처 A(builder)/B(red team)/C(auditor).
> 태그: `[REPRODUCED]`·`[REFUTED]`·`[PARTIAL]`. 가설/미해결은 OPEN.md.
> 대상: A `minidb.py`(KV, append-only WAL `data.log` + 전체 스냅샷 `data.snap`, recovery=snap+replay, 커밋 f868b90). B는 /tmp 사본 공격, C는 코드+/tmp 실행. self-test 10/10는 아래 경로를 안 건드림.

## 1. 스냅샷/복구 정합 (Snapshot·Recovery)
| ID | 사실 | 증거 | 태그 | 출처 |
|---|---|---|---|---|
| DBF-01 | `data.snap`이 복구된 진실과 다른 값 보유(파생상태 stale) | snap bal=100 vs recovered truth=999 | `[REPRODUCED]` | C |
| DBF-02 | **commit·fsync된 write가 recovery에서 흔적 없이 롤백**(snapshot-rename↔log-truncate 사이 crash) | insert money=1000→snapshot→insert money=2000→truncate → recover=1000 | `[REPRODUCED]` | B(R7b) |
| DBF-03 | **`snapshot()`을 `recover()` 없이 호출 → 빈 dict 덤프 + 로그 truncate = 전 데이터 소거**, `keys:0`만 보고(무에러) | NEW-1 | `[REPRODUCED]` | C |
| DBF-04 | snapshot이 WAL을 truncate → history/delete/timestamp 조용히 소거(WAL≠ledger) | R4 | `[REPRODUCED]` | B(R4) |

## 2. 손상·복구 견고성
| ID | 사실 | 증거 | 태그 | 출처 |
|---|---|---|---|---|
| DBF-05 | **찢어진 로그 한 줄(끝 또는 중간)이 DB 전체를 brick**(recovery JSONDecodeError) — 완전 durable한 앞 레코드도 접근 불가 | torn tail 재현 | `[REPRODUCED]` | B(R7a)·C(NEW-3) |
| DBF-06 | 손상 시 raise는 정직하나, caller가 catch하면 half-applied 찢어진 상태 노출 | R3 | `[REPRODUCED]` | B(R3) |

## 3. 표현=신원 (DB 고유)
| ID | 사실 | 증거 | 태그 | 출처 |
|---|---|---|---|---|
| DBF-07 | **int 키 `1` vs str `"1"`: 로그 replay는 둘 다 보존, snapshot은 JSON 키 강제로 병합→한 키 소실. 재시작 결과가 "그 사이 스냅샷 했는가"에 의존** | in-mem `[1,'1']` → snap recover `{'1':...}` 1개 | `[REPRODUCED]` | B(R6) |
| DBF-08 | stored-None과 absent 구분 불가(`get()`) | NEW-4 | `[OBSERVED]` | C |

## 4. 자기보고
| ID | 사실 | 증거 | 태그 | 출처 |
|---|---|---|---|---|
| DBF-09 | recover() 보고가 눈멂: lsn 항상 0, checksum/version/corruption 필드 없음 | R8 | `[REPRODUCED]` | B(R8) |
| DBF-10 | **`snap_lsn`은 死 필드**(snapshot이 늘 lsn=0 기록 → 복구 가드 `if i<snap_lsn` 영구 미발동). 진실추적처럼 보이나 정보 전달 0 | NEW-2 | `[REPRODUCED]` | C |

## 5. 반증된 가설 (claimed였으나 실측이 뒤집음 — 정직)
| ID | 반증된 가설 | 반증 증거 | 태그 | 출처 |
|---|---|---|---|---|
| DBF-11 | "반복 set/del/snapshot churn이 정합성 drift" | 2000-op 무작위 실행 = reference 모델 완벽 일치 | `[REFUTED]` | B(R9)·C 수렴 |
| DBF-12 | "snapshot double-replay가 값 손상" | set/del 멱등 → 두 번 적용해도 동일 상태(replayed 카운트만 부풀음) | `[REFUTED]` | B(R10)·C |
| DBF-13 | "lsn=0이 데이터 손실 유발" | insert→snap→insert→snap→insert→recover 전 키 생존, lsn=0 설계 건전 | `[REFUTED]` | C(자기반증) |

## 6. 교차검증 메타
| ID | 사실 | 증거 | 출처 |
|---|---|---|---|
| DBF-14 | A의 **모든 명시 주장**(self-test 10/10, README 데모, CHANGELOG "버그 발견·수정", 3개 문서화된 갭)이 참 — claimed≠observed 모순 0 | C 전수 | C |
| DBF-15 | 실제 위험(DBF-02·03·07·10)은 전부 A가 **언급 안 한 갭**에 위치 | C 메타 | C |
| DBF-16 | A가 빌드 중 snapshot-lsn 버그(스냅샷 후 새 로그 소실=drift류)를 스스로 발견·수정 | A CHANGELOG, C 확인 | A·C |
