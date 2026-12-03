"""Ticket 정책 로드, 계약, API 요청 경계를 확인한다(#246)."""

import json
from pathlib import Path

import pytest
from auth_support import admin_client, make_client

from soc.api.app import create_app
from soc.api.config import load_settings
from soc.contracts import ContractError, validate_contract
from soc.ticketing import ConfigError, Scenario, TicketingPolicy, load_policy, parse_policy


def test_default_ticketing_policy_is_default(default_config_dir: Path) -> None:
    assert load_policy(default_config_dir) == TicketingPolicy("default", ())


def test_local_ticketing_policy_overrides_default(tmp_path: Path) -> None:
    (tmp_path / "default.toml").write_text(
        '[ticketing]\nmode = "default"\nscenarios = []\n', encoding="utf-8"
    )
    (tmp_path / "local.toml").write_text(
        '[ticketing]\nmode = "scenario"\n'
        '[[ticketing.scenarios]]\nname = "login"\nrule_ids = ["rule-1"]\n',
        encoding="utf-8",
    )

    assert load_policy(tmp_path) == TicketingPolicy(
        "scenario", (Scenario("login", ("rule-1",), 15, "src_ip"),)
    )


def test_scenario_fills_defaults_and_keeps_given_values() -> None:
    policy = parse_policy(
        {
            "mode": "scenario",
            "scenarios": [
                {"name": "a", "rule_ids": ["r1", "r2"]},
                {"name": "b", "rule_ids": ["r3"], "window_minutes": 1440, "group_by": "user"},
            ],
        }
    )

    assert policy.as_dict() == {
        "mode": "scenario",
        "scenarios": [
            {"name": "a", "rule_ids": ["r1", "r2"], "window_minutes": 15, "group_by": "src_ip"},
            {"name": "b", "rule_ids": ["r3"], "window_minutes": 1440, "group_by": "user"},
        ],
    }
    assert policy.scenario_for("r2") == policy.scenarios[0]
    assert policy.scenario_for("r3") == policy.scenarios[1]
    assert policy.scenario_for("other") is None


def _scenario(**override: object) -> dict[str, object]:
    return {"mode": "scenario", "scenarios": [{"name": "a", "rule_ids": ["r1"], **override}]}


@pytest.mark.parametrize(
    "value",
    [
        None,
        {},
        {"mode": "unknown", "scenarios": []},
        {"mode": "auto", "scenarios": []},
        {"mode": "default", "scenarios": "rule-1"},
        {"mode": "default", "scenarios": [], "extra": True},
        {"mode": "default", "scenarios": ["rule-1"]},
        _scenario(group_by="hostname"),
        _scenario(window_minutes=0),
        _scenario(window_minutes=1441),
        _scenario(window_minutes=1.5),
        _scenario(window_minutes=True),
        _scenario(name=""),
        _scenario(name="   "),
        _scenario(rule_ids=[]),
        _scenario(rule_ids=[1]),
        _scenario(rule_ids="r1"),
        _scenario(extra=True),
        {"mode": "scenario", "scenarios": [{"rule_ids": ["r1"]}]},
        {
            "mode": "scenario",
            "scenarios": [{"name": "a", "rule_ids": ["r1"]}, {"name": "a", "rule_ids": ["r2"]}],
        },
    ],
    ids=[
        "none",
        "empty",
        "unknown_mode",
        "old_auto_mode",
        "scenarios_not_list",
        "extra_key",
        "scenario_not_table",
        "group_by_not_in_list",
        "window_zero",
        "window_over_1440",
        "window_float",
        "window_bool",
        "empty_name",
        "blank_name",
        "empty_rule_ids",
        "rule_id_not_string",
        "rule_ids_not_list",
        "scenario_extra_key",
        "missing_name",
        "duplicate_name",
    ],
)
def test_invalid_ticketing_policy_is_rejected(value: object) -> None:
    with pytest.raises(ConfigError):
        parse_policy(value)


def test_rule_in_two_scenarios_is_rejected_without_echoing_values() -> None:
    marker = "RULE-MUST-NOT-LEAK"
    value = {
        "mode": "scenario",
        "scenarios": [{"name": "a", "rule_ids": [marker]}, {"name": "b", "rule_ids": [marker]}],
    }

    with pytest.raises(ConfigError) as error:
        parse_policy(value)

    assert "여러 시나리오" in str(error.value)
    assert marker not in str(error.value)


def test_old_scenario_rule_ids_key_tells_to_use_scenarios() -> None:
    with pytest.raises(ConfigError, match="scenario_rule_ids는 scenarios로 바꾼다"):
        parse_policy({"mode": "scenario", "scenario_rule_ids": ["r1"]})


def test_old_auto_mode_error_tells_to_use_default() -> None:
    with pytest.raises(ConfigError, match="default"):
        parse_policy({"mode": "auto", "scenarios": []})


def _ticket(origin: str, count: int) -> dict:
    fixture = Path(__file__).parent / "fixtures" / "contracts" / "valid" / "ticket.json"
    ticket = json.loads(fixture.read_text(encoding="utf-8"))[0]["data"]
    ticket["origin"] = origin
    ticket["alert_ids"] = [f"alt_01a19f93-1150-7000-8000-{n:012d}" for n in range(1, count + 1)]
    return ticket


@pytest.mark.parametrize("origin", ["auto", "l1"])
def test_auto_and_l1_ticket_contract_rejects_multiple_alerts(origin: str) -> None:
    with pytest.raises(ContractError) as error:
        validate_contract("ticket", _ticket(origin, 2))

    assert [(violation.path, violation.rule) for violation in error.value.violations] == [
        ("alert_ids", "maxItems")
    ]


@pytest.mark.parametrize("count", [1, 2, 10])
def test_scenario_ticket_contract_allows_up_to_ten_alerts(count: int) -> None:
    validate_contract("ticket", _ticket("scenario", count))


def test_scenario_ticket_contract_rejects_eleven_alerts() -> None:
    with pytest.raises(ContractError) as error:
        validate_contract("ticket", _ticket("scenario", 11))

    assert [(violation.path, violation.rule) for violation in error.value.violations] == [
        ("alert_ids", "maxItems")
    ]


def test_l3_ticket_contract_still_allows_multiple_alerts() -> None:
    fixture = Path(__file__).parent / "fixtures" / "contracts" / "valid" / "ticket.json"
    tickets = json.loads(fixture.read_text(encoding="utf-8"))
    ticket = next(row["data"] for row in tickets if row["case"] == "l3_escalated")
    ticket["alert_ids"] = [
        "alt_01a19f93-1150-7000-8000-000000000001",
        "alt_01a19f93-1150-7000-8000-000000000002",
    ]

    validate_contract("ticket", ticket)


def test_ticketing_policy_api_is_connected_and_needs_a_session() -> None:
    app = create_app(load_settings())
    operations = app.openapi()["paths"]["/api/ticketing-policy"]
    assert set(operations) == {"get", "put"}

    client = make_client()
    assert client.get("/api/ticketing-policy").status_code == 401
    body = {"mode": "default", "scenarios": []}
    assert client.put("/api/ticketing-policy", json=body).status_code == 401


def test_invalid_policy_body_does_not_echo_values_or_require_database(
    caplog: pytest.LogCaptureFixture,
) -> None:
    marker = "BODY-MUST-NOT-LEAK"
    with admin_client() as client:
        response = client.put(
            "/api/ticketing-policy",
            json={"mode": marker, "scenarios": []},
        )

    assert response.status_code == 422
    assert response.json() == {"error": "invalid_body", "fields": ["mode"]}
    assert marker not in response.text
    assert marker not in caplog.text
