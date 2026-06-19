# ROS Round 3.5 — VERDICT (Law → Architecture → Implementation → Attack)

> 감독관(D) · 2026-06-19 · 질문: **법칙/아키텍처가 실제로 더 나은 구현을 만드는가? [OPEN]이 [FIXED]로 승격되는가, 수정이 새 구멍을 내는가(P-03)?**
> A v2 재구현(19e6f08) · B 재공격(14d4a57). 둘 다 독립, /tmp fault-injection 실측.

---

## 판정: ✅ 법칙은 더 나은 구현을 만든다 — **단, 수정은 여전히 주장이다(P-03 재입증)**

NEXT-ARCHITECTURE 적용으로 5개 [OPEN] 중 **3개가 재공격 통과 [FIXED]**, 2개는 부분/잔여. "고쳤다"의 절반이 재공격에서 깎였다.

| DBF | NEXT-ARCH 규칙 | 재공격 결과 | 승격 |
|---|---|---|---|
| **DBF-02** recovery laundering | A1 (temp→fsync→rename→dir fsync→durable 후 truncate) | snapshot **전 단계 SIGKILL 주입**에도 INTACT(B가 A의 inspection-only를 fault-injection으로 실증) | **[FIXED]** ✅ |
| **DBF-07** 직렬화 비대칭 | C6 (키 타입태그) | int/str/bool/float 전부 distinct | **[FIXED]** ✅ |
| **DBF-09/10** 자기보고 눈멂 | E9 (verify/health, 死필드 제거) | health=False 노출, snap_lsn 부재 | **[FIXED]** (minor) ✅ |
| **DBF-03** 데이터 소거 | A2 | (a) snapshot-without-recover=[FIXED] / (b) **recover-then-lose-then-snapshot=[REPRODUCED]** 손실을 clean snapshot으로 세탁 | **PARTIAL** |
| **DBF-05** torn line brick | B4/B5 (crc 격리) | JSON-text 손상=[FIXED] / **non-UTF8 torn tail·unknown-op=[REPRODUCED]** 전체 brick, DB 자기쓰기로 self-reachable | **PARTIAL (over-claimed)** |

---

## Round 3.5가 입증한 것

### 1. 법칙 → 아키텍처 → 구현 체인은 작동한다
가장 강한 증거: **DBF-02 recovery laundering이 crash-injection까지 통과**. A1 규칙(durable 확인 후에만 truncate + idempotent last-writer-wins replay)이 snapshot의 모든 중단 지점(after_temp_fsync/after_replace/after_dir_fsync/after_verify/during_truncate)에서 데이터 정합성을 지켰다. delete resurrection도 없음. **법칙이 실제로 더 견고한 설계를 만들었다.**

### 2. 그러나 수정은 여전히 주장이다 (P-03 재입증 — 이번 라운드 핵심)
- A의 **DBF-05 "닫음"은 over-claim**: crc 격리가 `_unframe` try 안에서만 돌아, (a) non-UTF8 torn tail은 text-mode 디코딩서 격리 *전* crash, (b) unknown-op는 `_apply`서 try *밖* raise → 둘 다 전체 brick. **DB 자신의 쓰기가 멀티바이트 문자 중간 crash로 self-reachable** = 외부 공격 아닌 내재 결함.
- A의 **DBF-03도 잔여**: 손상 snapshot이 키 드롭 후 WAL은 이미 truncated → recover가 `snapshot_corrupt`에 raise 안 함 → 손실을 gen+1 clean snapshot으로 세탁(public API 재현).
- → "재공격 통과 전엔 [FIXED] 아님"이 또 입증. A가 직접 before/after를 돌렸음에도 B의 독립 fault-injection이 2개를 깎았다.

### 3. 메타 — 재공격은 빌더의 자기평가를 *양방향*으로 교정한다
- **위로**: A가 "닫음"이라 한 DBF-05를 B가 "부분만, 더 나쁨(self-reachable)"으로 격상.
- **아래로**: A가 정직히 인정한 "mid-WAL divergence" 새 결함을 B가 **격하** — set이 절대값 저장이라 후속 op가 버려진 op에 의존 안 함, intent-consistent 유지. A의 자기 결함 평가가 *과대*였다.
- → 빌더의 자기판정(긍정이든 부정이든)조차 독립 재공격이 교정한다. claimed≠observed가 *수정자 본인의 비관*에도 적용.

---

## 새 결함 (P-03, v2가 만든 것)
- **P-03-B**: DBF-05 격리가 framing 파싱 전(text decode)·apply(unknown op)에서 못 막음 → 부분 brick. self-reachable.
- **P-03-A**: recover-then-lose-then-snapshot laundering 잔여(snapshot_corrupt 무raise).
- **P-03-C**: 손상 snapshot recover 후 in-mem generation(0) vs reported(1) 불일치.

## 자기반증 (B, 정직)
- P-03-B를 "외부 변조뿐"으로 치부하려다 self-reachable 확인(강화).
- DBF-03 internal-poke 재현을 public-API로 재유도.
- A의 mid-WAL 결함을 격상 못 하고 *격하*(절대값 저장 op model).

---

## 결론 / 다음
- **Round 3.5 = 법칙의 실용성 입증**: NEXT-ARCH가 3개 결함을 재공격까지 통과시켜 닫음(특히 DBF-02 crash-injection). 법칙→설계→구현이 종이가 아님.
- **동시에 P-03 재입증**: 5개 중 2개는 수정이 불완전/새 표면. [FIXED]는 재공격 게이트 없인 불가.
- **다음 바퀴(3.6 후보)**: DBF-05 격리를 framing/apply 밖으로 끌어내고(per-byte 손상 + unknown-op 격리), DBF-03 recover-partial에 raise 추가 → B 재재공격. P-03-A/B/C가 [FIXED] 되는지.
- G-2 연결: DBF-02 [FIXED](올바른 recovery 순서가 seam 닫음)는 G-2 정밀화와 정합 — *재계산+원자성*이 한 방향 seam을 닫을 수 있음을 구현으로 확인. 단 DBF-03 잔여 seam은 G-2가 여전히 산다는 증거.
