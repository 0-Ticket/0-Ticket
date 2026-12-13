---
issue: 478
date: 2026-12-13
owner: Juhyeok0603, Pandyo
plan: 478-incident-attacker-side.md
supersedes: []
---

# Incident 공격자 측 표시의 두 단계를 한 PR로 마무리한다

## 한 일

- `.agents/skills/soc-done/SKILL.md`와 원본 `prompts/done.md`를 읽고 적용했다. 코드 재검토 통과 HEAD `91873eb` 이후에는 이 마무리 기록만 추가하며 코드·시드·기존 기록을 고쳐 쓰지 않는다.
- 한 PR 범위는 계획 `b465e32`, 백엔드 `9d97efb`·`461326b`·`1ce451a`, 프런트 `2b41621`·`180164b`·`91873eb`다. 응답 필드와 서버 집계, flow 화살표, 공격자 측 표·노드, Python 3.13 IPv4 매핑 정규화와 flow 기준 부제가 D-110의 같은 기준으로 이어진다.
- 백엔드 기록 `478-incident-attacker-side.md`, 프런트·부제 기록 `478-incident-attacker-side-frontend.md`, 정규화 기록 `478-incident-attacker-side-ipv6.md`를 대조했다. 각 단계의 결과는 당시 상태를 기록한 것이며 아래 최종 결과와 구분한다.
- 백엔드 `pr-478-draft.md`와 `/tmp/478-pr-draft.md`를 읽고 최종 내용을 `/tmp/478-pr-integrated-draft.md` 한 파일로 통합했다. 초기 백엔드 초안의 "시드 수정 없음"은 후속 시드 행 추가 전 상태이고, 초기 프런트 초안의 287건 결과는 후속 회귀 테스트 전 상태이므로 통합 초안에는 최종 내용만 썼다.

## 계획과 달라진 점

새로운 변경 없음. 시드 기존 행 유지·새 행 추가, 표 모집단 유지와 같은 IP의 그래프+수동 fixture 검증, 소유자의 B 스타일·flow 부제 확정은 기존 기록의 승인 사항을 따른다. 추가 코드 변경은 하지 않는다.

## 다음 사람이 알아야 할 것

- 소유자 전달에 따라 `91873eb` 코드 재검토 통과를 기록한다. 검토자는 Python 4107건 및 정규화 629개 사례의 서버 일치, 기본 pnpm test 3회 각 292건 통과를 확인했다. maxWorkers=2는 2회 중 1회 기존 review 테스트가 실패했으며 기준·최종의 부하별 반복 실행으로 변경 무관 판정했다. 이는 검토자 확인 결과이고 이번 마무리 실행 결과와 구분한다. maxWorkers=2의 보편적인 안정성을 주장하지 않는다.
- Pen 시안 이미지 대조는 미실시다. 기존 허용 범위의 비파괴 JSON 읽기로 THzQa 관계 그래프 프레임의 문구·구조만 대조했다. 데이터 근거가 없는 위험 경로·HTTP 요청 선 라벨·단계·자산 종류는 만들지 않았다.
- D-075의 전후 PNG는 `/tmp/478-screenshots/`에 있으며 통합 PR 초안에 실제 첨부 목록이 있다. 사람이 PR에 업로드해야 한다. 기본 전후 그래프는 `before-{6,7}-graph.png`와 최종 부제의 `after-subtitle-{6,7}-graph.png`, 최종 Entity 보기는 `after-subtitle-{6,7}-entity-graph.png`다. 표는 `before-{6,7}-entities.png`와 `after-{6,7}-table-admin.png`다.
- weak·미확인 선 예시 `after-final-sample.png`는 최종 부제 코드로 다시 캡처했다. 양쪽 flow 예시 `after-subtitle-both-flow.png`·`after-subtitle-both-flow-inspector.png`와 함께 브라우저 합성 응답이다. 실제 개발 DB 결과로 세지 않는다.

### 후속 후보 (코드·시드는 이번에 바꾸지 않음)

1. **프런트 병렬 테스트 불안정**: 기본 병렬 및 maxWorkers=2 모두 간헐 실패 이력이 있다. 기존 테스트의 비동기 대기·부하 의존성을 별도 조사한다. 이번 작업에서 timeout·테스트 제외·설정을 바꾸지 않았다.
2. **ui_seed.json 끝 줄바꿈**: 파일이 개행으로 끝나지 않는 것을 확인했다. 현재 유효한 JSON이며 이번 마무리에서 포맷이나 시드 내용을 바꾸지 않았다.
3. **ui_read.py의 direction._FIXED_DIRECTION 사용**: 확인 소스 목록을 L2와 공유하기 위한 private 상수 의존이다. 향후 공개 인터페이스가 필요하면 별도로 계획한다. 이번에 별도 화면용 목록을 만들지 않았다.
4. **attacker_entities 상한 없음**: 백엔드가 모든 Alert의 join_keys를 모아 trusted 우선·종류/값 순으로 반환한다. 현재 상한을 추가하지 않았으며 응답 규모가 문제가 되면 규칙·기존 호출자를 고려해 별도로 정한다.
5. **flow 양끝이 아닌 IP 부제**: flow가 있는 관측에서는 해당 IP가 started/received 어느 쪽과도 일치하지 않으면 연결 역할을 만들지 않는다. 다른 역할 근거가 없는 flow 관측뿐이면 종류 IP만 표시한다. flow 없는 다른 관측이 있으면 그 기존 역할은 남을 수 있다. 새로운 판정·문구를 이번 마무리에서 정하지 않는다.

## 확인 방법

개인 `config/local.toml`·`.env` 없는 git archive 복사본 `/tmp/478-done-validation`에서 실행했다. 저장소 기본 마커 제외를 유지하며 테스트를 새로 건너뛰지 않았다. 이전 개발 단계의 DB·Qdrant 1104건 통과는 백엔드 기록에 있고 이번 기본 검사와 구분한다.

최종 결과(이번 실행):

| 검사 | 결과 | 증거 로그 |
|---|---|---|
| uv run ruff format . | 680개 변경 없음 | /tmp/478-done-format.log |
| uv run ruff format --check . / ruff check . | 통과 | /tmp/478-done-format.log |
| uv run pytest | 4107 passed, 1126 deselected(기본 마커), 종료 0 | /tmp/478-done-pytest.log |
| pnpm contracts:check | 42개 일치 | /tmp/478-done-frontend-checks.log |
| pnpm lint | 통과, 기존 flow-chart 경고 1건 | /tmp/478-done-frontend-checks.log |
| 기본 pnpm test (추가 옵션 없음) | 20파일 292 passed, 종료 0 | /tmp/478-done-frontend-test.log |
| pnpm build | 통과, 기존 chunk 크기 안내 | /tmp/478-done-frontend-checks.log |

이번 최종 실행에서는 간헐 실패가 없었다. 이전 실패 이력과 검토자 판정은 위 절과 각 단계 기록을 참조한다. 동일 검사를 추가 반복하거나 무관한 설정을 고치지 않았다.

## 완료 기준 대조

- flow IP–IP 방향과 비IP 기존 역할 유지: 회귀 테스트·개발 DB 캡처로 확인.
- 옛 미확인 Alert 구분과 고정 소스 확인 여부: 백엔드 샘플·프런트 테스트로 확인.
- 같은 IP의 Incident별 측 차이: Incident 6/7 그래프와 수동 fixture로 확인(표 모집단 유지 결정).
- 공격자 키와 L2 join_keys 일치: 백엔드 테스트로 확인.
- 측 열·공격자 우선 정렬·필터: 프런트 테스트·화면으로 확인.
- 손으로 만든 샘플·기존 필드 유지: fixture·계약 검사로 확인.
- 계획·백엔드·프런트·IPv6·마무리 기록 존재, 새 환경변수 없음, 비밀·원본 로그 커밋 없음.
- 사람이 확인/진행: PR에 PNG 첨부, 통합 초안 검토·push·PR 생성·머지. 실 SIEM·실 모델 호출은 이 표시 작업의 검증 범위에 없다.
