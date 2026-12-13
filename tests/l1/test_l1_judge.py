"""L1 Alert·Ticket 입력과 상태 판정을 확인한다."""

import copy
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from soc.agent import AgentTask, first_call_size
from soc.agent.config import load_config
from soc.l1.judge import _alert_data, _task, decide

_FIXTURE = Path(__file__).parent.parent / "fixtures" / "l1_judge" / "decisions.json"
CASES = json.loads(_FIXTURE.read_text(encoding="utf-8"))
_ALERT_FIXTURE = Path(__file__).parents[1] / "fixtures" / "l1" / "ticket_alerts.json"
ALERTS = json.loads(_ALERT_FIXTURE.read_text(encoding="utf-8"))["alerts"]


class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def fetchall(self) -> list[dict[str, Any]]:
        return self._rows


class _AlertConnection:
    def __init__(self, alerts: list[dict[str, Any]]) -> None:
        self._alerts = {alert["id"]: alert for alert in alerts}

    def execute(self, _query: str, params: tuple[list[str]]) -> _Rows:
        return _Rows([self._alerts[alert_id] for alert_id in params[0]])


def _alert_rows(count: int) -> list[dict[str, Any]]:
    first = copy.deepcopy(ALERTS[0])
    base_time = datetime.fromisoformat(first["time"].replace("Z", "+00:00"))
    rows = []
    for index in range(count):
        row = copy.deepcopy(first)
        row["id"] = f"alt_01a19f93-1150-7000-8000-{index + 1:012d}"
        row["time"] = base_time + timedelta(seconds=index)
        row["title"] = f"{first['title']} {index + 1:03d}"
        row["ocsf"]["finding_info"]["desc"] = (
            f"{first['ocsf']['finding_info']['desc']} "
            "Source and destination activity were checked against the same rule. "
            "The event occurred during the observed authentication window. "
        ) * 3
        rows.append(row)
    return rows


def _ticket_task(
    alerts: list[dict[str, Any]], *, config: dict[str, Any] | None = None
) -> AgentTask:
    ticket = {
        "id": "tkt_01a19f93-1150-7000-8000-000000000001",
        "origin": "scenario",
        "entities": {"host_name": ["ops-host-03"]},
        "alert_ids": [alert["id"] for alert in alerts],
    }
    return _task(_AlertConnection(alerts), ticket, attempt=1, config=config)


@pytest.mark.parametrize(
    "case", CASES, ids=lambda case: f"{case['subject']}-{case['decision']}-{case['confidence']}"
)
def test_p04_status_table(case: dict) -> None:
    """case는 대상·판정·확신도와 기대 상태가 담긴 fixture다."""
    verdict = {"decision": case["decision"], "confidence": case["confidence"]}
    assert decide(case["subject"], verdict, 0.8) == case["status"]


def test_alert_data_keeps_only_the_expected_optional_summary_fields() -> None:
    row = copy.deepcopy(ALERTS[0])
    row["time"] = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))

    data = _alert_data(row)

    assert data["finding_info"] == {
        "types": ["Credential Access", "Brute Force"],
        "analytic": {"name": "Repeated privileged login failures"},
        "desc": "Several failed privileged logins came from one source address.",
        "related_analytics": [
            {"uid": "auth-failures-17", "name": "Repeated privileged login failures"}
        ],
    }
    assert data["message"] == "A privileged account had repeated login failures from 192.0.2.45."
    assert "ocsf" not in data
    assert "class_uid" not in data
    assert "uid" not in data["finding_info"]
    assert "title" not in data["finding_info"]
    assert "uid" not in data["finding_info"]["analytic"]


def test_single_alert_task_uses_the_same_summary_projection(
    default_config_dir: Path,
) -> None:
    row = copy.deepcopy(ALERTS[0])
    row["time"] = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))

    task = _task(None, row, attempt=1, config=load_config(default_config_dir))

    assert task.task == "l1_alert_triage"
    assert task.data["alert"]["finding_info"] == _alert_data(row)["finding_info"]
    assert task.data["alert"]["message"] == _alert_data(row)["message"]


def test_single_alert_ticket_skips_budget_fitting_and_omission_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "soc.l1.judge.load_config",
        lambda: pytest.fail("single-Alert Ticket should not load config"),
    )

    task = _ticket_task(_alert_rows(1))

    assert task.task == "l1_ticket_judgment"
    assert len(task.data["alerts"]) == 1
    assert "omitted_alerts" not in task.data


def test_alert_data_omits_empty_or_malformed_optional_summary_fields() -> None:
    row = copy.deepcopy(ALERTS[1])
    row["time"] = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
    row["ocsf"] = {
        "finding_info": {
            "types": [],
            "analytic": [],
            "desc": None,
            "related_analytics": [],
        },
        "message": "",
    }

    data = _alert_data(row)

    assert "finding_info" not in data
    assert "message" not in data


def test_ticket_input_fits_as_many_alerts_as_possible_with_real_config(
    default_config_dir: Path,
) -> None:
    config = load_config(default_config_dir)
    alerts = list(reversed(_alert_rows(80)))

    task = _ticket_task(alerts, config=config)

    shown = task.data["alerts"]
    assert 0 < len(shown) < len(alerts)
    assert shown == [_alert_data(row) for row in alerts[: len(shown)]]
    assert task.data["omitted_alerts"] == len(alerts) - len(shown)
    assert task.allowed_evidence_ids == tuple(row["id"] for row in shown)
    size, limit = first_call_size(task, config)
    assert size <= limit - 20_000
    times = [row["time"].timestamp() * 1000 for row in alerts]
    assert task.data["window_start_ms"] == int(min(times)) - 6 * 86_400_000
    assert task.data["window_end_ms"] == int(max(times)) + 86_400_000


def test_ticket_input_omits_count_when_all_alerts_fit(default_config_dir: Path) -> None:
    config = load_config(default_config_dir)
    config["agent"]["l1"]["max_input_chars"] = 100_000

    task = _ticket_task(_alert_rows(2), config=config)

    assert len(task.data["alerts"]) == 2
    assert "omitted_alerts" not in task.data


def test_ticket_input_keeps_one_alert_when_summary_already_exceeds_budget(
    default_config_dir: Path,
) -> None:
    config = load_config(default_config_dir)
    config["agent"]["l1"]["max_input_chars"] = 1
    alerts = _alert_rows(3)

    task = _ticket_task(alerts, config=config)

    assert [alert["id"] for alert in task.data["alerts"]] == [alerts[0]["id"]]
    assert task.data["omitted_alerts"] == 2
    size, limit = first_call_size(task, config)
    assert size > limit  # run keeps using its existing budget_exceeded failure path
