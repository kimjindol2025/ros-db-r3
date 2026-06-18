# NEXT-ARCHITECTURE — 차세대 DB 엔진 설계 규칙

> ROS 라운드 3 · 감독관(D) · 2026-06-18 · FACTS/PRINCIPLES에서 도출. 코드 아님 = 규칙.
> 감독관 금지: 성능 수치 추정. 각 규칙은 실측 근거.

## A. 복구 정합 (Recovery Laundering 면역) — DB-P3·G-2
1. **복구 순서: 새 상태 durable 확인 후에만 옛 것 폐기.** snapshot rename → fsync 확인 → 그 다음 log truncate. 역순/비원자 금지. (근거 DBF-02)
2. **recover 없는 snapshot 금지.** 빈 인메모리 덤프 거부 또는 적재 강제. (근거 DBF-03)
3. **복구는 무엇을 버렸는지 보고**(rolled-back/skipped 카운트). (근거 DBF-02·03)

## B. 손상 견고성 (One Torn Record 면역) — DB-P4
4. **per-record 검증 + 손상 격리.** 한 줄 손상이 전체 brick 금지, 앞부분 복구 진행. (근거 DBF-05)
5. **load 무결성 검사(checksum/length).** raw traceback 대신 진단. (근거 DBF-05·DBF-09)

## C. 표현=신원 (Serialization Asymmetry 면역) — DB-P1·G(표현)
6. **모든 직렬화 표면이 키/값 신원 동일 보존.** WAL과 snapshot의 신원 등가성 명시 검증(int/str/유니코드 NFC-NFD). (근거 DBF-07)
7. **stored-None vs absent 구분**(tombstone/sentinel). (근거 DBF-08)

## D. 원장/보존 (WAL≠Ledger) — DB-P2
8. **compaction 경계 ≠ retention 경계.** 역사 필요시 별도 보존, truncate가 delete/timestamp 소거 금지. (근거 DBF-04)

## E. 자기보고 (G-3) — DBF-09·10
9. **recover/verify가 진실 보고**: 세대·checksum·version·corruption 노출. **死 필드(snap_lsn) 금지** — 정보 못 나르는 필드가 truth-tracking 위장. (근거 DBF-09·10)

## F. 엔진(메타) 규칙 — ROS 자체
10. **`[FIXED]`는 재공격 통과로만.** 위 전부 현재 `[OPEN]`.
11. **claimed/observed 영구 분리.** A의 명시 주장은 정직(DBF-14), 위험은 *침묵한 갭*(DBF-15, G-1) → 다음 라운드는 "말 안 한 것" 먼저.
12. **실패도 자산.** B/C 자기반증 3건(DBF-11~13)도 보존 — 무엇이 *아닌지*(volume churn은 안전, lsn=0은 건전)도 지식.

## 우선순위 (실측 기반)
1. **복구 정합(A1~3)** — commit 롤백/전 데이터 소거가 가장 치명. 최우선.
2. **손상 격리(B4·5)** — 한 줄이 전체 brick 방지.
3. **표현=신원(C6)** — 재시작 결과가 스냅샷 타이밍에 의존하는 비결정성 제거.
4. **자기보고(E9)** — 死 필드 제거 + 진실 노출.

> 미해결로 남김(정직): 동시성 손상(DBH-01 미재현), fsync 전원손실 내구성(DBH-02 환경 의존), 대규모(DBH-03 미측정). 추정 금지.
