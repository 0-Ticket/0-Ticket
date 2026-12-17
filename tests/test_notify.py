"""Slack 알림(#489, D-113): DB 없이 보는 규칙. 주소 검사, 운영 값 범위, 알림 본문, 전송 결과 분류,
가림, 실행기 단계와 권한. 실제 Slack은 부르지 않는다(httpx.MockTransport)."""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet

from soc.agent.config import load_full_config as load_config
from soc.agent.executor import EXECUTOR_STAGES, read_settings
from soc.agent.redact import REDACTED, build_redactor
from soc.auth.permissions import ANALYST_DEFAULT, PERMISSIONS
from soc.notify import secret, send, store
from soc.pipeline.config import build_executor_config

FIXTURES = Path(__file__).parent / "fixtures" / "notify"
WEBHOOKS = json.loads((FIXTURES / "webhooks.json").read_text("utf-8"))
TARGETS = json.loads((FIXTURES / "targets.json").read_text("utf-8"))
URL = WEBHOOKS["good"][0]
WHEN = datetime(2026, 12, 16, 10, 0, 0, tzinfo=UTC)
INC = TARGETS["incidents"][0]["id"]
TKT = TARGETS["tickets"][0]["id"]


# 주소


@pytest.mark.parametrize("url", WEBHOOKS["good"])
def test_slack_incoming_webhook_urls_are_accepted(url: str) -> None:
    assert store.check_webhook_url(url) == url


@pytest.mark.parametrize("url", WEBHOOKS["bad"])
def test_other_webhook_urls_are_refused_without_echoing_them(url: str) -> None:
    with pytest.raises(store.UrlNotAllowed) as caught:
        store.check_webhook_url(url)
    assert url not in str(caught.value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://soc.example", "https://soc.example"),
        ("http://10.0.0.5:5173/", "http://10.0.0.5:5173"),
        ("https://soc.example/app/", "https://soc.example/app"),
        (None, None),
        ("", None),
    ],
)
def test_ui_base_url_is_normalized(value: str | None, expected: str | None) -> None:
    assert store.check_ui_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://user:pass@soc.example",
        "https://user@soc.example",
        "ftp://soc.example",
        "javascript:alert(1)",
        "https://soc.example/?a=1",
        "https://soc.example/#x",
        "https://soc.example/a b",
        "https://soc.example/<x>",
        "https://soc.example/a|b",
        "soc.example",
        "https://" + "a" * 2000 + ".example",
    ],
)
def test_ui_base_url_refuses_credentials_and_odd_shapes(value: str) -> None:
    with pytest.raises(store.UrlNotAllowed):
        store.check_ui_base_url(value)


# 운영 값


def test_limits_are_the_planned_table() -> None:
    assert store.LIMITS == {
        "send_timeout_seconds": (5, 1, 30),
        "max_attempts": (5, 1, 10),
        "retry_first_seconds": (10, 1, 300),
        "retry_max_seconds": (600, 10, 3600),
        "expire_seconds": (1800, 300, 86400),
        "per_minute_limit": (10, 1, 60),
        "send_gap_seconds": (1, 1, 10),
    }
    assert store.WINDOW_SECONDS == 60


def _defaults() -> dict:
    return {key: default for key, (default, _, _) in store.LIMITS.items()}


@pytest.mark.parametrize("key", list(store.LIMITS))
def test_limits_accept_bounds_and_refuse_outside(key: str) -> None:
    _, low, high = store.LIMITS[key]
    for good in (low, high):
        values = {**_defaults(), key: good}
        if key == "retry_first_seconds":
            values["retry_max_seconds"] = 3600
        if key == "retry_max_seconds":
            values["retry_first_seconds"] = 1
        store.check_limits(values)
    for bad in (low - 1, high + 1, float(low), True, "5", None):
        with pytest.raises(store.SettingsError) as caught:
            store.check_limits({**_defaults(), key: bad})
        assert caught.value.status == 422
        assert caught.value.code == "notify_value_out_of_range"
        assert caught.value.extra == {"fields": [key]}


def test_first_retry_wait_cannot_exceed_the_maximum() -> None:
    with pytest.raises(store.SettingsError) as caught:
        store.check_limits({**_defaults(), "retry_first_seconds": 300, "retry_max_seconds": 200})
    assert caught.value.extra == {"fields": ["retry_first_seconds", "retry_max_seconds"]}


def test_backoff_doubles_up_to_the_maximum() -> None:
    assert [send.backoff(n, 10, 600) for n in (1, 2, 3, 6, 7, 30)] == [10, 20, 40, 320, 600, 600]


# 알림 본문


def test_incident_text_has_only_kind_id_severity_time_and_link() -> None:
    text = send.event_text(store.AWAITING, INC, 5, WHEN, "https://soc.example")
    assert text == (
        "[0-Ticket] Incident 승인 대기\n"
        f"ID: {INC}\n"
        "심각도: 5\n"
        "발생: 2026-12-16 10:00:00 UTC\n"
        f"링크: https://soc.example/incidents/{INC}"
    )
    for leaked in (TARGETS["title"], TARGETS["summary"]):
        assert leaked not in text


def test_l3_text_has_no_severity_and_links_the_ticket_list() -> None:
    text = send.event_text(store.L3, TKT, None, WHEN, "https://soc.example")
    assert "심각도" not in text
    assert text.endswith(f"링크: https://soc.example/tickets?selected={TKT}")
    assert text.startswith("[0-Ticket] L3 위협 확인\n")


def test_held_text_and_no_link_without_ui_base_url() -> None:
    text = send.event_text(store.HELD, INC, 4, WHEN, None)
    assert text.startswith("[0-Ticket] Incident 분석 보류\n")
    assert "링크" not in text and "http" not in text


def test_summary_text_counts_kinds_and_links_the_incident_list() -> None:
    text = send.summary_text({store.AWAITING: 3, store.L3: 1}, WHEN, "https://soc.example")
    assert text == (
        "[0-Ticket] 알림 한도 초과 요약\n"
        "윈도우: 2026-12-16 10:00:00 UTC부터 1분\n"
        "Incident 승인 대기 3건, L3 위협 확인 1건\n"
        "링크: https://soc.example/incidents"
    )
    assert "링크" not in send.summary_text({store.HELD: 2}, WHEN, None)


# 전송


def _post(handler, url: str = URL) -> tuple[send.Outcome, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return send.post(url, "hello", 5, transport=httpx.MockTransport(record)), seen


def test_post_sends_json_text_once() -> None:
    outcome, seen = _post(lambda r: httpx.Response(200, text="ok"))
    assert outcome == send.Outcome(ok=True)
    assert len(seen) == 1 and seen[0].method == "POST"
    assert json.loads(seen[0].content) == {"text": "hello"}


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (
            httpx.Response(429, headers={"Retry-After": "7"}),
            send.Outcome(error="http_429", retry=True, retry_after=7),
        ),
        (httpx.Response(429), send.Outcome(error="http_429", retry=True)),
        (
            httpx.Response(429, headers={"Retry-After": "soon"}),
            send.Outcome(error="http_429", retry=True),
        ),
        (httpx.Response(500), send.Outcome(error="http_500", retry=True)),
        (httpx.Response(503, text="secret body"), send.Outcome(error="http_503", retry=True)),
        (httpx.Response(404, text="no_service"), send.Outcome(error="http_404")),
        (httpx.Response(410, text="channel_is_archived"), send.Outcome(error="http_410")),
        (httpx.Response(400, text="invalid_payload"), send.Outcome(error="http_400")),
        (
            httpx.Response(302, headers={"Location": "https://evil.example/"}),
            send.Outcome(error="http_302"),
        ),
    ],
)
def test_post_classifies_responses(response: httpx.Response, expected: send.Outcome) -> None:
    outcome, seen = _post(lambda r: response)
    assert outcome == expected
    assert len(seen) == 1  # 리다이렉트를 따라가지 않는다


def test_network_errors_retry_with_the_class_name_only() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout(f"timed out to {request.url}")

    outcome, _ = _post(fail)
    assert outcome == send.Outcome(error="ConnectTimeout", retry=True)
    assert URL not in repr(outcome)


def test_post_refuses_a_non_slack_url_without_a_request() -> None:
    outcome, seen = _post(lambda r: httpx.Response(200), url=WEBHOOKS["bad"][0])
    assert outcome == send.Outcome(error="url_not_allowed")
    assert seen == []


@pytest.mark.parametrize("level", [logging.INFO, logging.DEBUG])
@pytest.mark.parametrize("status", [200, 302, 429, 500])
@pytest.mark.parametrize("url", [URL, URL.replace("hooks.slack.com", "hooks.slack.com:443")])
def test_httpx_logs_never_contain_webhook_secrets(caplog, level, status, url) -> None:
    caplog.set_level(level)
    _post(lambda r: httpx.Response(status), url=url)
    # URL뿐 아니라 비밀 경로도 로그에서 빠져야 한다. 가짜 요청만 쓴다.
    path = httpx.URL(url).path.removeprefix("/services/")
    assert path not in caplog.text
    assert not any(path in repr(record.args) for record in caplog.records)
    # 다른 HTTP 요청의 로그를 통째로 끄지 않는다.
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as client:
        client.get("https://example.test/health")
    assert "https://example.test/health" in caplog.text


# 비밀


def test_webhook_url_round_trips_through_the_notify_master_key(monkeypatch) -> None:
    monkeypatch.setenv("NOTIFY_MASTER_KEY", Fernet.generate_key().decode())
    stored = secret.encrypt(URL)
    assert URL not in stored
    assert secret.decrypt(stored) == URL
    assert secret.url_hint(URL) == URL[-4:]


@pytest.mark.parametrize("value", [None, "", "not-a-fernet-key"])
def test_missing_or_bad_master_key_refuses(monkeypatch, value: str | None) -> None:
    if value is None:
        monkeypatch.delenv("NOTIFY_MASTER_KEY", raising=False)
    else:
        monkeypatch.setenv("NOTIFY_MASTER_KEY", value)
    monkeypatch.setenv(
        "LLM_MASTER_KEY", Fernet.generate_key().decode()
    )  # 다른 키로 대신하지 않는다
    with pytest.raises(secret.MasterKeyError):
        secret.require_master_key()


def test_notify_master_key_is_not_the_llm_master_key(monkeypatch) -> None:
    monkeypatch.setenv("NOTIFY_MASTER_KEY", Fernet.generate_key().decode())
    stored = secret.encrypt(URL)
    monkeypatch.setenv("NOTIFY_MASTER_KEY", Fernet.generate_key().decode())
    with pytest.raises(secret.MasterKeyError):
        secret.decrypt(stored)


def test_redactor_hides_the_notify_master_key_and_webhook_urls() -> None:
    key = Fernet.generate_key().decode()
    redact = build_redactor({}, {"NOTIFY_MASTER_KEY": key})
    out = redact({"note": f"key {key} hook {URL} and {WEBHOOKS['good'][1]}."})
    assert key not in out["note"] and URL not in out["note"]
    assert WEBHOOKS["good"][1] not in out["note"]
    assert out["note"].count(REDACTED) == 3


# 실행기·권한


def test_notify_is_an_executor_stage_on_by_default(default_config_dir) -> None:
    assert "notify" in EXECUTOR_STAGES
    config = load_config(default_config_dir)
    assert config["executor"]["notify"] == {
        "interval_seconds": 10,
        "poll_limit": 20,
        "workers": ["soc.notify.worker:build_worker"],
    }
    _, stages = read_settings(config)
    notify = next(s for s in stages if s.stage == "notify")
    assert notify.interval_seconds == 10 and notify.poll_limit == 20
    # 활성화 파이프도 같은 단계를 그대로 띄운다
    assert build_executor_config(config)["executor"]["notify"] == config["executor"]["notify"]


def test_notify_stage_settings_are_checked(default_config_dir) -> None:
    from soc.agent.executor import ExecutorConfigError

    config = load_config(default_config_dir)
    config["executor"]["notify"]["poll_limit"] = 0
    with pytest.raises(ExecutorConfigError, match=r"\[executor.notify\] poll_limit"):
        read_settings(config)


def test_build_worker_needs_only_the_database_url(monkeypatch) -> None:
    from soc.notify.worker import NotifyWorker, build_worker

    monkeypatch.delenv("NOTIFY_MASTER_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@127.0.0.1:1/x")
    worker = build_worker({})
    assert isinstance(worker, NotifyWorker)
    assert (worker.stage, worker.name) == ("notify", "notify")
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(ValueError):
        build_worker({})


def test_notify_permissions_are_granted_by_admin_only() -> None:
    assert {"notify.read", "notify.update"} <= set(PERMISSIONS)
    assert "notify.read" not in ANALYST_DEFAULT


def test_webhook_fixtures_use_noncredential_placeholder_paths() -> None:
    from urllib.parse import urlsplit

    expected = {"/services/test-only-a", "/services/test-only-b"}
    assert all(urlsplit(value).path in expected for value in WEBHOOKS["good"])
    assert all("FAKEfake" not in value for value in WEBHOOKS["good"] + WEBHOOKS["bad"])
    assert all(
        len([part for part in urlsplit(value).path.split("/") if part]) <= 2
        for value in WEBHOOKS["good"] + WEBHOOKS["bad"]
    )
