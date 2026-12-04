# 생성 코드. 직접 고치지 않는다.
# contracts/의 JSON Schema를 고치고 scripts/generate_contracts.py를 실행한다.

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .common import asset_schema, entity_schema


class Details(BaseModel):
    model_config = ConfigDict(
        extra="allow",
    )
    id: Annotated[
        str,
        Field(pattern="^evt_[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"),
    ]
    raw_id: Annotated[
        str,
        Field(pattern="^raw_[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"),
    ]
    entities: list[entity_schema.Entity]
    assets: list[asset_schema.Asset]


class Event(BaseModel):
    model_config = ConfigDict(
        extra="allow",
    )
    class_uid: Annotated[
        Literal[
            0,
            1001,
            1002,
            1003,
            1004,
            1005,
            1006,
            1007,
            1008,
            1009,
            1010,
            1011,
            1012,
            2001,
            2002,
            2003,
            2005,
            2006,
            2007,
            2008,
            3001,
            3002,
            3003,
            3004,
            3005,
            3006,
            3007,
            3008,
            4001,
            4002,
            4003,
            4004,
            4005,
            4006,
            4007,
            4008,
            4009,
            4010,
            4011,
            4012,
            4013,
            4014,
            5001,
            5002,
            5003,
            5004,
            5006,
            5007,
            5008,
            5009,
            5010,
            5011,
            5012,
            5013,
            5014,
            5015,
            5016,
            5017,
            5018,
            5019,
            5020,
            5021,
            5022,
            5023,
            5040,
            6001,
            6002,
            6003,
            6004,
            6005,
            6006,
            6007,
            6008,
            7001,
            7002,
            7003,
            7004,
            8001,
            8002,
            201001,
            201002,
            201003,
            201004,
            205004,
            205005,
            205019,
        ],
        Field(
            description="OCSF 클래스 번호. 고정한 1.9.0 클래스(Windows 확장 포함) 중 알럿 전용 2004를 뺀 86개다. 0은 Base Event이고 번호별 이름은 src/soc/normalize/ocsf/derived/classes.json에 있다"
        ),
    ]
    time: Annotated[
        int, Field(description="활동 발생 시각(epoch 밀리초)", ge=0, le=253402214399999)
    ]
    severity_id: Annotated[
        Literal[0, 1, 2, 3, 4, 5, 6, 99],
        Field(
            description="OCSF 심각도. 0 Unknown, 1 Informational, 2 Low, 3 Medium, 4 High, 5 Critical, 6 Fatal, 99 Other"
        ),
    ]
    message: Annotated[
        str,
        Field(
            description="한 줄 요약. 공백이 아닌 글자가 하나 이상 있어야 한다. DB 컬럼 summary가 여기서 파생된다",
            pattern="^[\\s\\S]*\\S[\\s\\S]*$",
        ),
    ]
    details: Annotated[
        Details,
        Field(
            description="우리 쪽 값. OCSF 속성 이름과 같은 키를 두지 않는다. 아래 4개는 필수이고 그 밖의 값은 더 올 수 있다"
        ),
    ]
