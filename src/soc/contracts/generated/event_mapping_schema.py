# 생성 코드. 직접 고치지 않는다.
# contracts/의 JSON Schema를 고치고 scripts/generate_contracts.py를 실행한다.

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

type FromItem = Annotated[str, Field(pattern="^\\S{1,160}$")]


class EventMappingValueMap(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    map: Annotated[dict[str, int], Field(max_length=60)]
    otherwise: int


class EventMappingEntry(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    target: Annotated[
        str,
        Field(
            description="OCSF 경로. 점으로 잇는다(예: src_endpoint.ip). 배열 속성은 쓰지 않는다",
            max_length=120,
            pattern="^[a-z][a-z0-9_]*(\\.[a-z][a-z0-9_]*)*$",
        ),
    ]
    from_: Annotated[
        list[FromItem] | None,
        Field(
            alias="from",
            description="원문 경로 목록(앞에서부터 처음 있는 값). 점 표기이고 원문 바깥은 $.로 시작한다. from과 const 중 하나만 쓴다",
            max_length=8,
            min_length=1,
        ),
    ] = None
    const: Annotated[
        str | int | bool | None,
        Field(
            description="상수. enum 속성에만 쓰고 enum 안의 값이어야 한다. from과 const 중 하나만 쓴다"
        ),
    ] = None
    transform: Annotated[
        str | None,
        Field(
            description="등록된 변환 이름. 없으면 원문 값을 그대로 옮긴다",
            max_length=40,
            pattern="^[a-z][a-z0-9_]*$",
        ),
    ] = None
    value_map: Annotated[
        EventMappingValueMap | None,
        Field(
            description="원문 값 → enum 값 대응표(activity_id·severity_id·status_id 등). 대소문자를 구분하지 않고 맞춘다. 표에 없는 값은 otherwise다",
            title="EventMappingValueMap",
        ),
    ] = None


class EventMapping(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
    )
    class_uid: Annotated[int, Field(description="OCSF 클래스 번호", ge=0)]
    entries: Annotated[
        list[EventMappingEntry],
        Field(
            description="매핑 항목. 값을 만들지 않는다. from의 원문 값을 옮기거나 const를 쓴다",
            max_length=120,
        ),
    ]
