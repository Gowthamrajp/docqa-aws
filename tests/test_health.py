import asyncio

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app import main as main_module
from app.db import DatabaseStarting
from app.handler import handler
from app.main import app

client = TestClient(app)


def test_health_ok():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "stage": "local", "version": __version__}


def test_health_never_touches_the_database(monkeypatch: pytest.MonkeyPatch):
    """It's open to everyone, and each database call would wake Aurora up and cost money."""

    def fail() -> None:
        raise AssertionError("/health reached for the database")

    monkeypatch.setattr(main_module, "get_service", fail)
    assert client.get("/health?db=true").status_code == 200


@pytest.mark.parametrize(
    ("error", "status", "database"),
    [
        (None, "ok", "ok"),
        (DatabaseStarting("waking"), "ok", "starting"),
        (RuntimeError("password=hunter2"), "degraded", "unavailable"),
    ],
)
def test_the_database_check_reports_what_it_found(monkeypatch: pytest.MonkeyPatch, error, status, database):
    class Db:
        db = property(lambda self: self)

        def execute(self, sql: str) -> list:
            if error:
                raise error
            return [{"one": 1}]

    monkeypatch.setattr(main_module, "get_service", Db)
    reply = client.get("/health/db")
    assert reply.json() == {"status": status, "stage": "local", "version": __version__, "database": database}
    assert "hunter2" not in reply.text


def test_the_page_is_only_there_on_this_machine(monkeypatch: pytest.MonkeyPatch):
    assert "Ask the documents" in client.get("/").text
    monkeypatch.setenv("STAGE", "prod")
    main_module.get_settings.cache_clear()
    try:
        assert TestClient(main_module.create_app()).get("/").status_code == 404
    finally:
        main_module.get_settings.cache_clear()


def test_unknown_route_is_404():
    assert client.get("/nope").status_code == 404


def http_api_event(path: str) -> dict:
    """A minimal API Gateway HTTP API (payload v2.0) event, as Lambda receives it."""
    return {
        "version": "2.0",
        "routeKey": f"GET {path}",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "example.execute-api.us-east-1.amazonaws.com"},
        "requestContext": {
            "accountId": "123456789012",
            "apiId": "example",
            "domainName": "example.execute-api.us-east-1.amazonaws.com",
            "http": {
                "method": "GET",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "pytest",
            },
            "requestId": "test",
            "routeKey": f"GET {path}",
            "stage": "$default",
            "time": "14/Dec/2026:00:00:00 +0000",
            "timeEpoch": 0,
        },
        "isBase64Encoded": False,
    }


def test_lambda_handler_serves_health():
    """The same app answers through Mangum, the way API Gateway calls the Lambda."""
    # Lambda starts a fresh process. Here, an earlier test may have used asyncio.run, which leaves no event loop behind.
    asyncio.set_event_loop(asyncio.new_event_loop())
    resp = handler(http_api_event("/health"), None)
    assert resp["statusCode"] == 200
    assert '"status":"ok"' in resp["body"]
