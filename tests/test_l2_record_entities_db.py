"""L2 분석 저장이 인용 근거의 레코드 엔티티를 Incident 엔티티에 합친다(#486, D-111)."""

import json
from pathlib import Path
from typing import Any

import psycopg
import pytest
from psycopg.types.json import Jsonb
from test_l2_branch_db import (
    _sources,
    analysis_outputs,
    insert,
    load_sample,
    prepare_analyzing_incident,
    prepare_graph_candidate,
)

from soc.db.migrate import migrate
from soc.l2.analyze import store
from soc.l2.branch import build_branch
from soc.l2.branch.graph import read_graph

pytestmark = pytest.mark.db

SAMPLE = json.loads(
    (Path(__file__).parent / "fixtures" / "l2" / "record_entities.json").read_text("utf-8")
)
ALERT_ID = "alt_01a19f93-1150-7000-8000-000000000101"


@pytest.fixture
def l2_database(temp_database: str) -> tuple[str, dict[str, Any]]:
    """test_l2_branch_db의 l2 샘플(branch.json)이 든 격리 DB."""
    migrate(temp_database)
    sample = load_sample()
    with psycopg.connect(temp_database) as conn:
        for table in (
            "raw_records",
            "alerts",
            "events",
            "hunts",
            "tickets",
            "agent_logs",
            "incidents",
        ):
            for data in sample[table]:
                insert(conn, table, data)
    return temp_database, sample


def save(database_url: str, sample: dict[str, Any], model_entities: list[dict[str, Any]]) -> Any:
    incident_id = prepare_analyzing_incident(database_url, sample)
    findings, analysis = analysis_outputs(sample)
    findings = {**findings, "entities": model_entities}
    with psycopg.connect(database_url) as conn:
        (ticket_ids,) = conn.execute(
            "SELECT ticket_ids FROM incidents WHERE id = %s", (incident_id,)
        ).fetchone()
        result = store.save_success(
            conn,
            incident_id,
            expected_round=0,
            expected_ticket_ids=ticket_ids,
            findings=findings,
            analysis=analysis,
            attack_names={"T1059.001": "PowerShell"},
            asset_lookup_failed=False,
            now_ms=sample["now"],
        )
        assert result.saved
        return conn.execute(
            "SELECT entities, details FROM incidents WHERE id = %s", (incident_id,)
        ).fetchone()


def set_entities(database_url: str, table: str, row_id: str, entities: list[Any]) -> None:
    with psycopg.connect(database_url) as conn:
        conn.execute(
            f"UPDATE {table} SET entities = %s WHERE id = %s",  # 테이블 이름은 상수다
            (Jsonb(entities), row_id),
        )


def test_record_entities_are_merged_between_existing_and_model_entities(
    l2_database: tuple[str, dict[str, Any]],
) -> None:
    database_url, sample = l2_database
    existing = sample["incidents"][0]["entities"]

    entities, details = save(database_url, sample, SAMPLE["model_entities"])

    # 기존 → 레코드(인용 순서) → 모델. 같은 키는 먼저 들어온 role을 유지한다.
    # 레코드의 Shared-Proxy·2001:db8::1은 기존 Incident에 있어 그대로이고,
    # 모델의 192.0.2.7(dst)·BEACON.example(src)은 레코드와 같은 키라 레코드의 role이 남는다
    assert entities == [
        *existing,
        {"type": "ip", "value": "192.0.2.7", "role": "src"},
        {"type": "domain", "value": "beacon.example", "role": "target"},
        {"type": "url", "value": "https://model-only.example/path", "role": "target"},
    ]
    assert details["model_only_entities"] == [
        {"type": "url", "value": "https://model-only.example/path", "role": "target"}
    ]
    assert details["missing_evidence_rows"] == 1
    assert details["record_entities_omitted"] == 0


def test_model_entities_are_kept_when_cited_records_have_no_entities(
    l2_database: tuple[str, dict[str, Any]],
) -> None:
    database_url, sample = l2_database
    for event in sample["events"]:
        set_entities(database_url, "events", event["id"], [])
    set_entities(database_url, "alerts", ALERT_ID, [])
    model = [item["entity"] for item in SAMPLE["model_entities"]]

    entities, details = save(database_url, sample, SAMPLE["model_entities"])

    assert entities == [*sample["incidents"][0]["entities"], *model]
    assert details["model_only_entities"] == model
    assert details["missing_evidence_rows"] == 1
    assert details["record_entities_omitted"] == 0


def test_record_entities_over_the_cap_are_counted_and_others_are_not_cut(
    l2_database: tuple[str, dict[str, Any]],
) -> None:
    database_url, sample = l2_database
    many = [
        {"type": "ip", "value": f"198.51.100.{i}", "role": "src"}
        for i in range(store.RECORD_ENTITY_CAP + 10)
    ]
    set_entities(database_url, "alerts", ALERT_ID, many)
    beyond = many[-1]
    model_entities = [
        {"entity": {**beyond, "role": "dst"}, "evidence_ids": [ALERT_ID]},
        *SAMPLE["model_entities"][2:],
    ]
    existing = sample["incidents"][0]["entities"]

    entities, details = save(database_url, sample, model_entities)

    # 레코드에서는 인용 순서로 상한까지만 더한다. 기존 Incident·모델 엔티티는 자르지 않는다
    assert entities == [
        *existing,
        *many[: store.RECORD_ENTITY_CAP],
        {**beyond, "role": "dst"},
        model_entities[1]["entity"],
    ]
    assert details["record_entities_omitted"] == 10
    assert details["model_only_entities"] == [model_entities[1]["entity"]]


def test_more_incident_entities_do_not_change_candidate_matching_or_attacker_side(
    l2_database: tuple[str, dict[str, Any]],
) -> None:
    """후보 매칭 SQL과 공격자 측 판정(D-103·D-108)은 알럿·Hunt 엔티티만 읽는다."""
    database_url, sample = l2_database
    target_id = prepare_graph_candidate(database_url, sample)
    current_id = sample["tickets"][1]["id"]

    def matching() -> list[tuple[Any, ...]]:
        with psycopg.connect(database_url) as conn:
            graph = read_graph(
                conn, current_id, _sources(build_branch(conn, current_id)), max_candidates=5
            )
        return [
            (item.incident_id, item.paths, item.target_hosts, item.matched_entities)
            for item in graph.candidates
        ]

    before = matching()
    assert before  # 비교할 후보가 있어야 확인이 된다
    added = [
        *sample["hunts"][0]["entities"],
        {"type": "ip", "value": "203.0.113.200", "role": "src"},
        {"type": "ip", "value": "10.0.0.5", "role": "dst"},
        {"type": "host", "value": "extra-dest.example", "role": "dst"},
    ]
    with psycopg.connect(database_url) as conn:
        conn.execute(
            "UPDATE incidents SET entities = entities || %s WHERE id = %s",
            (Jsonb(added), target_id),
        )

    assert matching() == before


def test_l2_and_l3_read_records_with_the_same_function() -> None:
    from soc.evidence.records import record_entities
    from soc.l3.hunt import store as l3_store

    assert l3_store.record_entities is record_entities
