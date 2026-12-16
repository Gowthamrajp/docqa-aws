"""The Data API client is checked against botocore's own model of the service: a wrong field name or type fails here."""

import json
from collections.abc import Iterator
from types import SimpleNamespace

import boto3
import pytest
from botocore.stub import Stubber

from app import db as db_module
from app.db import SCRIPT_RESUME_WAIT_SECONDS, DataApiDatabase, DatabaseStarting, PostgresDatabase, _to_psycopg, connect
from app.settings import Settings
from scripts.migrate import MIGRATIONS, migrate, statements

TARGET = {"resourceArn": "arn:aws:rds:ap-south-1:000000000000:cluster:test", "database": "docqa"}
TARGET["secretArn"] = "arn:aws:secretsmanager:ap-south-1:000000000000:secret:test"


@pytest.fixture
def api() -> Iterator[tuple[DataApiDatabase, Stubber]]:
    client = boto3.client("rds-data", region_name="ap-south-1", aws_access_key_id="x", aws_secret_access_key="x")
    with Stubber(client) as stub:
        yield DataApiDatabase(client, TARGET["resourceArn"], TARGET["secretArn"], TARGET["database"]), stub
        stub.assert_no_pending_responses()


def test_execute_sends_named_parameters_and_returns_rows(api: tuple[DataApiDatabase, Stubber]) -> None:
    database, stub = api
    parameters = [
        {"name": "text", "value": {"stringValue": "a"}},
        {"name": "n", "value": {"longValue": 3}},
        {"name": "flag", "value": {"booleanValue": True}},
        {"name": "gone", "value": {"isNull": True}},
    ]
    expected = {**TARGET, "sql": "SELECT :text", "parameters": parameters, "formatRecordsAs": "JSON"}
    stub.add_response("execute_statement", {"formattedRecords": json.dumps([{"text": "a"}])}, expected)
    assert database.execute("SELECT :text", {"text": "a", "n": 3, "flag": True, "gone": None}) == [{"text": "a"}]


def test_a_transaction_commits_and_its_statements_carry_the_id(api: tuple[DataApiDatabase, Stubber]) -> None:
    database, stub = api
    ids = {"resourceArn": TARGET["resourceArn"], "secretArn": TARGET["secretArn"], "transactionId": "t1"}
    stub.add_response("begin_transaction", {"transactionId": "t1"}, TARGET)
    inside = {**TARGET, "transactionId": "t1", "sql": "SELECT 1", "parameters": [], "formatRecordsAs": "JSON"}
    stub.add_response("execute_statement", {}, inside)
    stub.add_response("commit_transaction", {}, ids)
    with database.transaction() as tx:
        assert tx.execute("SELECT 1") == []


def test_a_transaction_rolls_back_when_the_block_fails(api: tuple[DataApiDatabase, Stubber]) -> None:
    database, stub = api
    stub.add_response("begin_transaction", {"transactionId": "t1"})
    stub.add_response("rollback_transaction", {})
    with pytest.raises(KeyError), database.transaction():
        raise KeyError("boom")


def test_many_rows_go_out_in_batches(api: tuple[DataApiDatabase, Stubber], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_module, "BATCH_ROWS", 2)
    database, stub = api
    for _ in range(3):
        stub.add_response("batch_execute_statement", {})
    database.execute_many("INSERT INTO t VALUES (:n)", [{"n": i} for i in range(5)])


def test_a_sleeping_database_is_retried(api: tuple[DataApiDatabase, Stubber], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db_module, "RESUME_POLL_SECONDS", 0)
    database, stub = api
    stub.add_client_error("execute_statement", service_error_code="DatabaseResumingException")
    stub.add_response("execute_statement", {"formattedRecords": '[{"one": 1}]'})
    assert database.execute("SELECT 1 AS one") == [{"one": 1}]


@pytest.mark.parametrize(("resume_wait", "calls"), [(15, 8), (SCRIPT_RESUME_WAIT_SECONDS, 46)])
def test_a_database_that_stays_asleep_gives_a_clear_error(
    monkeypatch: pytest.MonkeyPatch, resume_wait: float, calls: int
) -> None:
    """The API gives up in time to answer; migrate and ingest wait long enough for a database that slept for days."""
    now = 0.0

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr(db_module, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    settings = Settings(
        aws_region="ap-south-1", db_cluster_arn=TARGET["resourceArn"], db_secret_arn=TARGET["secretArn"]
    )
    database = connect(settings, resume_wait)
    with Stubber(database._client) as stub:
        for _ in range(calls + 1):
            stub.add_client_error("execute_statement", service_error_code="DatabaseResumingException")
        with pytest.raises(DatabaseStarting):
            database.execute("SELECT 1")
    assert resume_wait <= now < resume_wait + 2


def test_parameters_translate_for_psycopg_without_touching_casts() -> None:
    assert _to_psycopg("SELECT :sha256::text, 5 % 2") == "SELECT %(sha256)s::text, 5 %% 2"


def test_migrations_split_into_single_statements() -> None:
    found = statements((MIGRATIONS / "001_init.sql").read_text(encoding="utf-8"))
    assert [s.split("(")[0].split()[:2] for s in found] == [
        ["CREATE", "EXTENSION"],
        ["CREATE", "TABLE"],
        ["CREATE", "TABLE"],
        ["CREATE", "TABLE"],
        ["CREATE", "INDEX"],
        ["CREATE", "INDEX"],
    ]
    assert not any("--" in s for s in found)


def test_migrating_twice_changes_nothing(migrated: PostgresDatabase) -> None:
    assert migrate(migrated) == []
