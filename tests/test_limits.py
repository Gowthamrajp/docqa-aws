"""The public demo's limits: questions a day and a minute, and the seconds for one answer."""

import logging
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.db import PostgresDatabase
from app.ingest.pipeline import ingest
from app.limits import TODAY, TooManyQuestions, answer_by, count_question, seconds_left
from app.offline import QuotingChat, WordCountEmbeddings
from app.service import DEMO_WORKSPACE, Service
from app.settings import Settings, get_settings
from scripts.fill_demo import fill

SECRET_QUESTION = "Is my diabetes covered by this policy?"


@pytest.fixture
def counts(db: PostgresDatabase) -> PostgresDatabase:
    db.execute("TRUNCATE question_counts")
    return db


def test_the_questions_of_a_day_run_out_and_come_back_the_next_day(counts: PostgresDatabase) -> None:
    assert [count_question(counts, a_day=3, a_minute=99) for _ in range(3)] == [2, 1, 0]  # what is left
    with pytest.raises(TooManyQuestions, match="answers 3 questions a day"):
        count_question(counts, a_day=3, a_minute=99)
    assert counts.execute("SELECT questions FROM question_counts") == [{"questions": 3}]  # a refusal isn't counted
    counts.execute("UPDATE question_counts SET day = day - 1")
    count_question(counts, a_day=3, a_minute=99)


def test_a_minute_has_its_own_limit(counts: PostgresDatabase) -> None:
    for _ in range(2):
        count_question(counts, a_day=99, a_minute=2)
    with pytest.raises(TooManyQuestions, match="in a minute"):
        count_question(counts, a_day=99, a_minute=2)
    counts.execute("UPDATE question_counts SET minute = minute - interval '1 minute'")
    count_question(counts, a_day=99, a_minute=2)
    assert counts.execute("SELECT questions, this_minute FROM question_counts") == [{"questions": 3, "this_minute": 1}]


def test_the_day_begins_when_googles_day_does(counts: PostgresDatabase) -> None:
    sql = f"SELECT {TODAY.replace('now()', 'CAST(:at AS timestamptz)')}::text AS day"
    for at, day in (("2026-12-17T07:59:00Z", "2026-12-16"), ("2026-12-17T08:00:00Z", "2026-12-17")):
        assert counts.execute(sql, {"at": at}) == [{"day": day}]


PUBLIC = Settings(
    stage="dev", models="gemini", public_page=True, questions_a_day=1, questions_a_minute=5, answer_seconds=22
)


@pytest.fixture
def public(counts: PostgresDatabase, policy_pdf: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The public demo with stand-ins for the models."""
    embedder = WordCountEmbeddings()
    ingest(counts, embedder, policy_pdf, workspace_id=DEMO_WORKSPACE)
    monkeypatch.setattr(main, "get_settings", lambda: PUBLIC)
    app = main.create_app()
    app.dependency_overrides[main.get_service] = lambda: Service(counts, embedder, QuotingChat())
    yield TestClient(app, client=("49.205.0.1", 1))  # the demo lets in only India (tests/test_country.py)


def test_after_the_last_question_the_page_gets_a_polite_reply_and_no_model_is_asked(
    public: TestClient, counts: PostgresDatabase
) -> None:
    last = public.post("/ask", json={"question": "Is cosmetic surgery covered?"})
    assert (last.status_code, last.json()["questions_left"]) == (200, 0)

    class OnlyTheDatabase:  # it has no ask(), so reaching the model would fail
        db = counts

    public.app.dependency_overrides[main.get_service] = OnlyTheDatabase
    reply = public.post("/ask", json={"question": "Is cosmetic surgery covered?"})
    assert reply.status_code == 429
    assert "used up" in reply.json()["detail"]


def test_a_question_is_neither_logged_nor_stored(
    public: TestClient, counts: PostgresDatabase, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    for _ in range(2):  # answered, then refused
        public.post("/ask", json={"question": SECRET_QUESTION})
    assert "ask refused=" in caplog.text
    assert "diabetes" not in caplog.text
    assert "diabetes" not in str(counts.execute("SELECT * FROM question_counts"))


def test_the_public_page_says_where_questions_go_and_hides_the_rest_of_the_app(public: TestClient) -> None:
    page = public.get("/").text
    assert '<body class="gemini">' in page
    for promise in ("Type nothing private", "Google's free Gemini service", "made-up examples", "aged 18 and over"):
        assert promise in page
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert public.get(path).status_code == 404


def test_the_page_shows_the_limits_without_waking_the_database(public: TestClient) -> None:
    def asleep() -> Service:
        raise AssertionError("opening the page must not touch the database")

    public.app.dependency_overrides[main.get_service] = asleep
    limits = "Free demo for visitors in India: 1 questions a day and 5 a minute, shared by everyone."
    assert limits in public.get("/").text


def test_the_notice_is_only_there_when_gemini_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "get_settings", lambda: Settings(models="offline"))
    page = TestClient(main.create_app()).get("/").text
    assert "<body>" in page
    assert '<p id="limits" hidden>' in page


def test_the_time_of_an_answer_reaches_every_step_and_includes_loading_the_app(
    public: TestClient, counts: PostgresDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    left: list[float] = []

    class Watching(WordCountEmbeddings):
        def embed_query(self, text: str) -> list[float]:
            left.append(seconds_left())
            return super().embed_query(text)

    def slow_to_load() -> Service:
        time.sleep(0.5)
        return Service(counts, Watching(), QuotingChat())

    public.app.dependency_overrides[main.get_service] = slow_to_load
    public.post("/ask", json={"question": "Is cosmetic surgery covered?"})
    assert 15 < left[0] <= 21.5
    assert seconds_left() == float("inf")  # nothing is left over for the next request


def test_without_a_limit_there_is_no_end() -> None:
    assert seconds_left() == float("inf")
    with answer_by(time.monotonic() + 5):
        assert 4 < seconds_left() <= 5


def test_only_the_stack_of_the_demo_turns_these_on(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("PUBLIC_PAGE", "QUESTIONS_A_DAY", "QUESTIONS_A_MINUTE", "ANSWER_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    read = get_settings.__wrapped__
    assert replace(read(), public_page=False) == read()
    assert (read().questions_a_day, read().answer_seconds) == (None, None)
    monkeypatch.setenv("PUBLIC_PAGE", "true")
    monkeypatch.setenv("QUESTIONS_A_DAY", "200")
    monkeypatch.setenv("ANSWER_SECONDS", "22")
    assert (read().public_page, read().questions_a_day, read().answer_seconds) == (True, 200, 22)


def test_filling_the_demo_again_leaves_three_documents(db: PostgresDatabase, policy_pdf: Path) -> None:
    ingest(db, WordCountEmbeddings(), policy_pdf, workspace_id=DEMO_WORKSPACE)
    ingest(db, WordCountEmbeddings(), policy_pdf, workspace_id="someone else")
    for _ in range(2):
        fill(db, WordCountEmbeddings())
    rows = db.execute("SELECT workspace_id, count(*) AS n FROM documents GROUP BY 1 ORDER BY 1")
    assert rows == [{"workspace_id": DEMO_WORKSPACE, "n": 3}, {"workspace_id": "someone else", "n": 1}]
