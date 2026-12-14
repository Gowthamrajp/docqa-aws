from fastapi.testclient import TestClient

from app import __version__
from app.handler import handler
from app.main import app

client = TestClient(app)


def test_health_ok():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "stage": "local", "version": __version__}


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
    resp = handler(http_api_event("/health"), None)
    assert resp["statusCode"] == 200
    assert '"status":"ok"' in resp["body"]
