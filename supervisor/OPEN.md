# OPEN — DB 엔진 도메인, 미해결·가설·충돌

> ROS 라운드 3 · 감독관(D) · 2026-06-18 · 닫는 조건 = 재공격/재현.

## 1. 구현층 OPEN (수정 방향 있으나 미적용/미재공격)
| ID | 항목 | 증거 | 닫는 조건 |
|---|---|---|---|
| DBO-01 | snapshot-rename↔log-truncate 비원자 → commit 롤백 | DBF-02 `[REPRODUCED]` | truncate를 snapshot durable 이후로 + 경계 crash 재공격에 2000 생존 |
| DBO-02 | recover 없이 snapshot = 전 데이터 소거 | DBF-03 `[REPRODUCED]` | snapshot 전 상태 적재 강제 또는 빈 덤프 거부 |
| DBO-03 | 찢어진 로그가 전체 brick | DBF-05 `[REPRODUCED]` | per-record 검증 + 손상 레코드 격리 후 앞부분 복구 |
| DBO-04 | 표현=신원: int/str 키 snapshot 병합 소실 | DBF-07 `[REPRODUCED]` | 키 신원 정규화/타입보존 직렬화 후 충돌 0 |
| DBO-05 | WAL≠ledger: truncate가 history/delete 소거 | DBF-04 `[REPRODUCED]` | retention과 compaction 경계 분리 |
| DBO-06 | recover 자기보고 눈멂 + 死 필드 | DBF-09·10 | checksum/version/세대 노출 후 손상 진단 가능 |
| DBO-07 | stored-None vs absent 모호 | DBF-08 `[OBSERVED]` | tombstone/sentinel 도입 후 구분 |
| DBO-08 | rename 후 parent-dir fsync 부재 | C NEW-5 `[HYPOTHESIS]` | 전원손실 시 rename 내구성(이 노드선 재현 불가, 환경 의존) |

## 2. 충돌 / 범위 주의
| ID | 항목 | 상태 |
|---|---|---|
| DBO-09 | "snapshot이 진실과 분리되는가"(R1) | B: 메모리 snapshot 객체는 *dump 시점 계산값*이라 stale 캐시 아님 `[REFUTED/PARTIAL]` ↔ C: 디스크 `data.snap` 파일은 복구 진실과 다름 `[REPRODUCED]`. **충돌 아님 — 서로 다른 대상**(메모리 객체 vs 디스크 파일). G-2는 *디스크 파생상태* 기준 성립 |

## 3. HYPOTHESIS (실행 미검증)
| ID | 가설 | 검증 필요 |
|---|---|---|
| DBH-01 | 다중 writer 동시성이 색인/로그 손상 | 동시 set 재현(현 PoC 단일 writer 가정) |
| DBH-02 | fsync의 실제 전원손실 내구성 | 환경상 이 노드서 재현 불가 — 호스트 의존 |
| DBH-03 | 대규모/장시간 메모리·지연 | 미측정, 추정 금지 |
