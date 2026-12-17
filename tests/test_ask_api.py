"""PDF to HTTP answer, with a real database and offline models."""

import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app.answer import ModelOutputError
from app.db import DatabaseStarting, PostgresDatabase
from app.ingest.pipeline import ingest
from app.main import create_app, get_service
from app.offline import QuotingChat, WordCountEmbeddings
from app.service import DEMO_WORKSPACE, Service


@pytest.fixture
def client(db: PostgresDatabase, policy_pdf: Path) -> Iterator[TestClient]:
    embedder = WordCountEmbeddings()
    ingest(db, embedder, policy_pdf, workspace_id=DEMO_WORKSPACE)
    app = create_app()
    app.dependency_overrides[get_service] = lambda: Service(db, embedder, QuotingChat())
    yield TestClient(app)


@pytest.mark.parametrize("strategy", ["fixed", "section"])
@pytest.mark.parametrize(
    ("question", "page", "words"),
    [
        ("How long is the waiting period for maternity costs?", 1, "nine months"),
        ("Is cosmetic surgery covered after an accident?", 2, "Cosmetic surgery is not covered"),
        ("What is the premium for Gold at 500000?", 3, "9800"),
    ],
)
def test_a_question_comes_back_with_the_right_page(
    client: TestClient, strategy: str, question: str, page: int, words: str
) -> None:
    reply = client.post("/ask", json={"question": question, "strategy": strategy}).json()
    assert reply["refused"] is False
    assert reply["citations"][0]["page"] == page
    assert reply["citations"][0]["document"] == "Sample Health Policy"
    assert words in reply["citations"][0]["quote"]


def test_a_question_the_document_cannot_answer_is_refused(client: TestClient) -> None:
    reply = client.post("/ask", json={"question": "Who won the football world cup in 1998?"}).json()
    assert (reply["refused"], reply["citations"], reply["confidence"]) == (True, [], None)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"question": "  a "},
        {"question": "x" * 1001},
        {"question": "ok?", "k": 0},
        {"question": "what\x00 is covered?"},
        {"question": "ok?", "strategy": "x"},
    ],
)
def test_bad_requests_are_turned_away(client: TestClient, body: dict) -> None:
    assert client.post("/ask", json=body).status_code == 422


@pytest.mark.parametrize(
    ("error", "status", "retry"),
    [
        (DatabaseStarting("cluster arn:secret"), 503, "10"),
        (ClientError({"Error": {"Code": "ThrottlingException", "Message": "slow down"}}, "Converse"), 503, "5"),
        (ClientError({"Error": {"Code": "AccessDeniedException", "Message": "arn:secret"}}, "Converse"), 502, None),
        (ModelOutputError("no tool call"), 502, None),
    ],
)
def test_failures_become_clear_statuses_without_internal_details(
    client: TestClient, error: Exception, status: int, retry: str | None
) -> None:
    class Broken:
        def ask(self, *args: object, **kwargs: object) -> None:
            raise error

    client.app.dependency_overrides[get_service] = Broken
    reply = client.post("/ask", json={"question": "What is covered?"})
    assert (reply.status_code, reply.headers.get("retry-after")) == (status, retry)
    assert str(error) not in reply.text


def test_ingesting_the_same_file_twice_does_nothing(db: PostgresDatabase, policy_pdf: Path) -> None:
    embedder = WordCountEmbeddings()
    first = ingest(db, embedder, policy_pdf, workspace_id="w")
    second = ingest(db, embedder, policy_pdf, workspace_id="w")
    assert (first.already_there, second.already_there) == (False, True)
    assert first.document_id == second.document_id
    assert first.scanned_pages == [4]
    assert db.execute("SELECT count(*) AS n FROM documents") == [{"n": 1}]


def test_the_api_never_needs_the_pdf_libraries() -> None:
    """They aren't in the API's Lambda package, so importing them there would crash the first question."""
    code = (
        "import sys\n"
        "for name in ('pymupdf', 'langchain_text_splitters', 'psycopg', 'pixeltable_pgserver', 'dotenv'):\n"
        "    sys.modules[name] = None\n"
        "import app.handler, app.service\n"
    )
    demo = code + "import app.gemini, langchain_google_genai\n"  # these are in the package of the public demo
    for lines in (code, demo):
        subprocess.run([sys.executable, "-c", lines], check=True, cwd=Path(__file__).parent.parent)
