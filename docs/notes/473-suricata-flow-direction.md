---
issue: 473
date: 2026-12-11
owner: Juhyeok0603
plan: 473-suricata-flow-direction.md
supersedes: []
---

# Suricata flow 양 끝으로 L2 방향 판정을 보정한다 (개발 중)

## 한 일

(개발 중. 계획 `docs/plans/473-suricata-flow-direction.md`의 단계 0 측정부터 한다.)

### 단계 0 측정 — 통과 (2026-12-11)

`docker compose up -d`로 개발용 PostgreSQL(5433)을 띄우고 `raw_records`의 수집분 전수를 셌다.
운영 ELK(`ELK_URL` = 사설망 `10.50.0.4:9443`)는 이 컴퓨터에서 TCP 연결이 시간 초과돼 쓰지 못했다.
그래서 **표본은 "수집된 알럿"이고 운영 ELK 전체가 아니다**(suricata.yaml 주석의 29,019건과 같은 표본).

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

**효과 크기는 작다(정직한 기록).** 보정이 판정을 바꾸는 후보는 뒤집힌 12건뿐이고, 그중 8건은
flow 출발지가 공인 IP라 오늘의 추정(`_guess`의 공인 IP 가지)도 이미 OUTBOUND로 읽어 공격자 쪽
(`dst`)을 맞게 고른다. 자산이 등록되지 않은 상태에서 **실제로 틀린 키가 나오는 것은 양쪽이 모두
사설인 4건**이다(오늘은 role `src` = 우리 서버로 weak 연결된다). 29,019건 중 4건이다. 자산을 등록하면
오늘 코드도 이 4건을 맞게 읽는다. 즉 이 작업은 **자산 등록에 의존하지 않고 맞게 읽도록 만드는
정확도 보정**이고, 알럿 수로 본 영향 범위는 0.04% 미만이다.

```sql
-- 1번. raw_records(JSON 글자)에서 재는 질의. 읽기만 한다.
WITH hit AS (
    SELECT (original_text::jsonb) -> '_source' AS src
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
WITH hit AS (SELECT (original_text::jsonb) -> '_source' AS src FROM raw_records WHERE kind = 'alert')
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

- (아직 없음)

## 다음 사람이 알아야 할 것

- **이 레포에 `suricata.eve.flow.*` 샘플이 하나도 없다.** fixture·매핑표 어디에도 `flow` 경로가 없어,
  필드 존재 자체가 측정으로만 확인된다. 그래서 측정이 개발 전 게이트다.
- **`suricata.eve.direction`은 코드에서 쓰지 않는다**(계획 범위 밖). 측정에서 경로와 값 분포만 본다.
  이슈 본문이 적은 `alert.direction`이 아니라 `eve.direction`일 가능성이 있어 둘 다 센다.
- **ELK는 사설망이다.** `ELK_URL`이 `10.50.0.4:9443`이라 랩 네트워크 밖에서는 측정·수집이 모두 막힌다.
  그래서 단계 0 측정의 표본은 **수집된 알럿(`raw_records`)**이고 운영 ELK 전체가 아니다. 아직 수집되지
  않은 알럿의 채움률은 확인하지 못했다.
- `COMPOSE_FILE`이 `compose.yaml;.local/compose-5433.yaml`이라 개발용 PostgreSQL은 5433에 뜬다.
  5432의 PostgreSQL은 이 레포와 무관하다(#453 기록과 같은 상황).

## 확인 방법

```bash
docker compose up -d                      # 개발용 PostgreSQL(5433)·Qdrant
uv run ruff format --check . && uv run ruff check . && uv run pytest
```

- 단계 0 측정: 위 SQL. 2026-12-11에 `docker exec ... psql`로 돌려 위 표의 수치를 얻었다(전수 29,019건).
