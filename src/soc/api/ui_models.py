"""UI 조회 전용 모델. 도메인 계약 자체에는 계산 필드를 추가하지 않는다."""

import unicodedata
from typing import Literal

from pydantic import Field, field_validator

from soc.api.models import _Model
from soc.contracts.generated.alert_schema import Alert
from soc.contracts.generated.case_schema import Case
from soc.contracts.generated.common.entity_schema import Entity
from soc.contracts.generated.event_schema import Event
from soc.contracts.generated.incident_artifact_schema import IncidentArtifact
from soc.contracts.generated.incident_proposal_schema import IncidentProposal
from soc.contracts.generated.incident_schema import Incident
from soc.contracts.generated.raw_record_schema import RawRecord
from soc.contracts.generated.ticket_schema import Ticket

NormalizeStatus = Literal["pending", "succeeded", "failed"]
TicketStatus = Literal["new", "closed", "held", "escalated", "linked"]
TicketOrigin = Literal["auto", "scenario", "l1", "l3"]
IncidentStatus = Literal[
    "analyzing", "awaiting_review", "confirmed", "human_handling", "dismissed", "held"
]
CaseStatus = Literal["open", "in_progress", "resolved"]


class RawItem(_Model):
    raw_id: str
    record_id: str | None
    normalize_status: NormalizeStatus
    error_code: str | None
    fetched_at: int
    title: str | None
    severity: int | None
    seed_source: str | None


class RawPage(_Model):
    items: list[RawItem]
    next_cursor: str | None


class RawDetail(_Model):
    raw_record: RawRecord
    record: Alert | Event | None
    normalize_status: NormalizeStatus
    error_code: str | None
    seed_source: str | None


class TicketIncident(_Model):
    """Ticket이 붙은 Incident 요약. 필드 이름과 계산은 IncidentItem과 같다(#345)."""

    id: str
    title: str
    status: IncidentStatus
    severity: int
    assessed_severity: int | None
    display_severity: int


class TicketItem(_Model):
    id: str
    title: str
    origin: TicketOrigin
    status: TicketStatus
    severity: int = Field(ge=0, le=6)
    created_at: int
    updated_at: int
    seed_source: str | None
    incident: TicketIncident | None


class TicketPage(_Model):
    items: list[TicketItem]
    next_cursor: str | None


class AlertSummary(_Model):
    """Ticket 상세의 원본 Alert 요약. Alert를 하나씩 조회하지 않게 한 번에 준다(#365)."""

    id: str
    title: str
    time: int
    severity: int = Field(ge=0, le=6)


class TicketDetail(_Model):
    ticket: Ticket
    alerts: list[AlertSummary]
    severity: int
    seed_source: str | None
    incident: TicketIncident | None


class IncidentItem(_Model):
    id: str
    title: str
    status: IncidentStatus
    severity: int
    assessed_severity: int | None
    display_severity: int
    analysis_round: int
    updated_at: int
    seed_source: str | None


class IncidentPage(_Model):
    items: list[IncidentItem]
    next_cursor: str | None


class GraphNode(_Model):
    id: str
    kind: Literal["ticket", "alert", "hunt", "entity", "incident"]
    type: str | None = None
    value: str | None = None


class GraphEdge(_Model):
    from_: str = Field(alias="from")
    to: str
    kind: str


class GraphPath(_Model):
    incident_id: str
    ticket_id: str
    # 공격자 측 근거의 강도. 벡터 분류 시절 경로에는 없다(#453, D-103)
    strength: Literal["trusted", "weak"] | None = None
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class IncidentTicketGraph(_Model):
    ticket_id: str
    coverage: Literal["complete", "incomplete", "legacy", "unknown"]
    reason: str | None
    paths: list[GraphPath]
    # 옛 벡터 분류 기록에만 값이 있다(#453, D-103)
    vector_only: bool = False
    candidate_count: int = 0
    vector_score: float | None = None
    representative_ticket_id: str | None = None


class IncidentTicket(_Model):
    """Incident 상세의 소속 Ticket. 제목은 Ticket이 만들어질 때의 값이다(D-070)."""

    id: str
    title: str
    decision: Literal["benign", "malicious", "undetermined"] | None
    severity: int = Field(ge=0, le=6)
    created_at: int
    evidence_count: int = Field(ge=0)
    alert_ids: list[str]
    entities: list[Entity]


class AlertFlow(_Model):
    """연결을 시작한 쪽과 받은 쪽(정규화한 IP). 시작한 쪽이 곧 공격자는 아니다(#478, D-108)."""

    started: str
    received: str


class IncidentAlert(_Model):
    """Incident의 Alert 요약. 엔티티 표의 연결 수·최초 관측 계산에 쓴다(#379, D-080).

    `flow`·`direction`·`direction_confirmed`는 L2 분류와 같은 규칙으로 서버가 계산한다(#478, D-110).
    """

    id: str
    time: int
    entities: list[Entity]
    flow: AlertFlow | None
    direction: Literal["inbound", "outbound", "unknown"]
    direction_confirmed: bool


class AttackerEntity(_Model):
    """Incident의 공격자 측 엔티티(#478, D-110). `value`는 정규화한 값이다."""

    type: str
    value: str
    strength: Literal["trusted", "weak"]


class EntityCriticality(_Model):
    """Incident의 Alert가 가진 자산 중요도를 엔티티 키별 최댓값으로 모은 것(#376, D-078)."""

    type: str
    value: str
    criticality: int = Field(ge=1, le=5)


class IncidentReview(_Model):
    """승인·반려 한 건(#375, D-082). 사유는 사람이 쓴 문장이라 텍스트로만 보인다. id는 없다."""

    decision: Literal["approve", "reject"]
    reason: str | None
    decided_by: str
    review_round: int
    analysis_round: int
    created_at: int


class IncidentDetail(_Model):
    incident: Incident
    tickets: list[IncidentTicket]
    alerts: list[IncidentAlert]
    attacker_entities: list[AttackerEntity]
    artifacts: list[IncidentArtifact]
    proposals: list[IncidentProposal]
    ticket_graphs: list[IncidentTicketGraph] = Field(default_factory=list)
    entity_criticality: list[EntityCriticality]
    reviews: list[IncidentReview] = Field(default_factory=list)
    seed_source: str | None


REASON_MAX = 500


class RejectBody(_Model):
    """반려 요청 본문. 사유는 선택이다. 공백을 자르고 빈 값은 None이다(D-082)."""

    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # 탭·줄바꿈을 뺀 제어문자는 거절한다. 공백만 있는 값은 사유가 없는 것이다
        if any(unicodedata.category(c) == "Cc" and c not in "\t\n\r" for c in value):
            raise ValueError("control character")
        value = value.strip()
        if len(value) > REASON_MAX:
            raise ValueError("too long")
        return value or None


class ReviewResult(_Model):
    """승인·반려 결과. 승인이면 만든 Case의 id, 반려이면 null(#365, D-076)."""

    incident: IncidentItem
    case_id: str | None


class CaseItem(_Model):
    id: str
    incident_id: str
    title: str
    severity: int
    status: CaseStatus
    confirmed_at: int
    seed_source: str | None


class CasePage(_Model):
    items: list[CaseItem]
    next_cursor: str | None


class CaseDetail(_Model):
    case: Case
    seed_source: str | None


class NormalizeCounts(_Model):
    succeeded: int
    failed: int
    pending: int
    success_ratio: float | None


class HuntingCounts(_Model):
    statuses: dict[str, int]
    total: int
    promoted: int
    promotion_ratio: float | None


class Dashboard(_Model):
    flow: dict[str, int]
    ticket_status: dict[str, int]
    incident_status: dict[str, int]
    case_status: dict[str, int]
    ticket_severity: dict[str, int]
    normalization: dict[str, NormalizeCounts]
    hunting: HuntingCounts
    analyzed_incidents: list[IncidentItem]
    top_incidents: list[IncidentItem]
