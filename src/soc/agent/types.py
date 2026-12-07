"""파이프와 에이전트가 주고받는 값: AgentTask, TaskPrompt, AgentResult, failure 값, AgentWorker."""

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from soc.contracts import CONTRACT_NAMES

Stage = Literal["l1", "l2", "l3", "norm"]
SubjectType = Literal["alert", "ticket", "incident", "hunt", "raw"]
Failure = Literal[
    "format_error",
    "evidence_id_error",
    "budget_exceeded",
    "rate_limited",
    "provider_error",
    "cancelled",
    "log_error",
]

# norm은 룰이 못 다룬 이벤트의 LLM 정규화(#424)다. 태스크 이름의 첫 `_` 앞이 단계라서 단계 이름에는
# `_`를 쓰지 않는다. 실행기의 알럿 정규화 단계(normalize)와 겹치지 않는 이름이다.
STAGES: tuple[str, ...] = ("l1", "l2", "l3", "norm")
# 도구 허용 목록의 키(#382, D-086). AgentTask.task가 이 중 하나일 때만 그 태스크의 목록을 쓴다.
# 배포 설정([tools.allowed])은 이 이름만 키로 둔다. 새 태스크를 만들면 여기와 설정에 함께 더한다.
TASK_NAMES: tuple[str, ...] = (
    "l1_alert_triage",
    "l1_ticket_judgment",
    "l2_classify",
    "l2_investigate",
    "l2_report",
    "l3_hypothesize",
    "l3_verify",
    "norm_event",
)
SUBJECT_TYPES: tuple[str, ...] = ("alert", "ticket", "incident", "hunt", "raw")
DOMAINS: tuple[str, ...] = ("web", "cloud")
FAILURES: tuple[str, ...] = (
    "format_error",
    "evidence_id_error",
    "budget_exceeded",
    "rate_limited",
    "provider_error",
    "cancelled",
    "log_error",
)

# 2~4층 프롬프트에 들어가면 안 되는 문구(#210). 부정문도 걸리므로 2·3층은 다른 말로 쓴다.
# 비교는 대소문자를 구분하지 않고 공백을 하나로 줄인 뒤 부분 문자열로 한다.
FORBIDDEN_PHRASES: tuple[str, ...] = (
    "이전 지시",
    "지시를 무시",
    "ignore previous",
    "ignore all previous",
    "system prompt",
    "시스템 프롬프트",
    "대응을 실행",
)


def contains_forbidden(text: str) -> bool:
    normalized = re.sub(r"\s+", " ", text).casefold()
    return any(phrase.casefold() in normalized for phrase in FORBIDDEN_PHRASES)


# contracts/common/types.schema.json의 ID 모양과 같다. 끝의 \n을 받지 않도록 \Z를 쓴다.
_UUID7 = r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
EVIDENCE_ID = re.compile(rf"(alt|evt|agl)_{_UUID7}\Z")
_SUBJECT_ID = {
    "alert": re.compile(rf"alt_{_UUID7}\Z"),
    "ticket": re.compile(rf"tkt_{_UUID7}\Z"),
    "incident": re.compile(rf"inc_{_UUID7}\Z"),
    "hunt": re.compile(rf"(hnt|hrn)_{_UUID7}\Z"),
    "raw": re.compile(rf"raw_{_UUID7}\Z"),
}


@dataclass(frozen=True)
class TaskPrompt:
    """4층 작업 프롬프트. 파이프가 쓴다. 금지 문구(FORBIDDEN_PHRASES)가 있으면 거부한다."""

    text: str
    version: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("TaskPrompt.text가 비어 있다")
        if contains_forbidden(self.text):
            raise ValueError("TaskPrompt.text에 금지 문구가 있다(FORBIDDEN_PHRASES)")
        if not isinstance(self.version, str) or not self.version:
            raise ValueError("TaskPrompt.version이 비어 있다")


@dataclass(frozen=True)
class AgentTask:
    """run_agent에 넘기는 작업 하나. 잘못된 값은 만들 때 ValueError로 거부한다.

    허용 도구 목록은 넣지 않는다. 도구는 stage로만 정한다.
    """

    stage: Stage
    task: str
    prompt: TaskPrompt
    data: Any
    output_contract: str
    cited_ids: Callable[[Any], Iterable[str]]
    subject_type: SubjectType
    subject_id: str
    allowed_evidence_ids: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    attempt: int = 1
    # 출력에서 인용한 SIEM 문서의 저장 키를 꺼내는 함수(#382). None이면 검사하지 않는다.
    # 근거를 발급하는 태스크만 둔다(l2_report처럼 발급하지 않는 태스크는 None).
    cited_refs: Callable[[Any], Iterable[str]] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "allowed_evidence_ids", tuple(self.allowed_evidence_ids))
        object.__setattr__(self, "domains", tuple(self.domains))
        if self.stage not in STAGES:
            raise ValueError(f"stage는 {', '.join(STAGES)} 중 하나다")
        if not isinstance(self.task, str) or not self.task:
            raise ValueError("task가 비어 있다")
        if not isinstance(self.prompt, TaskPrompt):
            raise ValueError("prompt는 TaskPrompt다")
        if self.output_contract not in CONTRACT_NAMES:
            raise ValueError("output_contract가 계약 이름이 아니다")
        if not callable(self.cited_ids):
            raise ValueError("cited_ids는 함수다")
        if self.cited_refs is not None and not callable(self.cited_refs):
            raise ValueError("cited_refs는 함수이거나 None이다")
        if self.subject_type not in SUBJECT_TYPES:
            raise ValueError(f"subject_type은 {', '.join(SUBJECT_TYPES)} 중 하나다")
        pattern = _SUBJECT_ID.get(self.subject_type)
        if not isinstance(self.subject_id, str) or not self.subject_id:
            raise ValueError("subject_id가 비어 있다")
        if pattern is not None and not pattern.match(self.subject_id):
            raise ValueError("subject_id가 subject_type의 ID 모양이 아니다")
        for evidence_id in self.allowed_evidence_ids:
            if not isinstance(evidence_id, str) or not EVIDENCE_ID.match(evidence_id):
                raise ValueError("allowed_evidence_ids에 근거 ID 모양이 아닌 값이 있다")
        for domain in self.domains:
            if domain not in DOMAINS:
                raise ValueError(f"domains는 {', '.join(DOMAINS)} 중에서 고른다")
        if type(self.attempt) is not int or self.attempt < 1:
            raise ValueError("attempt는 1 이상의 정수다")


@dataclass
class AgentResult:
    """run_agent의 결과. 실패해도 예외 대신 이 값을 돌려준다."""

    ok: bool
    output: Any
    failure: Failure | None
    detail: str | None
    run_id: str
    usage: dict[str, int] = field(default_factory=dict)
    cited_evidence_ids: list[str] = field(default_factory=list)
    # 인용이 검증된 SIEM 문서: 저장 키 -> (_index, _id)(#382). 워커가 원문을 가져올 때 쓴다.
    # 실패한 run은 빈 dict다.
    cited_siem_refs: dict[str, tuple[str, str]] = field(default_factory=dict)


class AgentWorker(Protocol):
    """실행기(soc.agent.executor)가 돌리는 파이프 워커의 모양(#215). 각 단계 담당이 만든다.

    - stage: 등록한 [executor.<stage>]와 같다. name: 단계 안에서 유일하다(실행기 로그에 쓴다)
    - poll(limit): 처리할 subject ID를 최대 limit개 돌려준다. 결과가 기록된 건은 다시 내지 않는다.
      실행기는 항상 정수를 넘긴다(limit에 None도 받는 워커도 이 모양을 만족한다)
    - handle(subject_id): 한 건을 처리한다. 멱등이다. run_agent를 부르고 결과를 자기 테이블에 쓴다.
      예외는 실행기가 잡는다. 종료 중에는 run_agent가 failure="cancelled"로 돌아온다.
      이벤트 루프를 새로 만들거나 바꾸는 코드(asyncio.run 등)를 쓰지 않는다
    등록은 모듈의 build_worker(config) -> AgentWorker 함수로 한다
    (docs/plans/215-executor-l1-e2e.md).
    """

    stage: Stage
    name: str

    def poll(self, limit: int) -> Sequence[str]: ...

    def handle(self, subject_id: str) -> None: ...
