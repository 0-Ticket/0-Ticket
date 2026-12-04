# OCSF 1.9.0 클래스·객체 정의

정의의 원본은 OCSF 스키마(github.com/ocsf/ocsf-schema, Apache License 2.0)다.
OCSF가 클래스별 JSON Schema 파일을 따로 배포하지 않아, OCSF 서버(schema.ocsf.io)가 주는 1.9.0 정의로
`ocsf_schema.validate_ocsf`가 검사한다(D-007, D-095).

## 고정한 정의(#422, 2026-12-04)

- 클래스 87개 전부(`classes/<번호>.json`. 기본 80개와 Windows 확장 7개 `201001`~`201004`, `205004`,
  `205005`, `205019`)와 객체 194개 전부(`objects.json`, 객체 이름을 키로 한 파일 하나. Windows 확장 4개는
  `win/reg_key`, `win/reg_value`, `win/win_resource`, `win/win_service`)를 프로필 속성까지 공식 정의
  그대로 둔다. 직접 고치지 않는다.
- 속성마다 `type`, `requirement`, `is_array`, `object_type`, `enum`(값과 설명), 설명 문장이 있고,
  프로필에서 온 속성에는 `profiles`(프로필 이름 목록)가 있다. 클래스·객체의 `constraints`도 있다.
- 프로필 15개: `ai_operation`, `cloud`, `container`, `data_classification`, `datetime`, `host`,
  `incident`, `linux/linux_users`, `load_balancer`, `macos/macos_users`, `network_proxy`, `osint`,
  `record_integrity`, `security_control`, `trace`. 목록은 `ocsf_schema.PROFILES`다.

## 받는 방법

```
uv run python scripts/fetch_ocsf_schema.py
uv run python scripts/derive_ocsf_schema.py
```

- `https://schema.ocsf.io/api/1.9.0/profiles`의 이름이 위 15개와 같은지 먼저 본다. 서버는 모르는 프로필
  이름을 오류 없이 무시한다(2026-12-04 확인).
- `.../api/1.9.0/classes`와 `.../objects`의 목록 전체를 받고, 정의마다
  `.../classes|objects/<이름>?profiles=<15개 이름을 쉼표로>`를 받는다. 서버가 상속을 풀어 준 정의다.
- Windows 확장은 목록이 이름을 `win/` 없이 주지만 상세 요청은 `win/<이름>`이어야 한다(없으면 404).
  Linux·macOS 확장은 클래스 없이 프로필만 더한다.
- 객체는 목록 전체를 받는다. 클래스에서 `object_type`을 따라가면 `cis_benchmark`, `endpoint`가 빠진다.
- 전부 받아 검사한 뒤에만 쓴다. 프로필 이름, 클래스 87개·객체 194개, 응답의 이름·확장, 클래스 번호,
  객체 참조, `constraints` 종류(처리하는 것: `at_least_one`, `just_one`) 중 하나라도 어긋나거나 요청 하나가
  실패하면 아무것도 쓰지 않는다. 요청은 순서대로 보내고 연결 실패만 2번 다시 시도한다.
- 1칸 들여쓰기, 키 정렬, UTF-8, LF로 쓰므로 같은 정의면 같은 파일이 나온다. `.gitattributes`가 이 폴더의
  JSON을 LF로 체크아웃한다.
- 단일 "컴파일본" 파일은 쓰지 않는다. `https://schema.ocsf.io/export/schema`는 1.9.0에서 400이다.

## 검증 규칙

- 프로필 속성과 그 필수 조건은 문서 최상위 `metadata.profiles`에 선언한 프로필에만 적용한다. 속성의
  프로필이 둘 이상이면 하나만 선언해도 되고, 중첩 객체의 프로필 속성도 최상위 선언을 따른다. 15개 밖의
  이름은 검사에서 떨어진다. 프로필 정의에 없던 원래 속성의 요구 수준은 프로필을 받아도 바뀌지 않는다.
- `constraints` 항목의 점 경로(`patch_state`의 `device.os.version` 등)는 안쪽 값을 따라가 본다.
  `event_log_actvity`의 항목 `log_file`은 클래스에 없는 속성이지만 다른 항목이 있어 영향이 없다.
- 공식 객체는 모두 통과하고, 정의에 없는 속성·잘못된 타입·enum·필수 누락·제약 위반만 실패한다. 우리
  코드가 내보내는 값은 알럿 회귀 테스트(`tests/normalize/`)가 지킨다.
- 매핑표(`../mapping_tables/*.yaml`)의 target은 원래 속성으로만 검사한다(`table_check.py`, D-061).

## 파생 정의(`derived/`)

고정한 원본에서 `scripts/derive_ocsf_schema.py`가 만든다. 직접 고치지 않는다. 원본과 다르면
`--check`(기본 `uv run pytest`에 포함)가 실패한다.

- `classes.json`: 클래스 목록. `uid`, `name`(확장은 `win/` 포함), `caption`, `category_uid`,
  `description`(원문), `deprecated`(해당할 때만).
- `classes/<번호>.json`, `objects.json`(객체 키별): `attributes`와 `constraints`. 속성은 `type` 또는
  `obj`(객체 타입), `array`(참일 때만), `req`(`optional`이면 생략), `enum`(값 → 캡션), `profiles`(프로필
  속성만). 설명은 넣지 않으므로 원본에서 읽는다.

## 이전에 확인한 것(그대로 유효)

- 목적지 IP 증거 객체: `https://schema.ocsf.io/api/1.9.0/objects/evidences?profiles=`
  (2026-11-12 확인). Detection Finding의 `evidences[].dst_endpoint`에 사용한다.
- Base Event는 `dst_endpoint`·`evidences`를 허용하지 않아 목적지 IP만
  `unmapped.destination.ip`에 보존한다. `unmapped`의 `object_type: object`는
  `https://schema.ocsf.io/api/1.9.0/objects/object?profiles=`의 generic object 정의
  (2026-11-12 확인)를 따른다. 이 객체에만 문자열 키와 JSON 값(유한 실수 포함)을
  재귀로 허용하고, 이름 있는 객체와 클래스 최상위 속성은 기존 정의로 엄격히 검사한다.
- 이전 고정 범위: #328은 클래스 0·2004와 참조 객체 127개를, #340은 클래스 8개와 객체 138개를 프로필 없이
  고정했다.
