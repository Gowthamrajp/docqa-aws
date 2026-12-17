"""Gemini against a fake Google server, so these tests need no key and use up no free questions."""

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import boto3
import pytest
from langchain_core.exceptions import ModelRateLimitError, ModelTimeoutError
from langchain_core.messages import AIMessage

import app.gemini as gemini
from app.answer import BLOCKED, MODEL_BUSY, read_draft, stop_reason, submit_answer
from app.embed import DIMENSIONS
from app.limits import answer_by
from app.settings import GEMINI_MODEL_IDS, Settings, get_settings
from eval.judge import GEMINI_JUDGE_MODEL_ID
from scripts import gemini_key

SETTINGS = Settings(models="gemini", chat_model_id=GEMINI_MODEL_IDS[0], embedding_model_id=GEMINI_MODEL_IDS[1])
Serve = Callable[..., tuple[str, list[dict[str, Any]]]]


@pytest.fixture(autouse=True)
def no_real_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    monkeypatch.setattr(gemini, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemini, "ATTEMPTS", 1)


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Iterator[Serve]:
    servers = []

    def serve(
        status: int, reply: dict[str, Any], *, drops: int = 0, slow: float = 0
    ) -> tuple[str, list[dict[str, Any]]]:
        asked: list[dict[str, Any]] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                asked.append({"path": self.path, **json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
                if len(asked) <= drops:
                    self.close_connection = True
                    return
                time.sleep(slow)
                body = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: object) -> None:
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
        return url, asked

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


def candidate(finish: str, *parts: dict[str, Any]) -> dict[str, Any]:
    return {"candidates": [{"content": {"role": "model", "parts": list(parts)}, "finishReason": finish}]}


def test_the_model_is_made_to_call_submit_answer(google: Serve) -> None:
    arguments = {"answerable": False, "answer": "", "citations": [], "confidence": "low"}
    url, asked = google(200, candidate("STOP", {"functionCall": {"name": "submit_answer", "args": arguments}}))
    chat = gemini.gemini_chat(SETTINGS, base_url=url)
    reply = chat.bind_tools([submit_answer], tool_choice="any").invoke("Question: what is the limit?")

    assert read_draft(reply) == (submit_answer(**arguments), [])
    assert f"models/{GEMINI_MODEL_IDS[0]}:generateContent" in asked[0]["path"]
    assert asked[0]["toolConfig"]["functionCallingConfig"]["mode"] == "ANY"


def test_a_reply_that_google_stopped_is_not_asked_for_again(google: Serve) -> None:
    url, _ = google(200, candidate("SAFETY"))
    assert stop_reason(gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello")) in BLOCKED


def test_an_answer_that_was_cut_off_is_told_to_be_shorter() -> None:
    cut = AIMessage("", tool_calls=[{"name": "submit_answer", "args": {"answerable": True}, "id": "1"}])
    cut.response_metadata = {"finish_reason": "MAX_TOKENS"}
    assert "The answer was cut off. Make it shorter." in read_draft(cut)[1]


def test_a_used_up_limit_looks_the_same_from_the_model_and_the_embeddings(google: Serve) -> None:
    url, _ = google(429, {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}})
    with pytest.raises(ModelRateLimitError):
        gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello")
    with pytest.raises(ModelRateLimitError):
        gemini.gemini_embeddings(SETTINGS).embed_query("Hello")


@pytest.mark.parametrize("status", [429, 500, 503, 504])
def test_a_service_that_is_down_is_called_busy_and_not_an_error_in_the_question(google: Serve, status: int) -> None:
    url, _ = google(status, {"error": {"code": status, "message": "High demand", "status": "UNAVAILABLE"}})
    with pytest.raises(MODEL_BUSY):
        gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello")
    with pytest.raises(MODEL_BUSY):
        gemini.gemini_embeddings(SETTINGS).embed_query("Hello")


def test_in_a_hurry_a_used_up_limit_is_not_waited_for(google: Serve) -> None:
    _, asked = google(429, {"error": {"code": 429, "message": "1000 a day", "status": "RESOURCE_EXHAUSTED"}})
    with pytest.raises(ModelRateLimitError):
        gemini.gemini_embeddings(replace(SETTINGS, answer_seconds=22)).embed_query("Hello")
    assert len(asked) == 1


def test_a_connection_that_keeps_dropping_is_called_busy_too(google: Serve) -> None:
    url, _ = google(200, candidate("STOP", {"text": "ready"}), drops=9)
    with pytest.raises(MODEL_BUSY):
        gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello")
    with pytest.raises(MODEL_BUSY):
        gemini.gemini_embeddings(SETTINGS).embed_query("Hello")


def test_a_key_that_google_refuses_is_not_called_busy(google: Serve) -> None:
    url, _ = google(403, {"error": {"code": 403, "message": "Forbidden", "status": "PERMISSION_DENIED"}})
    for ask in (
        lambda: gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello"),
        lambda: gemini.gemini_embeddings(SETTINGS).embed_query("Hello"),
    ):
        with pytest.raises(Exception, match="Forbidden") as refused:
            ask()
        assert not isinstance(refused.value, MODEL_BUSY)


def test_a_model_that_hangs_is_given_up_when_the_time_for_the_answer_is_over(google: Serve) -> None:
    url, asked = google(200, candidate("STOP", {"text": "ready"}), slow=3)
    hurried = replace(SETTINGS, answer_seconds=22)
    for ask in (
        lambda: gemini.gemini_chat(hurried, base_url=url).invoke("Hello"),
        lambda: gemini.gemini_embeddings(hurried).embed_query("Hello"),
    ):
        asked.clear()
        started = time.monotonic()
        with answer_by(started + 1), pytest.raises(ModelTimeoutError):
            ask()
        assert time.monotonic() - started < 5
        assert len(asked) == 1  # the second attempt found no time left


def test_nothing_is_sent_to_google_once_the_time_is_over(google: Serve) -> None:
    url, asked = google(200, candidate("STOP", {"text": "ready"}))
    with answer_by(time.monotonic()), pytest.raises(MODEL_BUSY):
        gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello")
    assert asked == []


def test_on_aws_the_worst_case_ends_before_the_lambda_does() -> None:
    last_wait = 2 ** (gemini.ATTEMPTS_IN_A_HURRY - 2) + 1  # seconds, with Google's random extra
    assert 22 + last_wait < 29  # ANSWER_SECONDS in infra/lib/public-demo.ts, and the function's timeout
    assert gemini.TIMEOUT_IN_A_HURRY >= 10  # Google refuses less


def test_a_dropped_connection_is_tried_again(google: Serve, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gemini, "ATTEMPTS", 2)
    url, asked = google(200, candidate("STOP", {"text": "ready"}), drops=1)
    assert gemini.gemini_chat(SETTINGS, base_url=url).invoke("Hello").text == "ready"
    assert len(asked) == 2

    _, asked = google(200, {"embeddings": [{"values": [1.0, 0.0]}]}, drops=1)
    assert gemini.gemini_embeddings(SETTINGS).embed_query("Hello") == [1.0, 0.0]
    assert len(asked) == 2


def test_each_text_gets_its_own_vector_and_says_whether_it_is_a_question(google: Serve) -> None:
    _, asked = google(200, {"embeddings": [{"values": [1.0, 0.0]}, {"values": [0.0, 1.0]}]})
    embedded = gemini.gemini_embeddings(SETTINGS).embed(["Room rent is 1%.", "Claims take 30 days."])
    assert [e.vector for e in embedded] == [[1.0, 0.0], [0.0, 1.0]]
    assert all(e.n_tokens > 0 for e in embedded)
    sent = asked[0]["requests"]
    assert [r["content"]["parts"][0]["text"] for r in sent] == [
        "title: none | text: Room rent is 1%.",
        "title: none | text: Claims take 30 days.",
    ]
    assert {r["outputDimensionality"] for r in sent} == {DIMENSIONS}

    _, asked = google(200, {"embeddings": [{"values": [1.0, 0.0]}]})
    assert gemini.gemini_embeddings(SETTINGS).embed_query("What is the limit?") == [1.0, 0.0]
    assert "task: search result | query: What is the limit?" in json.dumps(asked[0])


def test_without_a_key_it_says_where_to_get_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(SystemExit, match="aistudio.google.com"):
        gemini.api_key()


def test_the_key_comes_from_the_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY")
    gemini.ENV_FILE.write_text("GEMINI_API_KEY=from-the-file\n", encoding="utf-8-sig")  # what PowerShell 5 writes
    assert gemini.api_key() == "from-the-file"


def test_on_aws_the_key_comes_from_secrets_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    class Secrets:
        def get_secret_value(self, SecretId: str) -> dict[str, str]:
            return {"SecretString": f"the key in {SecretId}"}

    monkeypatch.setattr(boto3, "client", lambda name: {"secretsmanager": Secrets()}[name])
    monkeypatch.setenv("GEMINI_SECRET_ARN", "the-demo-secret")
    assert gemini.api_key() == "the key in the-demo-secret"


def test_copying_the_key_to_aws_shows_neither_the_key_nor_the_account(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    saved: list[dict[str, str]] = []

    class Aws:
        outputs = [{"OutputKey": "GeminiSecretArn", "OutputValue": "arn:secret"}]

        def describe_stacks(self, StackName: str) -> dict[str, Any]:
            assert StackName == "docqa-dev"
            return {"Stacks": [{"Outputs": self.outputs}]}

        def put_secret_value(self, **request: str) -> None:
            saved.append(request)

    monkeypatch.setattr(boto3, "client", lambda name: Aws())
    monkeypatch.setattr("sys.argv", ["gemini_key", "aws"])
    gemini_key.main()
    assert saved == [{"SecretId": "arn:secret", "SecretString": "test-key"}]
    printed = capsys.readouterr()
    assert "test-key" not in printed.out + printed.err and "arn" not in printed.out + printed.err

    Aws.outputs = []
    with pytest.raises(SystemExit, match="demo=public"):
        gemini_key.main()


def test_choosing_gemini_changes_both_models(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("CHAT_MODEL_ID", "EMBEDDING_MODEL_ID"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("MODELS", "gemini")
    chosen = get_settings.__wrapped__()
    assert (chosen.chat_model_id, chosen.embedding_model_id) == GEMINI_MODEL_IDS
    assert GEMINI_JUDGE_MODEL_ID != chosen.chat_model_id
    monkeypatch.setenv("MODELS", "")  # what scripts/aws_env.py sets
    assert get_settings.__wrapped__().chat_model_id == Settings.chat_model_id


def test_only_a_key_that_works_is_saved_and_it_is_never_printed(
    google: Serve, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    gemini.ENV_FILE.write_text("OTHER=1\nGEMINI_API_KEY=old\n", encoding="utf-8")
    key = "a-new-key-from-google-123"
    monkeypatch.setattr(gemini_key, "getpass", lambda _: f" {key} ")

    google(400, {"error": {"code": 400, "message": "API key not valid", "status": "INVALID_ARGUMENT"}})
    with pytest.raises(SystemExit) as refused:
        gemini_key.main()
    assert key not in str(refused.value)
    assert "old" in gemini.ENV_FILE.read_text(encoding="utf-8")

    google(200, candidate("STOP", {"text": "ready"}))
    gemini_key.main()
    assert gemini.ENV_FILE.read_text(encoding="utf-8") == f"OTHER=1\nGEMINI_API_KEY={key}\n"
    assert key not in capsys.readouterr().out
