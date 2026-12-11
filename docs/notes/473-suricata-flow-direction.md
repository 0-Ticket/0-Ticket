---
issue: 473
date: 2026-12-11
owner: Juhyeok0603
plan: 473-suricata-flow-direction.md
supersedes: []
---

# Suricata flow 양 끝으로 L2 방향 판정을 보정한다

## 한 일

**바뀐 것 한 줄**: Suricata 알럿의 연결 양 끝(`suricata.eve.flow.*`)을 정규화가 Alert `details.flow`에
남기고, L2 분류가 패킷 역할이 아니라 그 값으로 공격자 쪽 IP를 고른다.

왜: `role`은 패킷 기준이라 응답 쪽 알럿(`direction`이 `to_client`)에서 `source.ip`가 우리 서버로
뒤집힌다. 그러면 서로 다른 공격자의 활동이 **공용 목적지 서버 IP**로 같은 Incident 후보에 오를 수
있었다. flow 양 끝을 보면 어느 쪽이 연결을 시작했는지가 정해져, 패킷이 뒤집혀도 같은 조인 키가 나온다.

시작한 쪽이 곧 공격자는 **아니다**(C2로 나간 연결은 침해된 우리 호스트가 시작한다). 그래서 flow는
방향 판정에만 쓰고, 공격자 쪽을 고르는 규칙(자산 조회 → 공인 IP)은 D-103 그대로 두되 패킷 끝이 아니라
flow 끝에 적용한다. 결정은 D-108이다.

| flow 상태 | 방향 | 공격자 측 IP 키 | 강도 |
|---|---|---|---|
| 양 끝 있고 `flow.dst`만 우리 자산 | inbound | `flow.src` | trusted |
| 양 끝 있고 `flow.src`만 우리 자산 | outbound | `flow.dst` | trusted |
| 양 끝 있고 자산·공인 IP로 못 가림(양쪽이 모두 자산이어도) | unknown | `flow.src` | weak |
| `flow` 없음·한쪽만·형식 오류 | D-103 그대로 | D-103 그대로 | D-103 그대로 |

IP가 **아닌** 엔티티(도메인·계정 등)와 flow 양 끝이 아닌 IP 엔티티는 flow가 정한 방향으로 기존 역할
규칙을 그대로 따른다. `target`과 역할 없는 엔티티는 여전히 잇지 않는다.

바꾼 파일은 둘뿐이다. `src/soc/normalize/mapping.py`가 `_suricata_flow()`로 양 끝을 읽어
`details["flow"]`에 넣고, `src/soc/l2/branch/direction.py`가 `flow_ends()`·`_flow_direction()`으로
방향을 읽어 `orientation()`과 `join_keys()`에 쓴다. 나머지는 샘플·테스트·문서다. 계약 파일·마이그레이션·
설정 키·API 필드·`_GRAPH_QUERY`는 건드리지 않았다. 피어 쪽도 같은 `join_keys`를 쓰므로(`graph.py:163`)
씨앗과 피어가 같은 규칙으로 판정된다.

### 단계 0 측정 — 통과 (2026-12-11)

`docker compose up -d`로 개발용 PostgreSQL(5433)을 띄우고 `raw_records`의 수집분 전수를 셌다.
운영 ELK(`ELK_URL`이 가리키는 사설망 주소)는 이 컴퓨터에서 TCP 연결이 시간 초과돼 쓰지 못했다.
그래서 **표본은 "수집된 알럿"이고 운영 ELK 전체가 아니다**(suricata.yaml 주석의 29,019건과 같은 표본).

**소스별 분모** (`raw_records`의 `kind='alert'`, `_source.event.module` 기준):

| 소스 | 분모 | `flow` 양 끝 있음 | `transaction.client_ip` 있음 |
|---|---|---|---|
| suricata | 29,019 | **29,019 (100%)** | 0 |
| modsecurity | 186 | 0 | 186 (100%) |
| nginx | 8 | 0 | 0 |
| (module 없음) | 3 | 0 | 0 |

`flow`는 suricata에만 있고 suricata에는 빠짐없이 있다. ModSecurity는 이번 변경 대상이 아니지만
`client_ip` 채움률도 같이 봤다(186/186).

| 항목 | 값 | 비율 |
|---|---|---|
| suricata 알럿 총계 | 29,019 | — |
| `suricata.eve.flow.src_ip` 있음 | 29,019 | 100% |
| `suricata.eve.flow.dest_ip` 있음 | 29,019 | 100% |
| 양 끝이 모두 있고 IP 형식도 유효 | 29,019 | 100% |
| 한쪽만 있음 / 둘 다 없음 / 형식 오류 | 0 / 0 / 0 | 0% |
| flow 양 끝 = 패킷 양 끝(`source.ip`·`destination.ip`) | 29,007 | 99.959% |
| **flow 양 끝이 패킷과 뒤집힘** | **12** | **0.041%** |
| 그 밖의 조합(짝이 안 맞음) | 0 | 0% |
| **`flow.src_ip`가 패킷 양 끝에 없음** | **0** | **0%** |
| `suricata.eve.direction` 있음 | 29,019 | 100% |
| `suricata.eve.alert.direction` 있음 | **0** | **0%** |

`direction`과 뒤집힘이 **정확히 1:1**이다. `to_server` 29,007건은 모두 `same`, `to_client` 12건은 모두
`flipped`다. 그 밖의 조합이 없다.

뒤집힌 12건의 성격(서명별, 공인·사설 구성):

| `direction` | 서명 | 건수 | flow 출발지 사설 | flow 목적지 사설 |
|---|---|---|---|---|
| to_client | GPL WEB_SERVER 403 Forbidden | 7 | 4 | 7 |
| to_client | SURICATA HTTP unable to match response to request | 4 | 0 | 4 |
| to_client | SURICATA HTTP Response excessive header repetition | 1 | 0 | 1 |

전부 응답 쪽 알럿이고 flow 목적지(=우리 웹서버)가 12/12 사설이다. 서로 다른 `flow.src_ip`가 9개다.

**판정: 게이트 통과.**

1. flow 양 끝이 100% 채워져 있고 형식 오류가 없다 → 계획 1·2번이 성립한다.
2. `flow.src_ip`가 패킷 양 끝 밖에 있는 건이 0이다 → **계획 3번의 "`_GRAPH_QUERY` 유지" 전제가
   측정으로 확인됐다.** SQL을 고치지 않는다.
3. 이슈 본문이 적은 `suricata.eve.alert.direction`은 **존재하지 않는다**(0건). 실제 경로는
   `suricata.eve.direction`이다. 계획이 이 필드를 코드에서 쓰지 않기로 해 둔 덕에 영향은 없다.

**이 표본에서의 효과 크기(아래 "다음 사람이 알아야 할 것"의 구간별 표와 같이 읽어라).**
보정이 판정을 바꾸는 후보는 뒤집힌 12건뿐이고, 그중 8건은
flow 출발지가 공인 IP라 오늘의 추정(`_guess`의 공인 IP 가지)도 이미 OUTBOUND로 읽어 공격자 쪽
(`dst`)을 맞게 고른다. 자산이 등록되지 않은 상태에서 **실제로 틀린 키가 나오는 것은 양쪽이 모두
사설인 4건**이다(오늘은 role `src` = 우리 서버로 weak 연결된다). 29,019건 중 4건이다. 자산을 등록하면
오늘 코드도 이 4건을 맞게 읽는다. 즉 이 작업은 **자산 등록에 의존하지 않고 맞게 읽도록 만드는
정확도 보정**이고, 알럿 수로 본 영향 범위는 0.04% 미만이다.

```sql
-- 1번. raw_records(JSON 글자)에서 재는 질의. 읽기만 한다.
-- original_text를 그대로 ::jsonb로 캐스팅하면 D-049가 남긴 \u0000·\udXXX 6글자 escape 때문에
-- "unsupported Unicode escape sequence"로 실패한다. 아래처럼 먼저 바꿔야 돈다(실제로 돌린 형태다).
WITH hit AS (
    SELECT replace(replace(original_text, E'\\u0000', ''), E'\\ud', E'\\\\ud')::jsonb -> '_source' AS src
    FROM raw_records
    WHERE kind = 'alert'
), suri AS (
    SELECT src FROM hit
    WHERE src #>> '{event,module}' = 'suricata'
       OR src #>> '{kibana,alert,original_event,module}' = 'suricata'
), f AS (
    SELECT src #>> '{suricata,eve,flow,src_ip}'        AS fsrc,
           src #>> '{suricata,eve,flow,dest_ip}'       AS fdst,
           src #>> '{source,ip}'                       AS psrc,
           src #>> '{destination,ip}'                  AS pdst,
           src #>> '{suricata,eve,direction}'          AS eve_dir,
           src #>> '{suricata,eve,alert,direction}'    AS alert_dir
    FROM suri
)
SELECT count(*)                                                        AS total,
       count(*) FILTER (WHERE fsrc IS NOT NULL)                        AS flow_src,
       count(*) FILTER (WHERE fdst IS NOT NULL)                        AS flow_dst,
       count(*) FILTER (WHERE fsrc IS NOT NULL AND fdst IS NOT NULL)   AS both_sides,
       count(*) FILTER (WHERE fsrc IS NULL AND fdst IS NULL)           AS neither,
       count(*) FILTER (WHERE (fsrc IS NULL) <> (fdst IS NULL))        AS one_side_only,
       count(*) FILTER (WHERE fsrc IS NOT NULL AND fdst IS NOT NULL
                          AND NOT (pg_input_is_valid(fsrc, 'inet')
                               AND pg_input_is_valid(fdst, 'inet')))   AS invalid_ip,
       count(*) FILTER (WHERE (fsrc, fdst) = (psrc, pdst))             AS same_as_packet,
       count(*) FILTER (WHERE (fsrc, fdst) = (pdst, psrc))             AS flipped,
       count(*) FILTER (WHERE fsrc IS NOT NULL AND fdst IS NOT NULL
                          AND (fsrc, fdst) <> (psrc, pdst)
                          AND (fsrc, fdst) <> (pdst, psrc))            AS other_pair,
       count(*) FILTER (WHERE fsrc IS NOT NULL
                          AND fsrc <> ALL (ARRAY[coalesce(psrc, ''),
                                                 coalesce(pdst, '')])) AS flow_src_not_in_entities,
       count(*) FILTER (WHERE eve_dir IS NOT NULL)                     AS has_eve_direction,
       count(*) FILTER (WHERE alert_dir IS NOT NULL)                   AS has_alert_direction
FROM f;

-- 방향 필드의 값 분포(필드 이름 확정용)
WITH hit AS (SELECT replace(replace(original_text, E'\\u0000', ''), E'\\ud', E'\\\\ud')::jsonb
                    -> '_source' AS src FROM raw_records WHERE kind = 'alert')
SELECT src #>> '{suricata,eve,direction}' AS eve_direction, count(*)
FROM hit
WHERE src #>> '{event,module}' = 'suricata'
   OR src #>> '{kibana,alert,original_event,module}' = 'suricata'
GROUP BY 1 ORDER BY 2 DESC;
```

`fsrc_not_in_entities`가 0이 아니면 계획 3번의 "`_GRAPH_QUERY` 유지" 전제가 깨진다. 측정에서는 0이었다.

`original_text`를 jsonb로 캐스트할 때 D-049의 `\u0000`·`\udXXX` 6글자 치환 때문에 그대로는
`unsupported Unicode escape sequence`가 난다. 위 질의처럼 `replace`로 먼저 지우거나 이스케이프해야 한다.

## 계획과 달라진 점

- **시작 IP 하나가 아니라 flow 양 끝을 저장한다.** 계획은 "확인된 시작 IP"로 적었지만, 방향 판정에는
  받은 쪽도 필요하다(`flow.dst`가 우리 자산이면 inbound). `details.flow`는 `src`·`dst`와 각 값의 원본
  필드 이름(`src_field`·`dst_field`) 네 개다. 양 끝이 모두 유효할 때만 넣는다.
- **flow 양 끝이 아닌 IP 엔티티는 기존 역할 규칙을 그대로 따른다.** 처음 구현은 flow가 있으면 IP
  엔티티를 **전부** 버렸는데, Codex 리뷰가 `common.yaml`의 `url.domain`·`destination.domain`이
  `domain_or_ip` 변환으로 type `ip`를 낼 수 있다고 지적했다(URL 호스트가 IP 리터럴인 경우). 그 키까지
  버리면 D-103이 잇던 근거가 사라진다. 그래서 **정규화 값이 flow 양 끝과 같은 IP 엔티티만** 건너뛴다.
  샘플 `suricata-flow-keeps-an-ip-that-is-not-a-flow-end`가 이 경계를 고정한다.
- **양쪽이 모두 우리 자산이면 `unknown`이다.** 처음 구현은 `flow.dst`가 자산인지 먼저 보고 맞으면
  inbound로 단정해서, 내부→내부 연결(측면 이동)에서 우리 호스트가 **trusted** 키가 됐다. 오늘의
  `_guess`는 같은 상황을 애매하다고 보고 `unknown`을 돌려준다(그러면 weak). Codex 리뷰가 잡았다.
  `_guess`와 같은 "한쪽만 우리 것일 때만 방향이 정해진다" 규칙으로 맞췄다. 샘플
  `suricata-flow-both-ends-are-our-assets`가 고정한다.
- **`tests/scenario_support.py`의 Ticket `origin`을 알럿 수로 고른다.** 알럿이 여러 개인 Ticket을
  담으려면 `origin`이 `scenario`여야 한다(마이그레이션 0111의 `tickets_origin_alert_count_check`,
  D-091). 하네스가 `auto`로 고정해서 다중 알럿 케이스(9d)가 CHECK 위반으로 실패했다. 알럿이 2개 이상일
  때만 `scenario`로 넣는다. 기존 케이스는 모두 알럿 1개라 영향이 없다.
- **`suricata.eve.direction`은 코드에서 쓰지 않는다.** 측정에서 `to_server`·`to_client`가 뒤집힘과
  정확히 1:1이어서 쓸 수도 있었지만, flow 양 끝만으로 시작한 쪽이 정해지므로 필드를 하나 덜 읽는다.
  이슈 본문이 적은 `suricata.eve.alert.direction`은 **존재하지 않는다**(0건).
- **`_GRAPH_QUERY`는 고치지 않았다.** 측정에서 `flow.src_ip`가 패킷 양 끝 밖에 있는 건이 0이라
  계획 3번의 전제가 확인됐다. 피어 쪽 SQL은 `p.entities`만 보지만 선택된 값이 항상 그 안에 있다.

## 랩 DB 100건 전후 비교 (2026-12-11)

계획의 완료 기준이다. 랩 DB 두 개를 `CREATE DATABASE ... TEMPLATE`으로 복사해 "전"을 보존하고,
사본에서 `reprocess --source suricata`로 `details.flow`를 채운 뒤 **분류만** 다시 돌렸다. 분석
(`soc.l2.analyze`)과 Case 색인은 호출 경로에 넣지 않았다. 도구는 랩 브랜치 `lab/473-reclassify`의
`tools/lab/`에 있고 이 브랜치에는 합치지 않는다. 이전에 분류된 Ticket(linked)만 되돌렸고 held·closed는
그대로 뒀다. 모델은 "전"을 만든 것과 같다.

| 항목 | 5시간 랩 전 → 후 | 주간 랩 전 → 후 |
|---|---|---|
| 분류 대상 Ticket | 93 → 93 | 88 → 86 |
| Incident 수 | 3 → 2 | 2 → 2 |
| Incident 크기 | 60·32·1 → 61·32 | 87·1 → 85·1 |
| reason paths_found | 91 → 91 | 86 → 84 |
| reason no_candidate | 2 → 2 | 2 → 2 |
| **근거 강도 trusted** | **20 → 31** | 0 → 0 |
| 근거 강도 weak | 71 → 60 | 86 → 84 |
| 같은 Incident 쌍 유지 / 갈라짐 / 합쳐짐 | 2,266 / 0 / 60 | 3,570 / 171 / 0 |

읽는 법:

- **의도한 효과**: 5시간 랩에서 근거 강도가 weak → trusted로 11건 올라갔다. 뒤집힌 알럿이 든 Ticket이
  22건인 표본에서, flow가 방향을 확정해 주는 만큼 추정이 확정으로 바뀌었다. 묶음은 갈라지지 않았다.
- **회귀**: 주간 랩 Ticket에는 뒤집힌 알럿이 0건이라 강도·묶음이 그대로다. 바뀌지 않아야 할 표본이
  바뀌지 않았다.
- **비교에서 빼고 읽어야 하는 것**: 5시간 랩에서 1건 Incident가 큰 쪽으로 합쳐진 것(쌍 +60)과 주간 랩에서
  Ticket 2건이 빠진 것(쌍 -171)은 flow와 무관하다. 앞은 LLM의 new/existing 판단 차이고, 뒤는 모델이
  형식이 깨진 응답을 돌려줘 `reason=format_error`로 분류에 실패한 것이다. 결정론적인 층(후보 집합·
  reason·강도)만 이 변경의 효과로 읽을 수 있다.
- 한 공격자 IP를 지정해 따로 확인했다: 알럿 34건 가운데 패킷 역할이 `dst`인 것이 21건(응답 쪽)인데
  `flow.src`는 34건 전부 그 IP였다. 묶음은 전·후 모두 Ticket 32건이 한 Incident에 전부 들어가고 그
  Incident의 Ticket 수도 32로 같다(섞인 것이 없다). 달라진 것은 근거뿐이다: trusted 19·weak 12 →
  **trusted 31·weak 0**.

## 다음 사람이 알아야 할 것

- **`flow` 샘플은 이 브랜치가 처음 만들었다.** 작업 전에는 fixture·매핑표 어디에도 `flow` 경로가 없어
  필드 존재 자체를 측정으로만 확인할 수 있었다(그래서 측정이 개발 전 게이트였다). 지금은
  `tests/fixtures/normalize/alert_skeleton.json`의 `suricata_flow_*` 4건과
  `tests/fixtures/l2/direction.json`의 `suricata-flow-*` 9건이 손제작 샘플로 들어 있다.
- **`suricata.eve.direction`은 코드에서 쓰지 않는다**(계획 범위 밖). 측정에서 경로와 값 분포만 본다.
  이슈 본문이 적은 `alert.direction`이 아니라 `eve.direction`일 가능성이 있어 둘 다 센다.
- **ELK는 사설망이다.** `ELK_URL`이 사설망 주소라 랩 네트워크 밖에서는 측정·수집이 모두 막힌다.
  그래서 단계 0 측정의 표본은 **수집된 알럿(`raw_records`)**이고 운영 ELK 전체가 아니다. 아직 수집되지
  않은 알럿의 채움률은 확인하지 못했다.
- `COMPOSE_FILE`이 `compose.yaml;.local/compose-5433.yaml`이라 개발용 PostgreSQL은 5433에 뜬다.
  5432의 PostgreSQL은 이 레포와 무관하다(#453 기록과 같은 상황).
- **효과 크기는 수집 구간마다 전혀 다르다.** 단계 0 측정의 0.041%(29,019건 중 12건)는 개발용 DB 한
  구간의 값이고, 일반화하면 안 된다. 랩 DB 두 개를 같은 방식으로 세 보면 뒤집힌 알럿 비율이
  0.04% ~ 16%로 벌어진다.

  | 표본 | suricata 알럿 | flow가 패킷과 뒤집힘 | 비율 |
  |---|---|---|---|
  | 개발용 DB(수집분) | 29,019 | 12 | 0.041% |
  | 주간 랩 | 30,246 | 936 | 3.09% |
  | 5시간 랩 | 1,572 | 257 | 16.35% |

  `to_client`와 뒤집힘은 세 표본 모두 정확히 1:1이었다(`to_server`는 전부 일치). 즉 응답 쪽 알럿의
  비중이 그 구간에 얼마나 섞였는지가 효과 크기를 정한다. 운영 구간을 하나 재서 "작다"고 결론 내리면
  안 된다는 것이 이 작업에서 배운 것이다.
- **IPv4-mapped IPv6는 IPv4 표기와 조인되지 않는다.** `normalize_entity_value`가 `::ffff:198.51.100.7`을
  IPv6 텍스트로 정규화하므로 같은 주소의 IPv4 표기와 키가 다르다. flow 값과 엔티티 값이 서로 다른
  표기로 들어오면 조인이 안 된다. 기존 엔티티 비교에도 있던 한계이고, 측정 표본에는 없었다.
- **`_read`는 평평한 점 키를 중첩 경로보다 먼저 본다**(`soc/normalize/paths.py`). `suricata.eve.flow.src_ip`가
  평평한 키로 있고 그 값이 IP가 아니면, 같은 경로의 중첩 값이 멀쩡해도 `flow`를 넣지 않는다. 기존
  매핑표와 같은 읽기 규칙이라 그대로 뒀다.
- **자산 값이 정규화되지 않은 채 들어오면 방향 추정이 빗나간다.** `_flow_direction`과 기존 `_guess`가
  모두 자산 값을 그대로 비교한다. `lookup_assets`는 정규화한 키를 돌려주므로 정상 경로에서는 문제가
  없지만, `10.0.0.020`처럼 잘못된 표기나 CIDR로 저장된 자산은 조회에서 맞지 않는다(기존 한계).
- **`tests/test_auth.py::test_default_auth_settings`는 이 컴퓨터에서 실패한다.** 이 변경과 무관하다.
  그 테스트는 `default.toml`의 `allowed_origins` 기본값을 기대하는데 `load_settings()`가 커밋되지 않는
  `config/local.toml`을 덮어쓰기 때문이다. CI에는 그 파일이 없어 통과한다.
- **`db` 마커 테스트는 환경변수 `DATABASE_URL`이 필요하다.** 없으면 setup에서 오류가 난다.
- **`reasoning_effort`가 모델에 따라 거절된다(#473과 무관, 아직 고치지 않음).** `config/default.toml`이
  단계마다 `reasoning_effort`를 두고 `soc/agent/runner.py`가 그 값을 `Reasoning(effort=...)`로 **항상**
  싣는데, 모델이 그 인자나 그 값을 받지 않으면 run이 시작도 못 하고 `provider_error`로 끝난다. Ticket은
  재시도 대기에 쌓인다. 2026-12-11에 실제 연결로 최소 요청을 보내 확인한 결과:

  | 연결 | 인자 없이 | `reasoning_effort` 포함 |
  |---|---|---|
  | 랩: OpenAI `gpt-4o-mini` | 200 | 400 `Unrecognized request argument supplied: reasoning_effort` |
  | `l2_classify`에 붙은 `mistral-large-4-0` | 200 | 200 |
  | `l1_alert_triage`에 붙은 `zai-glm-5-3` | 200 | 400 `'medium' is not supported; supported values: ['low','high','max']` |

  지금 배선은 우연히 안전하다. `[agent.l1]`·`[agent.norm]`은 `low`를 보내고 거기 붙은 모델이 `low`를
  받으며, `medium`을 보내는 `[agent.l2]`·`[agent.l3]`은 `medium`을 받는 모델에 붙어 있다. **슬롯 연결만
  바꾸면 그 단계가 전부 400으로 죽는다.** `config/default.toml` 주석의 허용값(`low | medium | high`)도
  실제와 다르다(`max`가 빠지고 `medium`이 모델에 따라 거절된다). 랩 비교는 그 인자만 빼고 돌렸다.
- **공급자 오류 사유가 로그에 안 남는다.** Agent Log는 `failure: provider_error`만 남기고 공급자 메시지는
  저장하지 않는다(비밀 유출 방지, 설계대로). 위 400을 찾는 데 시간이 걸린 이유다. 오류 코드·사유 한 줄만
  비밀 없이 남겨도 바로 보인다. 별도 안건 후보다.
- **공인 IP 분기는 fixture로 밟지 못한다.** `_is_public`은 `ipaddress.is_global`을 쓰는데 문서용 대역
  (`192.0.2.0/24`·`198.51.100.0/24`·`203.0.113.0/24`)은 전부 `is_global`이 거짓이다. `docs/security.md`가
  fixture에 문서용 대역만 쓰라고 하므로, 자산이 없을 때의 공인 IP 추정 가지는 **샘플로 덮을 수 없다**.
  `_guess`도 같은 한계다(#453부터). 그래서 그 가지는 `tests/test_l2_direction.py`에서 `_is_public`을
  monkeypatch로 흉내 내 고정했다. 실제 공인 IP를 fixture에 넣지 않는다.
- **양 끝이 모두 우리 자산이면 방향을 정하지 않는다.** `_flow_direction`은 그 경우 공인 IP 가지로
  넘어가지 않고 바로 `unknown`을 돌려준다. 넘어가면 공인 IP를 쓰는 우리 DMZ 호스트가 trusted 공격자
  키가 되어 D-103이 막은 합침이 되살아난다. `_guess`는 같은 상황에서 공인 IP로 넘어가는데, 역할별
  엔티티 목록이 연결의 두 끝이라는 보장이 없어 "둘 다 우리 것"을 단정할 수 없기 때문이다. **의도한
  차이다.** `_guess` 쪽도 같은 위험이 있는지는 이 이슈 범위 밖이라 보지 않았다(다른 호출자가 있다).
- **옛 `to_client` 알럿은 재정규화 전까지 틀린 약한 키를 그대로 들고 있다.** `details.flow`가 없으면
  D-103의 추정 경로를 타는데, 응답 쪽 알럿은 거기서 우리 서버가 `src`라 그 값이 weak 키가 된다.
  시나리오 `9c`는 옛 **요청** 알럿이 피어인 경우를 고정하고, 이 경우는 고정하지 않는다. 소급으로
  고치려면 `reprocess --source suricata`를 돌려야 한다(운영 선택으로 남겼다).
- **`db` 마커 테스트를 꼭 함께 돌린다.** `tests/normalize/test_alert_skeleton_db.py`가
  `alert_skeleton.json`의 소스별 건수를 하드코딩해서, fixture를 더하면 기본 `pytest`는 통과하고 `-m db`만
  깨진다. 이번에도 그렇게 한 번 놓쳤다.

### L1·L3 모델 입력 영향 — 사람이 확인할 것

계획 "다른 코드와 맞물리는 곳"이 요구한 항목이다. `alert_model_input()`이 Alert `details`를 모델에
그대로 넘기므로 새 `details.flow`가 **L1 판정과 L3 가설의 모델 입력에도 보인다**. 값은 IP 두 개와
우리가 쓴 원본 필드 이름 두 개뿐이고, 밖에서 온 문자열은 데이터로만 전달된다(`docs/security.md`).
계약(`additionalProperties: true`)은 바뀌지 않아 검사도 걸리지 않는다. 다만 **입력 글자 수가 알럿마다
늘어나므로**(대략 120자) `[agent.l1].max_input_chars`에 여유가 있는지는 L1 담당이 확인해야 한다.
이 브랜치에서는 L1·L3 프롬프트와 예산 설정을 건드리지 않았다.

## 확인 방법

```bash
docker compose up -d                      # 개발용 PostgreSQL(5433)·Qdrant
uv run ruff format --check . && uv run ruff check . && uv run pytest
```

- 단계 0 측정: 위 SQL. 2026-12-11에 `docker exec ... psql`로 돌려 위 표의 수치를 얻었다(전수 29,019건).
- 방향·강도 규칙: `tests/fixtures/l2/direction.json`(21건, 새 9건) + `tests/test_l2_direction.py`.
  `suricata-flow-request-unknown`·`suricata-flow-response-unknown`이 같은 키를 내는 것,
  `suricata-flow-both-ends-are-our-assets`가 애매함을 unknown으로 두는 것,
  `suricata-flow-keeps-an-ip-that-is-not-a-flow-end`가 양 끝이 아닌 IP를 지키는 것을 본다.
- 정규화: `tests/fixtures/normalize/alert_skeleton.json`의 `suricata_flow_to_server`·
  `suricata_flow_to_client_flipped`·`suricata_flow_one_sided`·`suricata_flow_malformed_ip`와
  `tests/normalize/test_when_and_guardduty.py`의 flow 테스트 3건.
- 후보 조회 end-to-end(SQL + 파이썬): `tests/fixtures/l2/scenarios/cases.json`의
  `9a-suricata-response-shares-the-request-key`(요청·응답이 같은 키),
  `9b-different-initiators-do-not-share-the-server`(공용 서버 IP로는 안 묶인다),
  `9c-legacy-alert-without-flow-still-matches`(flow 없는 옛 Alert와 혼재),
  `9d-multi-alert-ticket-keys-every-alert`(알럿마다 자기 키). `uv run pytest -m db` 41건 통과.

```bash
export DATABASE_URL=...                   # db 마커에 필요
uv run pytest tests/test_l2_direction.py tests/normalize tests/test_l2_scenarios.py -q
uv run pytest -m "db and not qdrant" tests/test_l2_scenarios_db.py -q
```
