"""One small database interface with two implementations, so the same SQL runs on AWS and on a laptop.

DataApiDatabase   Aurora PostgreSQL through the RDS Data API: HTTPS calls, so the Lambda needs no VPC or connections.
PostgresDatabase  an ordinary connection through psycopg, for local runs and tests.

SQL uses :name parameters (the Data API's style). Values are only ever passed as parameters, never put into the SQL.
"""

import json
import re
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Protocol

from app.settings import Settings

Value = str | int | float | bool | None
Params = dict[str, Value]
Row = dict[str, Any]

# Aurora scales to zero when idle, and calls fail while it wakes up. Wait a little, but leave time for the answer inside
# the API's 30-second limit; after that the caller gets a 503 and tries again.
RESUME_WAIT_SECONDS = 15
SCRIPT_RESUME_WAIT_SECONDS = 90  # migrate and ingest have no such limit, and after a day idle Aurora needs 30 or more
RESUME_POLL_SECONDS = 2
BATCH_ROWS = 50  # an embedding is ~12 KB as text, so this keeps a batch well under the Data API's request limit


class DatabaseStarting(RuntimeError):
    """Aurora is still waking up. The caller should try again shortly."""


class Database(Protocol):
    def execute(self, sql: str, params: Params | None = None) -> list[Row]: ...

    def execute_many(self, sql: str, rows: Sequence[Params]) -> None: ...

    def transaction(self) -> Any:
        """`with db.transaction() as tx:` commits at the end of the block and rolls back if it raises."""


class DataApiDatabase:
    def __init__(
        self,
        client: Any,
        cluster_arn: str,
        secret_arn: str,
        name: str,
        transaction_id: str | None = None,
        resume_wait: float = RESUME_WAIT_SECONDS,
    ):
        self._client = client
        self._resume_wait = resume_wait
        self._target = {"resourceArn": cluster_arn, "secretArn": secret_arn, "database": name}
        self._transaction = {"transactionId": transaction_id} if transaction_id else {}

    def execute(self, sql: str, params: Params | None = None) -> list[Row]:
        reply = self._call(
            self._client.execute_statement,
            **self._target,
            **self._transaction,
            sql=sql,
            parameters=_to_fields(params or {}),
            formatRecordsAs="JSON",
        )
        return json.loads(reply.get("formattedRecords") or "[]")

    def execute_many(self, sql: str, rows: Sequence[Params]) -> None:
        for start in range(0, len(rows), BATCH_ROWS):
            batch = [_to_fields(row) for row in rows[start : start + BATCH_ROWS]]
            self._call(
                self._client.batch_execute_statement, **self._target, **self._transaction, sql=sql, parameterSets=batch
            )

    @contextmanager
    def transaction(self) -> Iterator["DataApiDatabase"]:
        begun = self._call(self._client.begin_transaction, **self._target)
        ids = {"resourceArn": self._target["resourceArn"], "secretArn": self._target["secretArn"]}
        ids["transactionId"] = begun["transactionId"]
        try:
            yield DataApiDatabase(self._client, *self._target.values(), transaction_id=begun["transactionId"])
        except BaseException:
            self._client.rollback_transaction(**ids)
            raise
        self._client.commit_transaction(**ids)

    def _call(self, operation: Any, **request: Any) -> dict[str, Any]:
        """Only "the database is resuming" is retried: the statement never ran, so running it again is safe."""
        deadline = time.monotonic() + self._resume_wait
        while True:
            try:
                return operation(**request)
            except self._client.exceptions.DatabaseResumingException as error:
                if time.monotonic() >= deadline:
                    raise DatabaseStarting("the database is waking up") from error
                time.sleep(RESUME_POLL_SECONDS)


def _to_fields(params: Params) -> list[dict[str, Any]]:
    def field(value: Value) -> dict[str, Any]:
        if value is None:
            return {"isNull": True}
        if isinstance(value, bool):  # before int: True is an int in Python
            return {"booleanValue": value}
        if isinstance(value, int):
            return {"longValue": value}
        if isinstance(value, float):
            return {"doubleValue": value}
        return {"stringValue": value}

    return [{"name": name, "value": field(value)} for name, value in params.items()]


class PostgresDatabase:
    def __init__(self, connection: Any):
        self._connection = connection
        self._lock = threading.RLock()  # FastAPI answers requests on several threads, and they share this connection

    @classmethod
    def connect(cls, url: str) -> "PostgresDatabase":
        import psycopg  # a development dependency; the Lambda package doesn't have it
        from psycopg.rows import dict_row

        return cls(psycopg.connect(url, autocommit=True, row_factory=dict_row))

    def execute(self, sql: str, params: Params | None = None) -> list[Row]:
        with self._lock:
            cursor = self._connection.execute(_to_psycopg(sql), params or {})
            return cursor.fetchall() if cursor.description else []

    def execute_many(self, sql: str, rows: Sequence[Params]) -> None:
        with self._lock, self._connection.cursor() as cursor:
            cursor.executemany(_to_psycopg(sql), rows)

    @contextmanager
    def transaction(self) -> Iterator["PostgresDatabase"]:
        with self._lock, self._connection.transaction():
            yield self


def _to_psycopg(sql: str) -> str:
    """:name -> %(name)s, leaving ::casts alone."""
    return re.sub(r"(?<!:):([a-z_][a-z0-9_]*)", r"%(\1)s", sql.replace("%", "%%"))


def connect(settings: Settings, resume_wait: float = RESUME_WAIT_SECONDS) -> Database:
    if settings.database_url:
        return PostgresDatabase.connect(settings.database_url)
    if settings.db_cluster_arn and settings.db_secret_arn:
        import boto3

        return DataApiDatabase(
            boto3.client("rds-data", region_name=settings.aws_region),
            settings.db_cluster_arn,
            settings.db_secret_arn,
            settings.db_name,
            resume_wait=resume_wait,
        )
    raise RuntimeError("No database configured: set DATABASE_URL, or DB_CLUSTER_ARN and DB_SECRET_ARN")
