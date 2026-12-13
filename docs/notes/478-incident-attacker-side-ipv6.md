---
issue: 478
date: 2026-12-13
owner: Juhyeok0603, Pandyo
plan: 478-incident-attacker-side.md
supersedes: []
---

# IPv4 매핑 IPv6 키를 서버 Python 3.13과 같은 표기로 비교한다

## 한 일

- 첫 프런트 기록 `478-incident-attacker-side-frontend.md` 이후 검토에서 찾은 정규화 오류만 수정했다. URL 파서가 만든 `::ffff:<hex>:<hex>`를 점 표기 `::ffff:a.b.c.d`로 바꿔 Python 3.13 서버 함수와 맞춘다.
- 수동 fixture의 잘못된 매핑 기대값을 고치고 서버 함수로 확인한 다른 매핑 주소, 일반 IPv6, scope, 비매핑 IPv4 호환 주소 사례를 추가했다.
- trusted 공격자 키와 표·노드 표시, 서로 다른 매핑 IP 두 끝점의 flow 화살표(Ticket/Entity 보기), 정방향·역방향 직접 연결 목록을 회귀 테스트로 확인한다. 패킷 role은 flow와 반대로 두어 단순 fallback으로 통과하지 못하게 했다.

## 계획과 달라진 점

없음. 검토자가 지적한 기존 동작 오류 수정이다. 부제·범례·스타일과 백엔드·API·계약·시드는 바꾸지 않았다.

## 다음 사람이 알아야 할 것

- Python 3.13.2의 실제 `soc.entities.normalize_entity_value` 결과와 normalization 13개 + mapped_flow 2개를 직접 비교해 모두 일치했다.
- `2001:DB8::0001` → `2001:db8::1`, `fe80::1%ETH0` scope 대소문자 유지, 비매핑 `::192.0.2.1` → `::c000:201` 동작은 유지한다.
- 기존 병렬 테스트 불안정은 검토자가 기준·최종의 부하별 반복 실행으로 변경 무관 판정했다는 전달을 받았다. 이번 maxWorkers=2 실행은 통과했으나 해당 옵션이 항상 안정적이라고 판단하지 않는다. 관련 설정·기존 테스트 timeout을 바꾸지 않았다.

## 확인 방법

- 수정 전 회귀: 2 failed / 5 passed(정규화 기대값 및 trusted 매칭 누락).
- 수정 후 해당 파일: 7 passed.
- 실제 Python 서버 함수와 수동 fixture: 15개 비교 일치.
- `pnpm contracts:check`: 42개 일치.
- `pnpm lint`: 통과(기존 flow-chart.tsx 경고 1건).
- `pnpm test --maxWorkers=2`: 288 passed, 19개 파일. 이번 실행 실패 없음.
- `pnpm build`: 통과(기존 chunk 크기 안내). 새 테스트의 direction 문자열 타입 오류는 명시적인 inbound 값으로 고친 뒤 빌드에 포함했다.
