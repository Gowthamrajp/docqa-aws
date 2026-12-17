"""The public demo is for India only, because of the terms of Google's free API."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mangum import Mangum

from app import main
from app.country import FILE, in_india
from app.settings import Settings
from scripts.india_ranges import india

INDIA, GERMANY = "49.205.0.1", "91.0.0.1"


@pytest.mark.parametrize(
    "address",
    [INDIA, "1.6.0.0", "1.7.255.255", "117.192.0.1", "157.32.0.1"],  # the edges of a range, BSNL, Jio
)
def test_indian_addresses_are_let_in(address: str) -> None:
    assert in_india(address)


@pytest.mark.parametrize(
    "address",
    [GERMANY, "1.5.255.255", "1.8.0.0", "8.8.8.8", "0.0.0.0", "255.255.255.255", "127.0.0.1", "2405:201::1", "", "x"],
)
def test_others_and_nonsense_are_not(address: str) -> None:
    assert not in_india(address)


def test_the_list_is_whole_and_in_order() -> None:
    lines = FILE.read_text(encoding="ascii").splitlines()
    assert lines[0].startswith("# IPv4 addresses registered in India")
    assert len(lines) > 5000


def test_only_ipv4_addresses_that_india_really_has_are_taken_from_the_report() -> None:
    report = """2|apnic|20261217|5|19830613|20261216|+1000
apnic|*|ipv4|*|58546|summary
apnic|IN|ipv4|1.6.0.0|131072|20110331|allocated
apnic|IN|ipv4|1.8.0.0|768|20110331|assigned
apnic|IN|ipv4|9.9.9.0|256||available
apnic|IN|asn|4755|1|20020801|allocated
apnic|CN|ipv4|1.0.1.0|256|20110414|allocated"""
    assert [str(n) for n in india(report)] == ["1.6.0.0/15", "1.8.0.0/23", "1.8.2.0/24"]


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    monkeypatch.setattr(main, "get_settings", lambda: Settings(stage="dev", models="gemini", public_page=True))
    app = main.create_app()

    def untouched() -> None:
        raise AssertionError("a visitor from elsewhere must not wake the database")

    app.dependency_overrides[main.get_service] = untouched
    return app


def test_a_visitor_from_elsewhere_gets_neither_the_page_nor_an_answer(demo) -> None:  # noqa: ANN001
    abroad = TestClient(demo, client=(GERMANY, 1))
    for reply in (abroad.get("/"), abroad.post("/ask", json={"question": "Is it covered?"})):
        assert reply.status_code == 403
        assert "in India only" in reply.json()["detail"]
    assert TestClient(demo, client=(INDIA, 1)).get("/").status_code == 200


@pytest.mark.parametrize(("address", "status"), [(INDIA, 200), (GERMANY, 403)])
def test_on_aws_the_address_comes_from_api_gateway_and_a_header_cannot_change_it(
    demo, address: str, status: int
) -> None:  # noqa: ANN001
    event = {
        "version": "2.0",
        "routeKey": "GET /",
        "rawPath": "/",
        "rawQueryString": "",
        "headers": {"host": "x", "x-forwarded-for": INDIA, "forwarded": f"for={INDIA}", "x-real-ip": INDIA},
        "requestContext": {"stage": "$default", "http": {"method": "GET", "path": "/", "sourceIp": address}},
        "isBase64Encoded": False,
    }
    reply = Mangum(demo, lifespan="off")(event, None)
    assert reply["statusCode"] == status, json.dumps(reply)[:300]


def test_at_home_nobody_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "get_settings", lambda: Settings(models="offline"))
    assert TestClient(main.create_app()).get("/").status_code == 200


def test_the_list_goes_into_the_lambda_package() -> None:
    assert FILE.parent == Path(main.__file__).parent  # scripts/build_lambda.py copies that folder whole
