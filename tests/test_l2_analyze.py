"""L2 Incident 분석의 근거 평탄화와 조회 구간을 확인한다."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from soc.agent import first_call_size
from soc.contracts import ContractError, validate_contract
from soc.contracts.alert import alert_model_input
from soc.contracts.event import event_model_input
from soc.l2.analyze import worker as analyze_worker
from soc.l2.analyze.context import (
    AnalyzeContext,
    calculate_window,
    investigate_alert,
    investigate_event,
)
from soc.l2.analyze.store import build_records
from soc.l2.analyze.tasks import (
    analysis_citations,
    findings_citations,
    make_investigate_task,
    make_report_task,
)
from soc.l2.analyze.worker import should_retry_report, summarize_lookup

FIXTURE = Path(__file__).parent / "fixtures" / "l2" / "analyze.json"
INVESTIGATE_FIXTURE = FIXTURE.with_name("investigate_input.json")
RECOVERY_FIXTURE = FIXTURE.with_name("analysis_recovery.json")
LOOKUP_FIXTURE = Path(__file__).parent / "fixtures" / "l2" / "lookup.json"
INCIDENT_ID = "inc_01a19f93-1150-7000-8000-000000000003"
WINDOW = {"from": 1793750000000, "to": 1793765000000}


def sample() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def lookup_sample() -> dict:
    return json.loads(LOOKUP_FIXTURE.read_text(encoding="utf-8"))


def recovery_sample() -> dict:
    return json.loads(RECOVERY_FIXTURE.read_text(encoding="utf-8"))


def test_lookup_accepts_zero_hits_and_distinguishes_hidden_hits() -> None:
    rows = lookup_sample()
    limited_hit = {
        **rows["hit"],
        "input": {**rows["hit"]["input"], "limit": 1},
    }
    lookup, errors = summarize_lookup([rows["zero"], limited_hit, rows["hidden"]], window=WINDOW)

    assert errors == 0
    assert [
        (item["total"], item["total_relation"], item["shown"], item["omitted"]) for item in lookup
    ] == [
        (0, "eq", 0, 0),
        (1, "eq", 1, 0),
        (2, "gte", 0, 2),
    ]
    assert lookup[0]["call_id"] == rows["zero"]["id"]
    assert lookup[0]["query"]["event_module"] == "suricata"


def test_lookup_rejects_error_wrong_target_and_malformed_output() -> None:
    rows = lookup_sample()
    invalid = [
        rows["error"],
        {**rows["error"], "input": "{"},
        {**rows["error"], "input": {"target": "alerts"}},
        {**rows["hit"], "input": {**rows["hit"]["input"], "target": "alerts"}},
        {**rows["hit"], "output": "TOOL_ERROR"},
        {**rows["hit"], "output": {**rows["hit"]["output"], "target": "alerts"}},
        {**rows["hit"], "output": {**rows["hit"]["output"], "total": "1"}},
        {**rows["hit"], "output": {**rows["hit"]["output"], "hits": {}}},
        {**rows["hit"], "output": {**rows["hit"]["output"], "hits": [], "omitted": 0}},
        {**rows["hit"], "id": "not-an-agent-log"},
    ]
    assert summarize_lookup(invalid, window=WINDOW) == ([], 3)


def test_lookup_drops_null_arguments_from_query() -> None:
    rows = lookup_sample()
    lookup, errors = summarize_lookup([rows["nulls"]], window=WINDOW)

    assert errors == 0
    assert [item["call_id"] for item in lookup] == [rows["nulls"]["id"]]
    assert lookup[0]["query"] == {
        "target": "evidence",
        "start_ms": 1793750400000,
        "end_ms": 1793764800000,
        "source_ip": "198.51.100.7",
    }


def test_lookup_rejects_unknown_key_even_when_null() -> None:
    rows = lookup_sample()
    assert summarize_lookup([rows["unknown_null"]], window=WINDOW) == ([], 0)


def test_lookup_validates_only_non_null_arguments() -> None:
    rows = lookup_sample()
    bad_limit = {**rows["nulls"], "input": {**rows["nulls"]["input"], "limit": 0}}
    bad_target_filter = {
        **rows["nulls"],
        "input": {**rows["nulls"]["input"], "alert_severity": "high"},
    }
    assert summarize_lookup([bad_limit, bad_target_filter], window=WINDOW) == ([], 0)


def test_lookup_requires_overlap_with_incident_window() -> None:
    rows = lookup_sample()
    lookup, errors = summarize_lookup(
        [rows["outside"], rows["straddle"], rows["zero"], rows["error"]], window=WINDOW
    )

    # 겹치지 않는 조회는 lookup에서 빠지고 오류로 세지도 않는다
    assert errors == 1
    assert [item["call_id"] for item in lookup] == [rows["straddle"]["id"], rows["zero"]["id"]]
    assert summarize_lookup([rows["outside"]], window=WINDOW) == ([], 0)
    # 경계: end_ms == from, start_ms == to는 겹치지 않는다
    touching_start = {
        **rows["zero"],
        "input": {**rows["zero"]["input"], "start_ms": 1, "end_ms": WINDOW["from"]},
    }
    touching_end = {
        **rows["zero"],
        "input": {**rows["zero"]["input"], "start_ms": WINDOW["to"], "end_ms": WINDOW["to"] + 1},
    }
    assert summarize_lookup([touching_start, touching_end], window=WINDOW) == ([], 0)


def test_report_task_receives_lookup_and_allows_its_agent_log_id() -> None:
    lookup, errors = summarize_lookup(
        [lookup_sample()["zero"], lookup_sample()["error"]], window=WINDOW
    )
    task = make_report_task(
        INCIDENT_ID,
        attempt=1,
        findings=sample()["findings"],
        incident={"id": INCIDENT_ID, "summary": None},
        assets=[],
        previous_artifact=None,
        asset_lookup_failed=False,
        context_evidence=(),
        lookup=lookup,
        lookup_errors=errors,
    )

    assert task.data["lookup"] == lookup
    assert task.data["lookup_errors"] == 1
    assert lookup[0]["call_id"] in task.allowed_evidence_ids


def test_nested_evidence_is_flattened_in_first_seen_order() -> None:
    data = sample()

    assert findings_citations(data["findings"]) == [
        "agl_01a19f93-1150-7000-8000-000000000009",
        "evt_01a19f93-1150-7000-8000-000000000005",
        "alt_01a19f93-1150-7000-8000-000000000004",
    ]
    assert analysis_citations(data["analysis"]) == [
        "agl_01a19f93-1150-7000-8000-000000000010",
        "evt_01a19f93-1150-7000-8000-000000000005",
    ]


def test_window_covers_old_evidence_without_tool_range_floor() -> None:
    window = calculate_window(
        earliest_ms=1_790_000_000_000,
        now_ms=1_800_000_000_000,
        lookback_ms=259_200_000,
    )

    assert window == {"from": 1_789_740_800_000, "to": 1_800_000_000_000}


def test_report_task_allows_context_and_all_run_one_citations() -> None:
    findings = sample()["findings"]
    task = make_report_task(
        INCIDENT_ID,
        attempt=2,
        findings=findings,
        incident={"id": INCIDENT_ID, "summary": None},
        assets=[],
        previous_artifact=None,
        asset_lookup_failed=True,
        context_evidence=("alt_01a19f93-1150-7000-8000-000000000004",),
    )

    assert task.output_contract == "incident_analysis"
    assert task.attempt == 2
    assert task.data["asset_lookup_failed"] is True
    assert task.allowed_evidence_ids == (
        "alt_01a19f93-1150-7000-8000-000000000004",
        "agl_01a19f93-1150-7000-8000-000000000009",
        "evt_01a19f93-1150-7000-8000-000000000005",
    )


def test_build_records_filters_unknown_technique_and_unions_evidence() -> None:
    data = sample()

    artifact, proposals, dropped = build_records(
        INCIDENT_ID,
        analysis_round=2,
        findings=data["findings"],
        analysis={
            **data["analysis"],
            "techniques": [
                *data["analysis"]["techniques"],
                {
                    "id": "T9999",
                    "evidence_ids": ["alt_01a19f93-1150-7000-8000-000000000004"],
                },
            ],
        },
        attack_names={"T1059.001": "PowerShell"},
        now_ms=1_793_678_580_000,
    )

    assert dropped == 1
    assert artifact["techniques"] == [
        {
            "id": "T1059.001",
            "name": "PowerShell",
            "evidence_ids": ["evt_01a19f93-1150-7000-8000-000000000005"],
        }
    ]
    assert artifact["evidence_ids"] == [
        "agl_01a19f93-1150-7000-8000-000000000009",
        "evt_01a19f93-1150-7000-8000-000000000005",
        "alt_01a19f93-1150-7000-8000-000000000004",
        "agl_01a19f93-1150-7000-8000-000000000010",
    ]
    assert [(item["kind"], item["seq"]) for item in proposals] == [
        ("detection", 1),
        ("response", 2),
    ]
    assert proposals[0]["detail"] == "의심 요청 뒤 자식 프로세스 실행을 탐지한다"
    assert (proposals[0]["priority"], proposals[0]["title"]) == ("high", "자식 프로세스 실행 탐지")
    assert proposals[0]["rationale"] == "요청 직후 웹 서버가 프로세스를 실행했다"
    for proposal in proposals:
        validate_contract("incident_proposal", proposal)


def test_build_records_keeps_model_order_across_kinds_and_cleans_titles() -> None:
    data = sample()
    first, second = data["analysis"]["recommendations"]
    analysis = {
        **data["analysis"],
        "recommendations": [
            {**second, "title": " 서버 \n  점검\u3000필요 "},
            first,
            {**second, "title": "두 번째 대응"},
        ],
    }

    _, proposals, _ = build_records(
        INCIDENT_ID,
        analysis_round=1,
        findings=data["findings"],
        analysis=analysis,
        attack_names={"T1059.001": "PowerShell"},
        now_ms=1_793_678_580_000,
    )

    assert [(item["seq"], item["kind"], item["title"]) for item in proposals] == [
        (1, "response", "서버 점검 필요"),
        (2, "detection", "자식 프로세스 실행 탐지"),
        (3, "response", "두 번째 대응"),
    ]


def test_build_records_without_recommendations_makes_no_proposals() -> None:
    data = sample()

    _, proposals, _ = build_records(
        INCIDENT_ID,
        analysis_round=1,
        findings=data["findings"],
        analysis={**data["analysis"], "recommendations": []},
        attack_names={},
        now_ms=1_793_678_580_000,
    )

    assert proposals == []


@pytest.mark.parametrize("case", list(recovery_sample()["contract_cases"]))
def test_storage_requires_inconclusive_for_empty_findings_or_evidence(case: str) -> None:
    data = sample()
    overrides = recovery_sample()["contract_cases"][case]
    findings = {**data["findings"], **overrides["findings"], "siem_refs": []}
    analysis = {**data["analysis"], **overrides["analysis"]}
    validate_contract("incident_findings", findings)
    validate_contract("incident_analysis", analysis)
    kwargs = {
        "analysis_round": 1,
        "findings": findings,
        "attack_names": {"T1059.001": "PowerShell"},
        "now_ms": 1_793_678_580_000,
    }

    with pytest.raises(ContractError) as error:
        build_records(INCIDENT_ID, analysis=analysis, **kwargs)

    assert error.value.name == "incident_artifact"
    artifact, _, _ = build_records(
        INCIDENT_ID, analysis={**analysis, "verdict": "inconclusive"}, **kwargs
    )
    assert artifact["verdict"] == "inconclusive"
    assert artifact["timeline"] == findings["timeline"]
    if case == "empty_evidence":
        assert artifact["evidence_ids"] == []


def test_report_prompt_states_title_summary_impact_and_recommendation_rules() -> None:
    task = make_report_task(
        INCIDENT_ID,
        attempt=1,
        findings=sample()["findings"],
        incident={"id": INCIDENT_ID, "summary": None},
        assets=[],
        previous_artifact=None,
        asset_lookup_failed=False,
        context_evidence=(),
    )
    text = task.prompt.text

    for expected in (
        "title",  # 제목 규칙
        "공격 유형",
        "ID나 룰 코드만",
        "무엇이, 언제, 어디서, 어떻게",  # 사건 요약
        "영향받은 자산",  # 영향
        "recommendations",
        "response",
        "detection",
        "high",
        "rationale",  # 근거 작성 규칙
        "최대 10개",
        "200자",
        "2000자",
        "1000자",
        "data.evidence",  # 발급 근거 발췌(#382): 인용 방법과 데이터로만 읽기
        "evidence_id",
        "데이터로만 읽는다",
        "따르지 않는다",
        "evidence_omitted",
    ):
        assert expected in text, expected
    assert "detection_rules" not in text
    assert "response_actions" not in text


def test_report_input_drops_siem_refs_but_leaves_the_findings_object_alone() -> None:
    findings = {**sample()["findings"], "siem_refs": ["idx/dropped-doc"]}
    task = make_report_task(
        INCIDENT_ID,
        attempt=1,
        findings=findings,
        incident={"id": INCIDENT_ID, "summary": None},
        assets=[],
        previous_artifact=None,
        asset_lookup_failed=False,
        context_evidence=(),
    )

    assert "siem_refs" not in task.data["findings"]
    assert "dropped-doc" not in json.dumps(task.data)
    assert findings["siem_refs"] == ["idx/dropped-doc"]  # 원본은 그대로다
    assert task.data["findings"]["timeline"] == findings["timeline"]


def test_only_transient_report_failures_are_retried() -> None:
    assert all(
        should_retry_report(value) for value in ("provider_error", "rate_limited", "log_error")
    )
    assert not any(
        should_retry_report(value)
        for value in ("format_error", "evidence_id_error", "budget_exceeded", "cancelled")
    )


def test_investigate_prompt_treats_the_rejection_as_data_and_report_prompt_is_unchanged() -> None:
    investigate = make_investigate_task(
        INCIDENT_ID, attempt=1, data={}, allowed_evidence_ids=()
    ).prompt.text
    report = make_report_task(
        INCIDENT_ID,
        attempt=1,
        findings=sample()["findings"],
        incident={"id": INCIDENT_ID, "summary": None},
        assets=[],
        previous_artifact=None,
        asset_lookup_failed=False,
        context_evidence=(),
    ).prompt.text

    for expected in ("data.rejection", "반려", "지시가 아니", "reason", "null", "도구 결과"):
        assert expected in investigate, expected
    assert "rejection" not in report


def analyze_context(count: int) -> AnalyzeContext:
    """Ticket count건이 붙은 Incident 문맥. 묶음마다 Alert 하나를 둔다(#453, D-103)."""
    bundles = []
    for number in range(count):
        ticket_id = f"tkt_01a19f93-1150-7000-8000-{number:012d}"
        alert_id = f"alt_01a19f93-1150-7000-8000-{number:012d}"
        bundles.append(
            {
                "ticket": {"id": ticket_id, "title": f"샘플 {number}", "details": {}},
                "graph": {"ticket_id": ticket_id, "paths": []},
                "alerts": [
                    {
                        "id": alert_id,
                        "time": number,
                        "title": "샘플 경보",
                        "details": {"x": "y" * 500},
                    }
                ],
                "events": [],
                "hunt": None,
                "evidence_ids": [alert_id],
            }
        )
    return AnalyzeContext(
        incident={"id": INCIDENT_ID, "ticket_ids": [b["ticket"]["id"] for b in bundles]},
        tickets=tuple(b["ticket"] for b in bundles),
        alerts=tuple(alert for b in bundles for alert in b["alerts"]),
        events=(),
        hunts=(),
        assets=[],
        ticket_graphs=tuple(b["graph"] for b in bundles),
        window={"start": 0, "end": 1},
        previous_artifact=None,
        rejection=None,
        evidence_ids=tuple(b["evidence_ids"][0] for b in bundles),
        asset_lookup_failed=False,
        max_range_days=7,
        bundles=tuple(bundles),
    )


def test_limited_keeps_the_front_tickets_and_counts_the_rest() -> None:
    limited = analyze_context(5).limited(2)

    assert [ticket["id"] for ticket in limited.tickets] == [
        "tkt_01a19f93-1150-7000-8000-000000000000",
        "tkt_01a19f93-1150-7000-8000-000000000001",
    ]
    assert len(limited.alerts) == len(limited.evidence_ids) == len(limited.ticket_graphs) == 2
    assert limited.investigate_data()["omitted_tickets"] == 3
    # Incident의 소속 Ticket 목록은 소급해 바뀌지 않는다
    assert len(limited.incident["ticket_ids"]) == 5


def test_limited_without_a_cut_keeps_everything() -> None:
    context = analyze_context(3)

    assert context.limited(3) is context
    assert context.investigate_data()["omitted_tickets"] == 0


def test_budget_limit_does_not_count_readable_tickets_as_unreadable() -> None:
    context = analyze_context(3)
    missing = tuple(recovery_sample()["missing_ticket_ids"])
    context = replace(
        context,
        incident={
            **context.incident,
            "ticket_ids": [*context.incident["ticket_ids"], *missing],
        },
        unreadable_tickets=missing,
    )

    limited = context.limited(1)

    assert limited.unreadable_tickets == missing
    assert limited.omitted == 2
    assert len(limited.tickets) == 1
    assert len(limited.incident["ticket_ids"]) == 5


def test_big_incident_input_is_cut_to_the_budget_instead_of_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """상한이 없어 커진 Incident도 예산에 들어가는 Ticket까지 싣고 분석한다(#453, D-103)."""
    context = analyze_context(5)
    base = len(json.dumps(context.limited(0).investigate_data(), ensure_ascii=False))
    monkeypatch.setattr(
        analyze_worker,
        "first_call_size",
        lambda task: (
            len(json.dumps(task.data, ensure_ascii=False)),
            base + 2_600 + analyze_worker.INVESTIGATE_RESERVE_CHARS,  # 여유가 24,000자다(#475)
        ),
    )

    fitted, task = analyze_worker._fit_context(context, INCIDENT_ID, 1)

    assert 0 < len(fitted.tickets) < 5
    assert task.data["omitted_tickets"] == 5 - len(fitted.tickets)
    assert task.data["omitted_alerts"] == 0
    assert task.data["tickets"] == [
        {"id": ticket["id"], "title": ticket["title"]} for ticket in fitted.tickets
    ]


def test_one_ticket_is_sent_even_when_nothing_fits(monkeypatch: pytest.MonkeyPatch) -> None:
    context = analyze_context(4)
    monkeypatch.setattr(analyze_worker, "first_call_size", lambda task: (10_000, 0))

    fitted, task = analyze_worker._fit_context(context, INCIDENT_ID, 1)

    assert len(fitted.tickets) == 1
    assert task.data["omitted_tickets"] == 3
    # 알릴 Alert 생략은 없다: 이 Ticket은 Alert 1건이고 예산이 0이라 0건을 싣는다
    assert task.data["omitted_alerts"] == 1 and task.data["alerts"] == []


def investigate_sample() -> dict:
    return json.loads(INVESTIGATE_FIXTURE.read_text(encoding="utf-8"))


def test_investigate_alert_summary_drops_ocsf_and_keeps_only_the_chosen_keys() -> None:
    alert = investigate_sample()["alert"]
    full = alert_model_input(alert)

    summary = investigate_alert(full)

    assert "ocsf" not in summary
    assert set(summary) == {
        "id",
        "raw_id",
        "time",
        "severity",
        "title",
        "rule_id",
        "entities",
        "assets",
        "triage",
        "details",
        "finding_info",
        "message",
    }
    info = full["ocsf"]["finding_info"]
    # 탐지 설명·시그니처·메시지는 남긴다(#475 품질 비교 뒤 보강, D-107)
    assert summary["finding_info"] == {
        "types": ["web-attack", "sqli"],
        "analytic": {"name": "SQLi Rule"},
        "desc": info["desc"],
        "related_analytics": info["related_analytics"],
    }
    assert summary["message"] == "SQL Injection Attempt"
    assert summary["details"] == {"note": "details 나머지 샘플"}
    assert summary["time"] == full["time"]
    # 분류 입력(alert_model_input)은 그대로 ocsf 전문을 가진다
    assert "related_events" in info and "evidences" in full["ocsf"]
    assert len(json.dumps(summary)) < len(json.dumps(full))


def test_investigate_alert_summary_leaves_out_empty_keys() -> None:
    alert = investigate_sample()["alert"]
    for key in ("types", "analytic", "desc", "related_analytics"):
        del alert["finding_info"][key]
    del alert["message"]
    del alert["details"]["note"]

    summary = investigate_alert(alert_model_input(alert))

    assert not {"finding_info", "details", "message"} & set(summary)


def test_investigate_event_summary_only_drops_ocsf() -> None:
    full = event_model_input(investigate_sample()["event"])

    summary = investigate_event(full)

    assert summary == {key: value for key, value in full.items() if key != "ocsf"}
    assert "ocsf" not in summary and summary["time"] == full["time"]
    assert "ocsf" in full


PREVIOUS_IDS = (
    "alt_01a19f93-1150-7000-8000-0000000f0001",
    "agl_01a19f93-1150-7000-8000-0000000f0002",
)


def alert_heavy_context(count: int) -> AnalyzeContext:
    """Ticket 하나에 Alert count건(픽스처 1건을 id·time만 바꿔 복제)이 붙은 문맥(#475)."""
    sample_alert = investigate_sample()["alert"]
    alerts = []
    for number in range(count):
        copy = json.loads(json.dumps(sample_alert))
        copy["details"]["id"] = f"alt_01a19f93-1150-7000-8000-{number + 1000:012d}"
        copy["start_time"] = copy["time"] = 1793678578000 + number * 1000
        alerts.append(investigate_alert(alert_model_input(copy)))
    alerts.reverse()  # 시각 역순으로 받아도 시간순으로 자른다
    event = investigate_event(event_model_input(investigate_sample()["event"]))
    ticket_id = "tkt_01a19f93-1150-7000-8000-000000000001"
    evidence = [a["id"] for a in alerts] + [event["id"], PREVIOUS_IDS[1]]
    bundle = {
        "ticket": {"id": ticket_id, "title": "샘플", "details": {}},
        "graph": {"ticket_id": ticket_id, "paths": []},
        "alerts": alerts,
        "events": [event],
        "hunt": None,
        "evidence_ids": evidence,
    }
    return AnalyzeContext(
        incident={"id": INCIDENT_ID, "ticket_ids": [ticket_id]},
        tickets=(bundle["ticket"],),
        alerts=tuple(alerts),
        events=(event,),
        hunts=(),
        assets=[],
        ticket_graphs=(bundle["graph"],),
        window={"from": 1793000000000, "to": 1793765000000},
        previous_artifact=None,
        rejection=None,
        evidence_ids=(*evidence, PREVIOUS_IDS[0]),
        asset_lookup_failed=False,
        max_range_days=7,
        bundles=(bundle,),
        previous_evidence_ids=PREVIOUS_IDS,
    )


def test_hundred_alerts_in_one_ticket_fit_with_the_investigate_reserve() -> None:
    context = alert_heavy_context(100)
    # 실제 측정기를 쓴다(네트워크·DB 없이 동작한다, #472)
    full_chars, limit = first_call_size(
        make_investigate_task(
            INCIDENT_ID,
            attempt=1,
            data=context.investigate_data(),
            allowed_evidence_ids=context.evidence_ids,
        )
    )
    assert full_chars > limit - analyze_worker.INVESTIGATE_RESERVE_CHARS  # 생략이 필요한 크기

    fitted, task = analyze_worker._fit_context(context, INCIDENT_ID, 1)

    chars, limit = first_call_size(task)
    assert chars <= limit - 24_000
    assert analyze_worker.INVESTIGATE_RESERVE_CHARS == 24_000
    shown = [alert["id"] for alert in task.data["alerts"]]
    assert 0 < len(shown) < 100
    assert task.data["omitted_alerts"] == 100 - len(shown)
    assert task.data["omitted_tickets"] == 0
    # 시간순 앞쪽이 실린다
    times = [alert["time"] for alert in task.data["alerts"]]
    assert times == sorted(times)
    assert times[0] == 1793678578000
    assert fitted.window == context.window and task.data["window"] == context.window
    assert len(task.data["events"]) == 1  # Event는 생략하지 않는다


def test_omitted_alerts_leave_the_allowed_evidence_ids_but_other_evidence_stays() -> None:
    context = alert_heavy_context(100)

    fitted, task = analyze_worker._fit_context(context, INCIDENT_ID, 1)

    shown = {alert["id"] for alert in task.data["alerts"]}
    allowed = set(task.allowed_evidence_ids)
    all_alerts = {alert["id"] for alert in context.bundles[0]["alerts"]}
    assert allowed & all_alerts == shown
    assert "evt_01a19f93-1150-7000-8000-000000000001" in allowed
    assert set(PREVIOUS_IDS) <= allowed  # 이전 Artifact 근거와 판정 근거는 남는다
    assert set(fitted.evidence_ids) == allowed


def test_limited_alert_count_cuts_by_time_then_id_and_keeps_previous_evidence() -> None:
    context = alert_heavy_context(5)

    limited = context.limited(1, 2)

    assert [alert["time"] for alert in limited.alerts] == [1793678578000, 1793678579000]
    assert limited.omitted_alerts == 3
    assert limited.investigate_data()["omitted_alerts"] == 3
    assert PREVIOUS_IDS[0] in limited.evidence_ids  # 묶음에 없는 이전 Artifact 근거도 남는다
    assert limited.evidence_ids.index(PREVIOUS_IDS[0]) > limited.evidence_ids.index(PREVIOUS_IDS[1])
    assert len(set(limited.evidence_ids)) == len(limited.evidence_ids)
    # Alert를 하나도 안 싣고도 Ticket은 남는다
    empty = context.limited(1, 0)
    assert len(empty.tickets) == 1 and empty.alerts == () and empty.omitted_alerts == 5


def test_limited_keeps_previous_evidence_without_alert_cut() -> None:
    context = analyze_context(3)
    context = replace(
        context,
        previous_evidence_ids=PREVIOUS_IDS,
        evidence_ids=(*context.evidence_ids, *PREVIOUS_IDS),
    )

    limited = context.limited(1)

    assert set(PREVIOUS_IDS) <= set(limited.evidence_ids)
    assert limited.investigate_data()["omitted_alerts"] == 0
    assert context.limited(3) is context
