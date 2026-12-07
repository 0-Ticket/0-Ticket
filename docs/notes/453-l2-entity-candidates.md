---
issue: 453
date: 2026-12-08
owner: Juhyeok0603
plan: 453-l2-entity-candidates.md
supersedes: []
---

# L2 Ticket 분류가 벡터 유사도 대신 공격자 측 엔티티로 후보를 찾는다

## 한 일

(개발 중)

## 계획과 달라진 점

- **`tests/fixtures/`의 문서용 IP 대역은 파이썬 `ipaddress`에서 `is_global`이 False다**(`203.0.113.0/24`도
  `is_private`가 True다). 그래서 방향 추정의 "공인 IP가 있는 쪽이 바깥" 가지는 규칙을 지킨 샘플로 밟을 수
  없다. 샘플은 자산 값이 어느 역할에 있는지로만 추정을 확인하고, 자산이 없으면 `unknown`이 기대값이다.
  공인 IP 가지는 `tests/test_l2_direction.py`에서 값 하나로만 확인한다(로그 샘플이 아니다).
- **자산(`contracts/common/asset.schema.json`)에는 `role`이 없다.** `entity`는 (type, 정규화 값)뿐이다.
  그래서 추정은 "자산 값과 같은 엔티티가 `src`에 있나 `dst`에 있나"로 한다.

## 다음 사람이 알아야 할 것

(개발 중)

## 확인 방법

(개발 중)
