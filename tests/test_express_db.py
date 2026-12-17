"""scripts/express_db.py, checked without AWS: the calls against a stub, the login on a real PostgreSQL."""

from collections.abc import Iterator
from pathlib import Path

import boto3
import psycopg
import pytest
from botocore.stub import Stubber

from app.settings import Settings
from scripts import express_db
from scripts.local_db import throwaway

NAME = "docqa-dev-express"
ARN = f"arn:aws:rds:ap-southeast-2:000000000000:cluster:{NAME}"
MEMBERS = {"Filters": [{"Name": "db-cluster-id", "Values": [NAME]}]}


@pytest.fixture
def rds() -> Iterator[tuple[object, Stubber]]:
    client = boto3.client("rds", "ap-southeast-2", aws_access_key_id="x", aws_secret_access_key="x")
    with Stubber(client) as stub:
        yield client, stub


def ready(stub: Stubber, data_api: bool) -> None:
    cluster = {"DBClusterIdentifier": NAME, "DBClusterArn": ARN, "Status": "available", "HttpEndpointEnabled": data_api}
    stub.add_response("describe_db_clusters", {"DBClusters": [cluster]}, {"DBClusterIdentifier": NAME})
    stub.add_response("describe_db_instances", {"DBInstances": [{"DBInstanceStatus": "available"}]}, MEMBERS)


def test_a_cluster_that_is_already_there_is_kept_and_gets_the_data_api(rds) -> None:
    client, stub = rds
    stub.add_client_error("create_db_cluster", "DBClusterAlreadyExistsFault")
    ready(stub, data_api=False)
    stub.add_response("enable_http_endpoint", {}, {"ResourceArn": ARN})
    ready(stub, data_api=True)
    assert express_db.create(client, "dev")["HttpEndpointEnabled"]
    stub.assert_no_pending_responses()


def test_the_apps_login_owns_its_own_database_and_is_not_the_admin(tmp_path: Path) -> None:
    with throwaway(tmp_path) as url:

        def connect(database: str, **login: str) -> psycopg.Connection:
            return psycopg.connect(url, dbname=database, autocommit=True, **login)

        with connect("postgres") as admin:
            for password in ("first-password", "second-password"):  # a second run only changes the password
                express_db.add_login(admin, lambda: connect(Settings.db_name), "docqa_app", password)
            role = admin.execute(
                "SELECT rolsuper, rolcreatedb, rolcreaterole, rolcanlogin FROM pg_roles WHERE rolname = 'docqa_app'"
            ).fetchone()
        assert role == (False, False, False, True)
        with connect(Settings.db_name) as docqa:
            docqa.execute("SET ROLE docqa_app")
            docqa.execute("CREATE TABLE mine (v vector(3))")  # owns the database, and the extension is there
