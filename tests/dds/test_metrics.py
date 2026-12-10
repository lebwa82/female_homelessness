"""Execute documented DDS queries on hand-counted, synthetic PostgreSQL data."""

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import pytest
import pytest_asyncio

from analytics.dds.catalog import schema_sql

DDS = Path(__file__).resolve().parents[2] / "analytics" / "dds"
FIXTURE = Path(__file__).with_name("metric_fixture.sql")


def named_queries(path):
    """Named sections contain complete SQL, not a semicolon-based SQL parser."""
    parts = re.split(r"^-- name: ([a-z_]+)\s*$", path.read_text(),
                     flags=re.MULTILINE)
    assert len(parts) > 1, "examples.sql must expose named calculation examples"
    names = parts[1::2]
    assert len(names) == len(set(names)), "Duplicate SQL example identifier"
    return dict(zip(names, parts[2::2], strict=True))


def example_queries():
    return named_queries(DDS / "examples.sql")


@pytest_asyncio.fixture
async def metric_database(database):
    await database.execute(schema_sql())
    await database.execute(FIXTURE.read_text())
    await database.execute("SET TIME ZONE 'UTC'")
    return database


@pytest_asyncio.fixture
async def evaluation_database(metric_database):
    await metric_database.execute(Path(__file__).with_name("evaluation_fixture.sql").read_text())
    return metric_database


CALCULATION_CASES = [
    ("consultation_requests_created", [
        {"account_id": 1, "day_moscow": date(2026, 11, 1), "consultation_requests_created": 2},
        {"account_id": 1, "day_moscow": date(2026, 11, 2), "consultation_requests_created": 1},
        {"account_id": 2, "day_moscow": date(2026, 11, 2), "consultation_requests_created": 1},
    ]),
    ("consultation_requests_completed", [
        {"account_id": 1, "day_moscow": date(2026, 11, 2), "consultation_requests_completed": 2},
        {"account_id": 1, "day_moscow": date(2026, 11, 3), "consultation_requests_completed": 1},
        {"account_id": 2, "day_moscow": date(2026, 11, 2), "consultation_requests_completed": 1},
    ]),
    ("certificate_records_by_status", [
        {"account_id": 1, "record_kind": "certificate", "status": "delivered",
         "certificate_records": 2},
        {"account_id": 1, "record_kind": "certificate", "status": None,
         "certificate_records": 1},
        {"account_id": 1, "record_kind": "historical_issuance", "status": "accepted",
         "certificate_records": 1},
        {"account_id": 1, "record_kind": "historical_issuance", "status": None,
         "certificate_records": 1},
        {"account_id": 1, "record_kind": None, "status": "delivered",
         "certificate_records": 1},
        {"account_id": 2, "record_kind": "certificate", "status": "delivered",
         "certificate_records": 1},
    ]),
    ("certificate_request_queue_rows", [
        {"account_id": 1, "status": "waiting", "certificate_request_queue_rows": 1},
        {"account_id": 1, "status": None, "certificate_request_queue_rows": 1},
        {"account_id": 2, "status": "waiting", "certificate_request_queue_rows": 1},
    ]),
    ("csat_mean_rating", [
        {"account_id": 1, "day_moscow": date(2026, 11, 1),
         "csat_mean_rating": Decimal(4), "csat_rated_responses": 1},
        {"account_id": 1, "day_moscow": date(2026, 11, 2),
         "csat_mean_rating": Decimal(3), "csat_rated_responses": 2},
        {"account_id": 2, "day_moscow": date(2026, 11, 2),
         "csat_mean_rating": Decimal(5), "csat_rated_responses": 1},
    ]),
    ("messages_and_requests_by_conversation", [
        {"account_id": 1, "conversation_key": UUID(int=1), "messages": 2,
         "consultation_requests": 2},
        {"account_id": 1, "conversation_key": UUID(int=2), "messages": 0,
         "consultation_requests": 3},
        {"account_id": 1, "conversation_key": UUID(int=3), "messages": 0,
         "consultation_requests": 0},
        {"account_id": 2, "conversation_key": UUID(int=4), "messages": 1,
         "consultation_requests": 1},
    ]),
    ("conversations_with_approved_label", [
        {"account_id": 1, "conversations_with_approved_label": 1},
        {"account_id": 2, "conversations_with_approved_label": 1},
    ]),
    ("consultation_date_coverage", [
        {"account_id": 1, "all_active_scoped_requests": 5, "known_requested_at": 3,
         "missing_requested_at": 2, "completed_missing_date": 1},
        {"account_id": 2, "all_active_scoped_requests": 1, "known_requested_at": 1,
         "missing_requested_at": 0, "completed_missing_date": 0},
    ]),
    ("followup_sent_date_coverage", [
        {"account_id": 1, "active_sent_or_answered_followups": 3, "known_sent_at": 2,
         "missing_sent_at": 1},
        {"account_id": 2, "active_sent_or_answered_followups": 1, "known_sent_at": 0,
         "missing_sent_at": 1},
    ]),
    ("actual_help", [{"actual_help": None, "availability": "неизвестно"}]),
]


def assert_rows(rows, expected):
    # Two coverage examples have no ORDER BY; comparison must not depend on scan order.
    def row_key(row):
        return repr(sorted(row.items()))

    assert sorted(map(dict, rows), key=row_key) == sorted(expected, key=row_key)


@pytest.mark.parametrize(("query_id", "expected"), CALCULATION_CASES)
async def test_documented_calculations(metric_database, query_id, expected):
    assert_rows(await metric_database.fetch(example_queries()[query_id]), expected)


@pytest.mark.parametrize(("query_id", "expected"), CALCULATION_CASES[:5])
async def test_sql_metric_definitions_calculate_the_same_contract(metric_database, query_id, expected):
    # Execute the versioned SQL expressions themselves, not copied filters from examples.sql.
    metric = json.loads((DDS / "metrics.json").read_text())["metrics"][query_id]
    dimensions = [
        f"({metric['date']} AT TIME ZONE '{metric['timezone']}')::date AS day_moscow"
        if name == "day_moscow" else name
        for name in metric["group_by"]
    ]
    alias = "certificate_records" if query_id == "certificate_records_by_status" else query_id
    selections = [*dimensions, f"{metric['formula']} AS {alias}"]
    if query_id == "csat_mean_rating":
        selections.append("count(*) AS csat_rated_responses")
    query = (f"SELECT {', '.join(selections)} FROM dds.{metric['table']} "
             f"WHERE {metric['filter']} GROUP BY {', '.join(metric['group_by'])}")
    assert_rows(await metric_database.fetch(query), expected)


@pytest.mark.parametrize("query_id", [
    "consultation_requests_created", "consultation_requests_completed", "csat_mean_rating",
])
async def test_moscow_day_is_independent_of_session_timezone(metric_database, query_id):
    query = example_queries()[query_id]
    utc = await metric_database.fetch(query)
    await metric_database.execute("SET TIME ZONE 'America/Los_Angeles'")
    assert await metric_database.fetch(query) == utc


async def test_empty_dds_does_not_invent_zero_days_or_confirm_help(database):
    await database.execute(schema_sql())
    for query_id, query in example_queries().items():
        rows = await database.fetch(query)
        if query_id == "actual_help":
            assert list(map(dict, rows)) == [{"actual_help": None, "availability": "неизвестно"}]
        else:
            assert rows == [], query_id


def test_evaluation_references_executable_examples_and_available_metrics():
    dataset = json.loads((DDS / "evaluation_questions.json").read_text())
    metrics = json.loads((DDS / "metrics.json").read_text())["metrics"]
    reference_queries = named_queries(DDS / "evaluation_queries.sql")
    queries = {**example_queries(), **reference_queries}
    assert dataset["usage"] == "held_out_evaluation_only"
    cases = dataset["cases"]
    assert len({case["id"] for case in cases}) == len(cases)
    assert {case["expected"]["metric"] for case in cases} >= set(metrics)
    assert {case["expected"]["query_id"] for case in EVALUATION_CASES} == set(reference_queries)
    for paths in dataset["fixtures"].values():
        assert paths and all((DDS.parents[1] / path).is_file() for path in paths)
    for case in cases:
        expected = case["expected"]
        assert expected["required"], case["id"]
        metric = expected["metric"]
        if metric is not None:
            assert metric in metrics, case["id"]
        action = expected["action"]
        assert action in {"query", "clarify", "unavailable", "refuse"}, case["id"]
        if action == "query":
            assert expected["query_id"] in queries, case["id"]
            assert expected["fixture"] in dataset["fixtures"], case["id"]
            if metric is not None:
                assert metrics[metric]["available"], case["id"]
        else:
            assert expected["query_id"] is None, case["id"]
        if action == "clarify":
            assert expected["clarification"], case["id"]
        if metric is not None and not metrics[metric]["available"]:
            assert action == "unavailable", case["id"]


EVALUATION_CASES = [
    case for case in json.loads(
        (DDS / "evaluation_questions.json").read_text(), parse_float=Decimal
    )["cases"] if case["expected"].get("fixture") == "evaluation_v1"
]


@pytest.mark.parametrize("case", EVALUATION_CASES, ids=lambda case: case["id"])
async def test_ad_hoc_evaluation_reference_results(evaluation_database, case):
    query = named_queries(DDS / "evaluation_queries.sql")[case["expected"]["query_id"]]
    assert_rows(await evaluation_database.fetch(query, 1), case["expected"]["rows"])


@pytest.mark.parametrize("case", EVALUATION_CASES, ids=lambda case: case["id"])
async def test_empty_evaluation_has_no_invented_mean_or_conversion(database, case):
    await database.execute(schema_sql())
    query = named_queries(DDS / "evaluation_queries.sql")[case["expected"]["query_id"]]
    assert_rows(await database.fetch(query, 1), case["expected"]["empty_rows"])
