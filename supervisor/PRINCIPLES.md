# PRINCIPLES — DB 도메인 캐논 + 3-도메인 교차판정

> ROS 라운드 3 · 감독관(D) · 2026-06-18 · 실측(FACTS)에서 도출.
> **핵심 임무: G-1·G-2·G-3가 3번째 독립 도메인에서 재현되어 Law 후보로 승격되는가.**

---

## 파트 1 — DB 엔진 고유 패턴 (도메인 캐논, DB-Pn)

### DB-P1. Serialization Asymmetry — 두 직렬화 경로가 같은 입력에 다른 신원을 준다 ★DB 고유
로그 replay(`data.log`, 줄당 JSON)는 `1`(int)과 `"1"`(str)을 별개로 보존하나, snapshot(`data.snap`, 전체 dict `json.dump`)은 int 키를 `"1"`로 강제해 병합→소실(DBF-07). **재시작 후 살아남는 데이터가 "그 사이 스냅샷이 있었는가"에 의존.** 검색·보안 도메인엔 없던 결함.
> **규칙:** 모든 직렬화 표면이 키/값 신원을 동일하게 보존해야 한다. 다중 경로(WAL vs snapshot)는 신원 등가성을 명시 검증.

### DB-P2. WAL ≠ Ledger — compaction이 retention을 겸하면 역사가 사라진다
snapshot이 WAL을 truncate하면서 history/delete/timestamp가 조용히 소거(DBF-04). 로그를 "내구 큐"로 쓰는 것과 "영구 원장"으로 쓰는 것을 혼동.
> **규칙:** compaction 경계와 retention 경계를 분리. 원장이 필요하면 별도 보존.

### DB-P3. Recovery Laundering — 복구가 commit된 진실을 세탁한다
snapshot durable과 log truncate가 비원자적이면, 그 사이 crash가 **이미 commit·fsync된 write를 흔적 없이 롤백**(DBF-02). recover 없는 snapshot은 전 데이터 소거(DBF-03). 복구가 "정상 종료"처럼 보이며 데이터를 지운다.
> **규칙:** 복구 순서는 "새 상태 durable 확인 후에만 옛 것 폐기". 복구는 무엇을 버렸는지 보고.

### DB-P4. One Torn Record Bricks All — 단일 손상이 전체 복구를 막는다
찢어진 로그 한 줄(끝/중간)이 완전 durable한 앞 레코드까지 접근 불가로 만든다(DBF-05).
> **규칙:** per-record 검증 + 손상 레코드 격리, 나머지 복구 진행(부분 복구 > 전무).

---

## 파트 2 — 캐논 후보 G-1·G-2·G-3의 3-도메인 교차판정 (ROS 검증 핵심)

| 후보 | 보안(R1) | 검색(R2) | **DB(R3)** | 누적 판정 |
|---|---|---|---|---|
| **G-1** 거짓은 명시 주장 아닌 *침묵한 갭*에 산다 | ✓ silent blindness | ✓ SF-20·21 | **✓ `[REPRODUCED]`** DBF-14·15 (모든 명시주장 참, 위험은 unsaid) | **3/3 → Law 후보** |
| **G-2** 스냅샷/파생상태는 진실과 분리되어 늙는다 | ✓ baseline drift | ✓ index drift | **✓ `[REPRODUCED]`** DBF-01(snap≠truth), DBF-03 | **3/3 → Law 후보** |
| **G-3** 자기상태 정직보고 못하면 무용 | ✓ false-health | ✓ no-health+crash | **△ `[PARTIAL]`** DBF-09·10 진단은 맞으나 C가 "useless 과함"으로 강등(의도 경로선 정상) | **2.5/3 → Candidate 유지** |

### 승격 판정 (Candidate→Law 규칙 적용)
- **G-1 → Law 후보**: 3 독립 도메인 [REPRODUCED]. 반례 공격(B의 R10·C 자기반증)에서 *G-1 자체*는 무너지지 않음. **반례 생존 확인 시 Law 승격 가능** — 단 G-1을 직접 겨눈 반례 공격은 아직 미실시 → "Law 후보, 반례 통과 대기".
- **G-2 → Law 후보**: 3 독립 도메인 [REPRODUCED]. **반례 생존**: B R1이 "메모리 snapshot 객체는 stale 캐시 아님"으로 부분 반박했으나, 이는 *디스크 파생상태*를 겨눈 G-2를 무너뜨리지 못함(대상이 다름, DBO-09). 반례를 받고 경계가 정밀해진 채 생존 → **G-2가 가장 Law에 근접**.
- **G-3 → Candidate 유지 (승격 실패, 정밀화)**: DB에서 PARTIAL. C가 "unsafe at edges ≠ useless"로 과장 거부. **경계 명확화**: G-3는 "무용"이 아니라 "*가장자리에서* 자기상태를 못 말하면 그 가장자리에서 위험". 명제를 약화해 재정의 필요.

> **이 차등 결과가 ROS의 핵심 증거다.** 같은 엔진이 G-1·G-2는 3도메인서 승격시키고 G-3는 정직하게 강등했다 — 무비판 일괄 승격이 아니라 *증거로 경계를 그음*.

---

## 파트 3 — 도메인 특수 재확인 (이식 거부)
- 보안 P-02(방어=공격표면)·P-03(window flush)은 라운드 2서 이미 검색엔진서 약함 판정. DB에서도 직접 대응물 약함(방어/시간창 시스템 특유) — **무비판 이식 안 함** 일관.
- 새 도메인은 *자기* 캐논(DB-P1~4)이 자란다 — 캐논은 도메인별 + 교차 공통(G-n) 2층 구조.
