"""Slack 알림(#489, D-113): 실제 DB로 설정 API·권한·비밀 보관과 알림 워커를 본다.

워커는 감지·중복·재확인·전송 간격·분당 한도 요약·재시도·포기를 본다.
Slack은 httpx.MockTransport 스텁이고 실제로 부르지 않는다.
"""

import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from auth_support import make_client, make_user
from conftest import HiddenUrl
from cryptography.fernet import Fernet
from psycopg.types.json import Jsonb

from soc.db.migrate import MIGRATIONS_DIR, migrate
from soc.notify import store
from soc.notify.worker import NotifyWorker

pytestmark = pytest.mark.db

FIXTURES = Path(__file__).parent / "fixtures" / "notify"
TARGETS = json.loads((FIXTURES / "targets.json").read_text("utf-8"))
WEBHOOKS = json.loads((FIXTURES / "webhooks.json").read_text("utf-8"))
INVALID_INTEGERS = json.loads((FIXTURES / "invalid_integers.json").read_text("utf-8"))["values"]
URL, URL2 = WEBHOOKS["good"]
USER_ID = "00000000-0000-4000-8000-000000000001"  # auth_support.make_user의 id
INC = [i["id"] for i in TARGETS["incidents"]]
TKT_L3 = TARGETS["tickets"][0]["id"]
HELD_AT = TARGETS["incidents"][2]["details"]["l2_analyze"]["held_at"]


# 준비


def insert_targets(conn: psycopg.Connection) -> None:
    for item in TARGETS["incidents"]:
        conn.execute(
            "INSERT INTO incidents (id, title, summary, status, ticket_ids, entities, severity,"
            " assessed_severity, analysis_round, review_round, created_at, updated_at, details)"
            " VALUES (%s, %s, %s, %s, %s, '[]', %s, %s, %s, 0, now(), now(), %s)",
            (
                item["id"],
                TARGETS["title"],
                TARGETS["summary"],
                item["status"],
                [TARGETS["tickets"][1]["id"]],
                item["severity"],
                item["assessed_severity"],
                item["analysis_round"],
                Jsonb(item["details"]),
            ),
        )
    for hunt in TARGETS["hunts"]:
        conn.execute(
            "INSERT INTO hunts (id, hunt_run_id, status, hypothesis, attack_techniques,"
            " evidence_ids, entities, attempts, created_at, updated_at, details)"
            " VALUES (%s, 'hrn_x', 'confirmed', %s, '{}', '{}', '[]', 1, now(), now(), '{}')",
            (hunt["id"], TARGETS["title"]),
        )
    for ticket in TARGETS["tickets"]:
        conn.execute(
            "INSERT INTO tickets (id, origin, status, alert_ids, entities, created_at, updated_at,"
            " details, hunt_id, title) VALUES (%s, %s, %s, %s, '[]', now(), now(), '{}', %s, %s)",
            (
                ticket["id"],
                ticket["origin"],
                ticket["status"],
                ticket["alert_ids"],
                ticket["hunt_id"],
                TARGETS["title"],
            ),
        )


@pytest.fixture
def db(temp_database: HiddenUrl, monkeypatch: pytest.MonkeyPatch) -> HiddenUrl:
    migrate(temp_database)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, status)"
            " VALUES (%s, 'tester', 'Tester', 'x', 'admin', 'active')",
            (USER_ID,),
        )
        insert_targets(conn)
    monkeypatch.setenv("DATABASE_URL", temp_database)
    monkeypatch.setenv("NOTIFY_MASTER_KEY", Fernet.generate_key().decode())
    return temp_database


@pytest.fixture
def client():
    return make_client(make_user("admin"))


def q(db: str, query: str, params: Any = None) -> list[tuple]:
    with psycopg.connect(db, autocommit=True) as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else []


def one(db: str, query: str, params: Any = None) -> Any:
    return q(db, query, params)[0][0]


def run(db: str, fn, *args: Any, **kwargs: Any) -> Any:
    with psycopg.connect(db, autocommit=True) as conn:
        return fn(conn, *args, **kwargs)


class Slack:
    """가짜 Slack. 응답을 차례로 꺼내고 다 쓰면 200이다."""

    def __init__(self, *responses: Any, delay: float = 0) -> None:
        self.responses = list(responses)
        self.requests: list[tuple[str, str]] = []
        self.delay = delay
        self.lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        time.sleep(self.delay)
        with self.lock:
            self.requests.append((str(request.url), json.loads(request.content)["text"]))
            response = self.responses.pop(0) if self.responses else httpx.Response(200)
        if isinstance(response, Exception):
            raise response
        return response

    @property
    def texts(self) -> list[str]:
        return [text for _, text in self.requests]


class Sleeps(list):
    def __call__(self, seconds: float) -> None:
        self.append(seconds)


def worker(db: str, slack: Slack, sleeps: Sleeps | None = None) -> NotifyWorker:
    return NotifyWorker(
        db, transport=httpx.MockTransport(slack), sleep=Sleeps() if sleeps is None else sleeps
    )


def cycle(w: NotifyWorker, limit: int = 20) -> list[str]:
    ids = list(w.poll(limit))
    for subject in ids:
        w.handle(subject)
    return ids


def hook(db: str, url: str = URL, name: str = "soc") -> str:
    return run(db, store.create_webhook, USER_ID, name, url)


def enable(db: str, kind: str, webhook: str, min_severity: int | None = None) -> None:
    run(
        db,
        store.save_rule,
        USER_ID,
        kind,
        enabled=True,
        min_severity=min_severity,
        webhook_id=webhook,
    )


def settings(db: str, **values: Any) -> None:
    current = run(db, store.read_settings)
    run(db, store.save_settings, USER_ID, {**current, **values})


def due_now(db: str) -> None:
    """재시도 대기를 건너뛴다(시계를 기다리지 않는다)."""
    q(db, "UPDATE notify_events SET next_attempt_at = now() WHERE status = 'pending'")
    q(db, "UPDATE notify_summaries SET next_attempt_at = now() WHERE status = 'pending'")


# 마이그레이션


def test_migration_defaults_and_agent_reader_has_no_access(db) -> None:
    assert run(db, store.read_settings) == {
        "ui_base_url": None,
        **{key: default for key, (default, _, _) in store.LIMITS.items()},
    }
    rules = run(db, store.list_rules)
    assert [(r["kind"], r["enabled"], r["min_severity"], r["webhook_id"]) for r in rules] == [
        (store.AWAITING, False, None, None),
        (store.HELD, False, None, None),
        (store.L3, False, None, None),
    ]
    tables = [
        r[0] for r in q(db, "SELECT tablename FROM pg_tables WHERE tablename LIKE 'notify_%'")
    ]
    assert sorted(tables) == [
        "notify_changes",
        "notify_events",
        "notify_rules",
        "notify_settings",
        "notify_summaries",
        "notify_webhooks",
    ]
    granted = q(
        db,
        "SELECT table_name FROM information_schema.role_table_grants"
        " WHERE grantee = 'soc_agent_reader' AND table_name LIKE 'notify_%'",
    )
    assert granted == []


def test_migration_applies_to_an_existing_database(
    temp_database: HiddenUrl, tmp_path: Path
) -> None:
    older = tmp_path / "migrations"
    older.mkdir()
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if path.name < "0314":
            shutil.copy(path, older / path.name)
    migrate(temp_database, older)
    with psycopg.connect(temp_database, autocommit=True) as conn:
        insert_targets(conn)
    migrate(temp_database)
    assert one(temp_database, "SELECT count(*) FROM incidents") == len(INC)
    assert one(temp_database, "SELECT count(*) FROM notify_rules") == 3


def test_scan_queries_use_indexes(db) -> None:
    plans = {}
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("SET enable_seqscan = off")
        for name, query in store.SCAN_PLANS.items():
            rows = conn.execute("EXPLAIN " + query).fetchall()
            plans[name] = "\n".join(r[0] for r in rows)
    assert "incidents_status_idx" in plans[store.AWAITING]
    assert "incidents_status_idx" in plans[store.HELD]
    assert "tickets_l3_created_idx" in plans[store.L3]
    assert "notify_events_due_idx" in plans["due"]


# API: 권한과 마스터 키

ROUTES = [
    ("get", "/api/notify/settings", None, "read"),
    ("get", "/api/notify/webhooks", None, "read"),
    ("get", "/api/notify/rules", None, "read"),
    ("get", "/api/notify/failures", None, "read"),
    ("put", "/api/notify/settings", {}, "update"),
    ("post", "/api/notify/webhooks", {"name": "a", "url": URL}, "update"),
    ("put", "/api/notify/webhooks/00000000-0000-4000-8000-000000000009", {"name": "a"}, "update"),
    ("delete", "/api/notify/webhooks/00000000-0000-4000-8000-000000000009", None, "update"),
    ("put", f"/api/notify/rules/{store.AWAITING}", {"enabled": False}, "update"),
]


def _call(client, method: str, path: str, body: Any):
    return getattr(client, method)(path, **({"json": body} if body is not None else {}))


@pytest.mark.parametrize(("method", "path", "body", "need"), ROUTES)
def test_every_route_checks_its_permission(db, method, path, body, need) -> None:
    nobody = make_client(make_user("analyst", frozenset()))
    assert _call(nobody, method, path, body).status_code == 403
    reader = make_client(make_user("analyst", frozenset({"notify.read"})))
    response = _call(reader, method, path, body)
    assert (response.status_code == 403) == (need == "update")
    writer = make_client(make_user("analyst", frozenset({"notify.read", "notify.update"})))
    assert _call(writer, method, path, body).status_code != 403


@pytest.mark.parametrize(("method", "path", "body", "need"), ROUTES)
def test_every_route_refuses_without_the_master_key(
    db, client, monkeypatch, method, path, body, need
) -> None:
    monkeypatch.delenv("NOTIFY_MASTER_KEY")
    response = _call(client, method, path, body)
    assert response.status_code == 503
    assert response.json() == {"error": "notify_master_key_missing"}


# API: 웹훅


def test_webhook_url_never_leaves_in_clear(db, client, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    created = client.post("/api/notify/webhooks", json={"name": "soc", "url": URL})
    assert created.status_code == 201
    item = created.json()
    assert item["name"] == "soc" and item["url_hint"] == URL[-4:]
    assert set(item) == {"id", "name", "url_hint", "created_at", "updated_at", "updated_by"}
    assert item["updated_by"] == "tester"
    renamed = client.put(f"/api/notify/webhooks/{item['id']}", json={"name": "soc-2"})
    assert renamed.json()["url_hint"] == URL[-4:]
    replaced = client.put(f"/api/notify/webhooks/{item['id']}", json={"name": "soc-2", "url": URL2})
    assert replaced.json()["url_hint"] == URL2[-4:]
    listed = client.get("/api/notify/webhooks")
    assert [x["id"] for x in listed.json()["items"]] == [item["id"]]
    dumps = created.text + renamed.text + replaced.text + listed.text + caplog.text
    dumps += one(db, "SELECT json_agg(c)::text FROM notify_changes c")
    dumps += one(db, "SELECT json_agg(w)::text FROM notify_webhooks w")
    for url in (URL, URL2):
        assert url not in dumps and url[:-4] not in dumps
    changes = q(db, "SELECT action, fields FROM notify_changes ORDER BY id")
    assert changes == [
        ("webhook_create", ["name", "url"]),
        ("webhook_update", ["name"]),
        ("webhook_update", ["url"]),
    ]


@pytest.mark.parametrize("url", WEBHOOKS["bad"])
def test_non_slack_webhook_is_not_stored(db, client, url) -> None:
    response = client.post("/api/notify/webhooks", json={"name": "x", "url": url})
    assert response.status_code == 422
    assert response.json() == {"error": "notify_url_not_allowed"}
    assert url not in response.text
    assert one(db, "SELECT count(*) FROM notify_webhooks") == 0


def test_webhook_names_are_unique_and_unknown_ids_404(db, client) -> None:
    client.post("/api/notify/webhooks", json={"name": "soc", "url": URL})
    taken = client.post("/api/notify/webhooks", json={"name": "soc", "url": URL2})
    assert (taken.status_code, taken.json()) == (409, {"error": "notify_name_taken"})
    missing = "/api/notify/webhooks/00000000-0000-4000-8000-000000000009"
    assert client.put(missing, json={"name": "x"}).status_code == 404
    assert client.delete(missing).status_code == 404
    assert client.delete("/api/notify/webhooks/not-a-uuid").status_code == 404


def test_a_webhook_in_use_cannot_be_deleted(db, client) -> None:
    webhook = client.post("/api/notify/webhooks", json={"name": "soc", "url": URL}).json()["id"]
    client.put(f"/api/notify/rules/{store.AWAITING}", json={"enabled": True, "webhook_id": webhook})
    client.put(f"/api/notify/rules/{store.L3}", json={"enabled": False, "webhook_id": webhook})
    worker(db, Slack()).poll(20)
    assert one(db, "SELECT count(*) FROM notify_events") == 2
    refused = client.delete(f"/api/notify/webhooks/{webhook}")
    assert (refused.status_code, refused.json()) == (
        409,
        {"error": "notify_webhook_in_use", "kinds": [store.AWAITING, store.L3]},
    )
    for kind in (store.AWAITING, store.L3):
        client.put(f"/api/notify/rules/{kind}", json={"enabled": False})
    assert client.delete(f"/api/notify/webhooks/{webhook}").status_code == 204
    assert one(db, "SELECT count(*) FROM notify_events") == 0  # 대기 행도 지워진다
    assert q(db, "SELECT action FROM notify_changes ORDER BY id")[-1] == ("webhook_delete",)


# API: 이벤트별 설정과 운영 값


def test_rules_default_off_and_save(db, client) -> None:
    webhook = client.post("/api/notify/webhooks", json={"name": "soc", "url": URL}).json()["id"]
    items = client.get("/api/notify/rules").json()["items"]
    assert [
        (i["kind"], i["enabled"], i["min_severity"], i["accepts_min_severity"]) for i in items
    ] == [
        (store.AWAITING, False, None, True),
        (store.HELD, False, None, True),
        (store.L3, False, None, False),
    ]
    saved = client.put(
        f"/api/notify/rules/{store.AWAITING}",
        json={"enabled": True, "min_severity": 3, "webhook_id": webhook},
    )
    assert saved.status_code == 200
    assert {k: saved.json()[k] for k in ("enabled", "min_severity", "webhook_id")} == {
        "enabled": True,
        "min_severity": 3,
        "webhook_id": webhook,
    }
    assert saved.json()["updated_by"] == "tester"
    assert q(db, "SELECT action, target, fields FROM notify_changes ORDER BY id")[-1] == (
        "rule_update",
        store.AWAITING,
        ["enabled", "min_severity", "webhook_id"],
    )


@pytest.mark.parametrize(
    ("kind", "body", "status", "error"),
    [
        (
            store.L3,
            {"enabled": False, "min_severity": 0},
            422,
            {"error": "notify_severity_not_supported"},
        ),
        (store.AWAITING, {"enabled": True}, 422, {"error": "notify_webhook_required"}),
        (
            store.AWAITING,
            {"enabled": False, "min_severity": 7},
            422,
            {"error": "invalid_body", "fields": ["min_severity"]},
        ),
        (
            store.AWAITING,
            {"enabled": True, "webhook_id": "00000000-0000-4000-8000-000000000009"},
            422,
            {"error": "notify_webhook_not_found"},
        ),
        ("l1_escalated", {"enabled": False}, 404, {"error": "not_found"}),
    ],
)
def test_bad_rules_are_refused(db, client, kind, body, status, error) -> None:
    response = client.put(f"/api/notify/rules/{kind}", json=body)
    assert (response.status_code, response.json()) == (status, error)
    assert one(db, "SELECT count(*) FROM notify_changes") == 0


def test_settings_bounds_through_the_api(db, client) -> None:
    current = client.get("/api/notify/settings").json()
    assert current == {
        "ui_base_url": None,
        "limits": [
            {"key": key, "value": default, "default": default, "min": low, "max": high}
            for key, (default, low, high) in store.LIMITS.items()
        ],
    }
    body = {"ui_base_url": None, **{x["key"]: x["value"] for x in current["limits"]}}
    ok = client.put(
        "/api/notify/settings",
        json={**body, "per_minute_limit": 60, "ui_base_url": "https://soc.example/"},
    )
    assert ok.status_code == 200
    limits = {x["key"]: x["value"] for x in ok.json()["limits"]}
    assert (limits["per_minute_limit"], ok.json()["ui_base_url"]) == (60, "https://soc.example")
    too_many = client.put("/api/notify/settings", json={**body, "per_minute_limit": 61})
    assert (too_many.status_code, too_many.json()) == (
        422,
        {"error": "notify_value_out_of_range", "fields": ["per_minute_limit"]},
    )
    creds = client.put(
        "/api/notify/settings", json={**body, "ui_base_url": "https://u:p@soc.example"}
    )
    assert (creds.status_code, creds.json()) == (422, {"error": "notify_url_not_allowed"})
    assert run(db, store.read_settings)["per_minute_limit"] == 60
    assert q(db, "SELECT action, fields FROM notify_changes ORDER BY id") == [
        ("settings_update", ["ui_base_url", "per_minute_limit"])
    ]


# 워커: 감지·중복·재확인


@pytest.mark.parametrize("key", list(store.LIMITS))
def test_api_refuses_integer_coercion_and_keeps_settings(db, client, key) -> None:
    original = run(db, store.read_settings)
    for value in INVALID_INTEGERS:
        response = client.put("/api/notify/settings", json={**original, key: value})
        assert (response.status_code, response.json()) == (
            422,
            {"error": "notify_value_out_of_range", "fields": [key]},
        )
    assert run(db, store.read_settings) == original
    assert one(db, "SELECT count(*) FROM notify_changes") == 0


def test_api_refuses_min_severity_coercion(db, client) -> None:
    for value in INVALID_INTEGERS:
        response = client.put(
            f"/api/notify/rules/{store.AWAITING}",
            json={"enabled": False, "min_severity": value},
        )
        assert (response.status_code, response.json()) == (
            422,
            {"error": "notify_value_out_of_range", "fields": ["min_severity"]},
        )
    assert one(db, "SELECT count(*) FROM notify_changes") == 0


@pytest.mark.parametrize("key", list(store.LIMITS))
def test_all_setting_boundaries_through_api(db, client, key) -> None:
    original = run(db, store.read_settings)
    _, low, high = store.LIMITS[key]
    for value in (low, high, low - 1, high + 1):
        body = {**original, key: value}
        if key == "retry_first_seconds":
            body["retry_max_seconds"] = 3600
        if key == "retry_max_seconds":
            body["retry_first_seconds"] = 1
        response = client.put("/api/notify/settings", json=body)
        if value in (low, high):
            assert response.status_code == 200
        else:
            assert (response.status_code, response.json()) == (
                422,
                {"error": "notify_value_out_of_range", "fields": [key]},
            )


def test_min_severity_integer_boundaries_keep_the_existing_contract(db, client) -> None:
    for value in (0, 6, -1, 7):
        response = client.put(
            f"/api/notify/rules/{store.AWAITING}",
            json={"enabled": False, "min_severity": value},
        )
        if value in (0, 6):
            assert response.status_code == 200
        else:
            assert (response.status_code, response.json()) == (
                422,
                {"error": "invalid_body", "fields": ["min_severity"]},
            )


@pytest.mark.parametrize("retry", [False, True])
def test_pending_event_uses_changed_webhook_without_duplicate_rows(db, client, retry) -> None:
    first = hook(db)
    second = hook(db, URL2, "other")
    enable(db, store.AWAITING, first, min_severity=5)
    slack = Slack(httpx.Response(500)) if retry else Slack()
    w = worker(db, slack)
    (subject,) = w.poll(20)
    event_id = one(db, "SELECT id FROM notify_events")
    if retry:
        w.handle(subject)
        due_now(db)
    response = client.put(
        f"/api/notify/rules/{store.AWAITING}",
        json={"enabled": True, "min_severity": 5, "webhook_id": second},
    )
    assert response.status_code == 200
    # poll에서 잡아 둔 ID도 B를 써야 하고, UNIQUE에 막혀 B 알림이 사라져서도 안 된다.
    w.handle(subject)
    cycle(w)
    assert [url for url, _ in slack.requests] == ([URL, URL2] if retry else [URL2])
    assert q(db, "SELECT id, webhook_id::text, status, attempts FROM notify_events") == [
        (event_id, second, "sent", 2 if retry else 1)
    ]
    # 이미 전송한 발생 키는 웹훅을 다시 바꾸어도 재전송하지 않는다.
    enable(db, store.AWAITING, first, min_severity=5)
    cycle(w)
    assert len(slack.requests) == (2 if retry else 1)


def test_pending_event_waits_for_rule_update_then_uses_new_webhook(db) -> None:
    first = hook(db)
    second = hook(db, URL2, "other")
    enable(db, store.AWAITING, first, min_severity=5)
    slack = Slack()
    w = worker(db, slack)
    (subject,) = w.poll(20)
    with psycopg.connect(db) as conn:
        conn.execute(
            "UPDATE notify_rules SET webhook_id = %s WHERE kind = %s",
            (second, store.AWAITING),
        )
        # 설정 저장 중에는 이전 웹훅으로 보내거나 행을 끝내지 않고 다음 poll로 미룬다.
        w.handle(subject)
        assert slack.requests == []
        assert one(db, "SELECT status FROM notify_events") == "pending"
    cycle(w)
    cycle(w)
    assert [url for url, _ in slack.requests] == [URL2]
    assert one(db, "SELECT count(*) FROM notify_events") == 1


def test_nothing_is_sent_while_all_kinds_are_off(db) -> None:
    hook(db)
    slack = Slack()
    assert cycle(worker(db, slack)) == []
    assert slack.requests == [] and one(db, "SELECT count(*) FROM notify_events") == 0


def test_only_enabled_kinds_at_or_above_the_floor_are_sent(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=3)
    settings(db, ui_base_url="https://soc.example")
    slack = Slack()
    cycle(worker(db, slack))
    assert len(slack.requests) == 1
    url, text = slack.requests[0]
    assert url == URL
    assert f"ID: {INC[0]}" in text and "심각도: 5" in text  # display_severity = assessed
    assert f"링크: https://soc.example/incidents/{INC[0]}" in text
    assert TARGETS["title"] not in text and TARGETS["summary"] not in text
    assert q(db, "SELECT target_id, occurrence, status FROM notify_events") == [
        (INC[0], "1", "sent")
    ]


def test_held_and_l3_kinds(db) -> None:
    webhook = hook(db)
    enable(db, store.HELD, webhook, min_severity=4)
    enable(db, store.L3, webhook)
    slack = Slack()
    cycle(worker(db, slack))
    events = q(db, "SELECT kind, target_id, occurrence, severity FROM notify_events ORDER BY kind")
    assert events == [
        (store.HELD, INC[2], str(HELD_AT), 4),
        (store.L3, TKT_L3, TKT_L3, None),
    ]
    held, l3 = sorted(slack.texts)
    assert "Incident 분석 보류" in held and "링크" not in held
    assert "L3 위협 확인" in l3 and "심각도" not in l3


def test_same_event_once_and_again_after_reanalysis(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    slack = Slack()
    w = worker(db, slack)
    cycle(w)
    cycle(w)
    assert len(slack.requests) == 1
    q(db, "UPDATE incidents SET analysis_round = 2, review_round = 1 WHERE id = %s", (INC[0],))
    cycle(w)
    cycle(w)
    assert len(slack.requests) == 2
    assert q(db, "SELECT occurrence FROM notify_events ORDER BY id") == [("1",), ("2",)]


def test_two_processes_send_each_event_once(db) -> None:
    enable(db, store.AWAITING, hook(db))
    enable(db, store.L3, hook(db, URL2, "other"))
    slack = Slack(delay=0.05)
    workers = [worker(db, slack), worker(db, slack)]
    barrier = threading.Barrier(2)

    def go(w: NotifyWorker) -> None:
        barrier.wait()
        for _ in range(3):
            cycle(w)

    threads = [threading.Thread(target=go, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(slack.texts) == sorted(set(slack.texts))
    assert len(slack.requests) == 3
    assert one(db, "SELECT count(*) FROM notify_events WHERE status = 'sent'") == 3


def test_handled_targets_are_rechecked_and_skipped(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    slack = Slack()
    w = worker(db, slack)
    (subject,) = w.poll(20)
    q(db, "UPDATE incidents SET status = 'confirmed' WHERE id = %s", (INC[0],))
    w.handle(subject)
    assert slack.requests == []
    assert one(db, "SELECT status FROM notify_events") == "skipped"


def test_rule_turned_off_before_sending_skips(db) -> None:
    webhook = hook(db)
    enable(db, store.AWAITING, webhook, min_severity=5)
    slack = Slack()
    w = worker(db, slack)
    (subject,) = w.poll(20)
    run(
        db,
        store.save_rule,
        USER_ID,
        store.AWAITING,
        enabled=False,
        min_severity=None,
        webhook_id=webhook,
    )
    w.handle(subject)
    assert slack.requests == [] and one(db, "SELECT status FROM notify_events") == "skipped"


def test_no_master_key_means_no_scan_and_no_send(db, monkeypatch) -> None:
    enable(db, store.AWAITING, hook(db))
    monkeypatch.delenv("NOTIFY_MASTER_KEY")
    slack = Slack()
    assert cycle(worker(db, slack)) == []
    assert slack.requests == [] and one(db, "SELECT count(*) FROM notify_events") == 0


# 워커: 전송 간격과 분당 한도


def test_gap_and_minute_limit_with_one_summary(db) -> None:
    q(db, "UPDATE incidents SET status = 'awaiting_review'")  # 5건
    enable(db, store.AWAITING, hook(db))
    settings(db, per_minute_limit=2, ui_base_url="https://soc.example")
    slack, sleeps = Slack(), Sleeps()
    w = worker(db, slack, sleeps)
    cycle(w)
    cycle(w)
    assert len(slack.requests) == 2  # 한도 2건만 개별로
    assert len(sleeps) == 1 and 0 < sleeps[0] <= 1  # 두 번째 전송 전 간격 1초
    statuses = q(db, "SELECT status, count(*) FROM notify_events GROUP BY 1 ORDER BY 1")
    assert statuses == [("sent", 2), ("summarized", 3)]
    assert one(db, "SELECT count(*) FROM notify_summaries") == 1
    # 윈도우가 끝나야 요약이 나간다
    q(db, "UPDATE notify_summaries SET window_start = window_start - interval '1 minute'")
    q(db, "UPDATE notify_summaries SET next_attempt_at = window_start + interval '1 minute'")
    q(db, "UPDATE notify_webhooks SET last_sent_at = now() - interval '1 minute'")
    cycle(w)
    cycle(w)
    assert len(slack.requests) == 3
    summary = slack.texts[-1]
    assert "알림 한도 초과 요약" in summary and "Incident 승인 대기 3건" in summary
    assert summary.endswith("링크: https://soc.example/incidents")
    assert one(db, "SELECT status FROM notify_summaries") == "sent"


# 워커: 재시도와 포기


def test_429_waits_for_retry_after_then_sends(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    slack = Slack(httpx.Response(429, headers={"Retry-After": "7"}))
    w = worker(db, slack)
    cycle(w)
    row = q(
        db,
        "SELECT status, attempts, last_error,"
        " extract(epoch FROM next_attempt_at - now())::int FROM notify_events",
    )[0]
    assert row[:3] == ("pending", 1, "http_429") and 5 <= row[3] <= 7
    cycle(w)
    assert len(slack.requests) == 1  # 아직 대기
    due_now(db)
    cycle(w)
    assert len(slack.requests) == 2
    assert q(db, "SELECT status, attempts FROM notify_events") == [("sent", 2)]


def test_5xx_and_network_errors_back_off(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    slack = Slack(httpx.Response(503), httpx.ConnectError("boom"))
    w = worker(db, slack)
    cycle(w)
    wait = one(db, "SELECT extract(epoch FROM next_attempt_at - now())::int FROM notify_events")
    assert 8 <= wait <= 10  # 첫 재시도 대기 10초
    due_now(db)
    cycle(w)
    row = q(
        db,
        "SELECT attempts, last_error, extract(epoch FROM next_attempt_at - now())::int"
        " FROM notify_events",
    )[0]
    assert row[:2] == (2, "ConnectError") and 18 <= row[2] <= 20
    due_now(db)
    cycle(w)
    assert one(db, "SELECT status FROM notify_events") == "sent"


@pytest.mark.parametrize("status", [404, 410])
def test_gone_webhooks_fail_at_once(db, client, status) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    slack = Slack(httpx.Response(status, text="secret response body"))
    cycle(worker(db, slack))
    assert q(db, "SELECT status, attempts, last_error FROM notify_events") == [
        ("failed", 1, f"http_{status}")
    ]
    failures = client.get("/api/notify/failures").json()
    assert failures["failed"] == 1 and failures["last_error"] == f"http_{status}"
    assert isinstance(failures["last_failed_at"], int)
    (by,) = failures["by_webhook"]
    assert (by["webhook_id"], by["failed"], by["last_error"]) == (
        one(db, "SELECT id::text FROM notify_webhooks"),
        1,
        f"http_{status}",
    )
    everything = q(db, "SELECT json_agg(e)::text FROM notify_events e")[0][0]
    assert "secret response body" not in everything


def test_max_attempts_then_failed_and_the_pipeline_is_not_blocked(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    settings(db, max_attempts=2)
    slack = Slack(httpx.Response(500), httpx.Response(500))
    w = worker(db, slack)
    cycle(w)
    due_now(db)
    cycle(w)
    due_now(db)
    cycle(w)
    assert len(slack.requests) == 2
    assert q(db, "SELECT status, attempts, last_error FROM notify_events") == [
        ("failed", 2, "http_500")
    ]
    # 알림 실패는 대상 상태를 바꾸지 않는다
    assert one(db, "SELECT status FROM incidents WHERE id = %s", (INC[0],)) == "awaiting_review"


def test_expired_notifications_fail_without_sending(db) -> None:
    enable(db, store.AWAITING, hook(db), min_severity=5)
    slack = Slack(httpx.Response(503))
    w = worker(db, slack)
    cycle(w)
    q(db, "UPDATE notify_events SET created_at = now() - interval '31 minutes'")
    due_now(db)
    cycle(w)
    assert len(slack.requests) == 1
    assert q(db, "SELECT status, last_error FROM notify_events") == [("failed", "expired")]
