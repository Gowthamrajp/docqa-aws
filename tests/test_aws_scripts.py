"""The two commands that talk to the deployed stack, checked without AWS."""

import json
import subprocess
import sys
from collections.abc import Iterator
from types import SimpleNamespace

import boto3
import pytest
from botocore.credentials import Credentials
from botocore.stub import Stubber

from scripts import ask, aws_env

URL = "https://abc123.execute-api.ap-south-1.amazonaws.com/ask"
CREDENTIALS = Credentials("AKIDEXAMPLE", "not-a-real-secret", "session-token")
OUTPUTS = {
    "ApiUrl": "https://abc123.execute-api.ap-south-1.amazonaws.com/",
    "DbClusterArn": "arn:aws:rds:ap-south-1:000000000000:cluster:docqa",
    "DbSecretArn": "arn:aws:secretsmanager:ap-south-1:000000000000:secret:rds!cluster-1",
    "DocumentsBucket": "docqa-dev-documents",
    "GuardrailId": "gr1234567890",
    "GuardrailVersion": "1",
}


@pytest.fixture
def cloudformation() -> Iterator[tuple[object, Stubber]]:
    client = boto3.client("cloudformation", "ap-south-1", aws_access_key_id="x", aws_secret_access_key="x")
    with Stubber(client) as stub:
        yield client, stub


def stack(outputs: dict[str, str]) -> dict:
    listed = [{"OutputKey": k, "OutputValue": v} for k, v in outputs.items()]
    return {
        "Stacks": [
            {
                "StackName": "docqa-dev",
                "CreationTime": "2026-12-16T00:00:00Z",
                "StackStatus": "CREATE_COMPLETE",
                "Outputs": listed,
            }
        ]
    }


def test_the_terminal_is_pointed_at_aws_and_away_from_the_local_database(cloudformation) -> None:
    client, stub = cloudformation
    stub.add_response("describe_stacks", stack(OUTPUTS), {"StackName": "docqa-dev"})
    lines = aws_env.lines(client, "dev")
    assert '$env:DATABASE_URL = ""' in lines
    assert '$env:MODELS = ""' in lines
    assert '$env:AWS_REGION = "ap-south-1"' in lines
    assert f'$env:DB_SECRET_ARN = "{OUTPUTS["DbSecretArn"]}"' in lines


def test_the_public_demo_is_filled_with_geminis_vectors_and_not_with_titans(cloudformation) -> None:
    client, stub = cloudformation
    stub.add_response("describe_stacks", stack({**OUTPUTS, "Models": "gemini"}), {"StackName": "docqa-dev"})
    models = [line for line in aws_env.lines(client, "dev") if "MODELS" in line]
    assert models[-1] == '$env:MODELS = "gemini"'  # the last one counts


def test_an_older_stack_without_the_database_says_so(cloudformation) -> None:
    client, stub = cloudformation
    stub.add_response("describe_stacks", stack({"ApiUrl": OUTPUTS["ApiUrl"]}))
    with pytest.raises(SystemExit, match="DbClusterArn, DbSecretArn, DocumentsBucket"):
        aws_env.lines(client, "dev")


@pytest.mark.skipif(sys.platform != "win32", reason="the printed lines are PowerShell")
def test_powershell_accepts_the_lines(cloudformation) -> None:
    """A secret made by RDS has a "!" in its name, and ARNs are full of colons, so run the lines for real."""
    client, stub = cloudformation
    stub.add_response("describe_stacks", stack(OUTPUTS))
    script = "\n".join(['$env:DATABASE_URL = "old"', *aws_env.lines(client, "dev")])
    script += "\nConvertTo-Json @($env:DB_SECRET_ARN, $env:API_URL, [string]::IsNullOrEmpty($env:DATABASE_URL))"
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, check=True)
    assert json.loads(done.stdout) == [OUTPUTS["DbSecretArn"], OUTPUTS["ApiUrl"], True]


def test_a_request_is_signed_for_the_api_in_its_own_region() -> None:
    request = ask.signed(CREDENTIALS, "POST", URL, {"question": "What is covered?"})
    header = request.headers["Authorization"]
    header = header.decode() if isinstance(header, bytes) else header
    assert "/ap-south-1/execute-api/aws4_request" in header
    assert "not-a-real-secret" not in header
    assert json.loads(request.body) == {"question": "What is covered?"}


def replies(*items: tuple[int, dict, str]):
    queue = [SimpleNamespace(status_code=s, headers=h, text=t) for s, h, t in items]
    sent = []

    def send(request: object) -> object:
        sent.append(request)
        return queue.pop(0)

    return send, sent


def test_a_database_that_is_waking_up_is_waited_for(monkeypatch: pytest.MonkeyPatch) -> None:
    waits: list[int] = []
    monkeypatch.setattr(ask.time, "sleep", waits.append)
    send, sent = replies((503, {"retry-after": "10"}, "{}"), (503, {}, "{}"), (200, {}, '{"answer": "nine months"}'))
    assert ask.call(send, CREDENTIALS, "POST", URL, {"question": "?"}) == (200, {"answer": "nine months"})
    assert (waits, len(sent)) == ([10, 5], 3)


def test_it_gives_up_in_the_end_and_does_not_repeat_other_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ask.time, "sleep", lambda _: None)
    send, sent = replies(*[(503, {}, "Service Unavailable")] * ask.TRIES)
    assert ask.call(send, CREDENTIALS, "GET", URL) == (503, "Service Unavailable")
    assert len(sent) == ask.TRIES
    send, sent = replies((403, {}, '{"message": "Forbidden"}'))
    assert ask.call(send, CREDENTIALS, "GET", URL) == (403, {"message": "Forbidden"})
    assert len(sent) == 1
