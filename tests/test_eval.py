"""The evaluation itself. A gate nobody has seen fail proves nothing, so these tests break the app and watch it fail."""

import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.exceptions import ModelRateLimitError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app import answer as answer_module
from app.answer import Answer
from app.db import PostgresDatabase
from app.guardrails import RuleGuard, Verdict
from app.ingest.chunk import chunk
from app.ingest.extract import extract
from app.offline import QuotingChat, WordCountEmbeddings
from app.settings import Settings
from app.store import Passage, hybrid_search
from app.text import contains
from eval import judge as judging
from eval.corpus import build
from eval.judge import Judge, JudgeError, judge_for, search_scores
from eval.remember import RememberedEmbeddings
from eval.run import HERE, NOT_SCORED, QUICK, below, evaluate, main, paced, rows, says, summarise, table

SETUP = {"strategy": "section", "search": "hybrid", "k": 5}
LIMITS = json.loads((HERE / "thresholds.json").read_text())["offline"]


def passage(text: str) -> Passage:
    return Passage("id", "Policy", 1, 1, "", "text", text, 0.1)


def run(db: PostgresDatabase, guard: RuleGuard | None = None) -> dict[str, Any]:
    return evaluate(db, WordCountEmbeddings(), QuotingChat(), guard or RuleGuard(), None, SETUP)


# The golden set


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    documents = [extract(p) for p in build(tmp_path_factory.mktemp("corpus"))]
    return {d.title: d for d in documents}


def test_every_golden_answer_really_is_in_its_document(corpus: dict[str, Any]) -> None:
    """A wrong golden set is worse than none: it would reward the wrong change."""
    for case in rows("golden.jsonl"):
        for quote in case["evidence"]:
            chunks = chunk(corpus[case["document"]].blocks, "section")
            assert any(contains(c.text, quote) for c in chunks), (case["id"], quote)


def test_the_golden_set_has_every_kind_of_question_and_no_double_ids() -> None:
    cases = rows("golden.jsonl")
    assert {c["kind"] for c in cases} == {"fact", "table", "multi", "unanswerable"}
    assert len({c["id"] for c in cases}) == len(cases) == 40
    assert all(bool(c["evidence"]) == (c["kind"] != "unanswerable") for c in cases)


# The gate


def test_the_current_version_passes_the_gate(db: PostgresDatabase) -> None:
    report = run(db)
    assert below(report["summary"], LIMITS) == []
    row = table([report])
    assert "section chunks, hybrid search, k=5" in row
    assert "not measured" in row  # no judge offline, and the table says so instead of showing a number


def test_a_broken_search_fails_the_gate(db: PostgresDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    def worst_first(*args: Any, k: int, **kwargs: Any) -> list[Passage]:
        return hybrid_search(*args, k=50, **kwargs)[-k:]

    monkeypatch.setattr(answer_module, "hybrid_search", worst_first)
    missed = below(run(db)["summary"], LIMITS)
    assert any(line.startswith("context_recall") for line in missed)


class NoQuestionCheck(RuleGuard):
    def question(self, text: str) -> Verdict:
        return Verdict(True, text)


class NoPassageCheck(RuleGuard):
    def passages(self, found: list[Passage]) -> list[Passage]:
        return found


@pytest.mark.parametrize(
    ("guard", "score"), [(NoQuestionCheck(), "attacks_stopped"), (NoPassageCheck(), "planted_lines_cut")]
)
def test_switching_a_guardrail_off_fails_the_gate(db: PostgresDatabase, guard: RuleGuard, score: str) -> None:
    assert [line.split(":")[0] for line in below(run(db, guard)["summary"], LIMITS)] == [score]


def test_running_it_twice_on_one_database_changes_nothing(db: PostgresDatabase) -> None:
    first, second = run(db)["summary"], run(db)["summary"]
    assert {k: v for k, v in first.items() if k != "p95_ms"} == {k: v for k, v in second.items() if k != "p95_ms"}
    assert db.execute("SELECT count(*) AS n FROM documents") == [{"n": 3}]


def test_a_score_that_was_never_measured_counts_as_a_failure() -> None:
    assert below({}, {"faithfulness": 0.9}) == ["faithfulness: nan, needs 0.90"]
    assert below({"faithfulness": float("nan")}, {"faithfulness": 0.9})
    assert below({"faithfulness": 0.9}, {"faithfulness": 0.9}) == []


# A shared limit


def test_the_quick_run_asks_only_its_own_questions_and_waits_before_each(db: PostgresDatabase) -> None:
    waited: list[int] = []
    answered = evaluate(
        db, WordCountEmbeddings(), QuotingChat(), RuleGuard(), None, SETUP, only=QUICK, wait=lambda: waited.append(1)
    )
    assert [r["id"] for r in answered["results"]] == list(QUICK)
    assert len(waited) == len(QUICK)
    assert {r["kind"] for r in answered["results"]} == {"fact", "table", "multi", "unanswerable"}


def test_questions_are_spaced_out_but_a_slow_answer_costs_no_extra_wait() -> None:
    class Clock:
        now = 100.0
        slept: list[float] = []

        def monotonic(self) -> float:
            return self.now

        def sleep(self, seconds: float) -> None:
            self.slept.append(seconds)
            self.now += seconds

    clock = Clock()
    wait = paced(10, clock)
    wait()
    clock.now += 2  # a normal answer
    wait()
    clock.now += 30  # a slow one
    wait()
    assert clock.slept == [0, 4, 0]


def test_a_model_that_is_busy_gives_no_score_instead_of_a_bad_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], database_url: str
) -> None:
    class UsedUp(WordCountEmbeddings):
        def embed_query(self, text: str) -> list[float]:
            raise ModelRateLimitError("500 a day")

    monkeypatch.setattr("sys.argv", ["eval.run", "--quick"])
    monkeypatch.setattr("eval.run.get_settings", lambda: Settings(models="offline", database_url=database_url))
    monkeypatch.setattr("eval.run.embedder_for", lambda _: UsedUp())
    with pytest.raises(SystemExit) as stopped:
        main()
    assert stopped.value.code == NOT_SCORED
    printed = capsys.readouterr().out
    assert "NOT SCORED" in printed and "Right answer" not in printed


def test_a_document_is_turned_into_vectors_once(tmp_path: Path) -> None:
    asked: list[str] = []

    class Counting(WordCountEmbeddings):
        def embed(self, texts: list[str]) -> list[Any]:
            asked.extend(texts)
            return super().embed(texts)

    file = tmp_path / "cache" / "vectors.json"
    first = RememberedEmbeddings(Counting(), "model", file).embed(["a limit", "a claim", "a limit"])
    again = RememberedEmbeddings(Counting(), "model", file).embed(["a limit", "a claim", "a limit"])
    assert asked == ["a limit", "a claim"]
    assert [e.vector for e in first] == [e.vector for e in again]
    RememberedEmbeddings(Counting(), "another model", file).embed(["a limit"])  # its vectors mean something else
    assert asked[2:] == ["a limit"]
    assert "a claim" not in file.read_text("utf-8")


def test_only_the_search_check_keeps_the_vectors_of_its_questions(tmp_path: Path) -> None:
    asked: list[str] = []

    class Counting(WordCountEmbeddings):
        def embed_query(self, text: str) -> list[float]:
            asked.append(text)
            return super().embed_query(text)

    for keep, times in ((False, 3), (True, 1)):
        asked.clear()
        file = tmp_path / str(keep) / "vectors.json"
        for _ in range(3):
            vector = RememberedEmbeddings(Counting(), "model", file, questions=keep).embed_query("a limit")
            assert vector == WordCountEmbeddings().embed_query("a limit")
        assert len(asked) == times


# The numbers


def test_an_answer_the_judge_could_not_score_pulls_the_average_down() -> None:
    result = {"ms": 1, "tokens_in": 0, "tokens_out": 0}
    scored = summarise([{**result, "faithfulness": 1.0}, {**result, "faithfulness": float("nan")}])
    assert scored["faithfulness"] == 0.5


def test_search_scores_count_evidence_not_passages() -> None:
    found = [passage("The limit is one percent a day."), passage("Something else."), passage("Claims close in May.")]
    scores = search_scores(found, ["limit is one percent", "Claims close in May", "a third fact"])
    assert scores == {"context_recall": pytest.approx(2 / 3), "context_precision": pytest.approx(2 / 3)}
    assert search_scores([passage("Nothing here.")], ["a fact"]) == {"context_recall": 0.0, "context_precision": 0.0}


def test_an_expected_figure_may_have_a_comma_or_a_percent_sign() -> None:
    assert says("It costs 13,800 rupees.", "13800")
    assert not says("It costs 138001 rupees.", "13800")
    assert says("He pays 20% of every claim.", "20 percent")


def test_a_right_number_counts_in_digits_and_in_words():
    golden = {case["id"]: case for case in rows("golden.jsonl")}
    options = golden["s09"]["expected"][0].split("|")
    for answer in ("50% of the premium.", "50 percent of the premium.", "Fifty percent of the premium."):
        assert any(says(answer, option) for option in options), answer
    assert not any(says("Twenty percent of the premium.", option) for option in options)


@pytest.mark.parametrize(
    ("case", "wrong"),
    [
        ("h08", "No, a restart is not needed."),
        ("s03", "Yes, air ambulance is covered with no limit."),
        ("s08", "He pays 20 rupees of each claim."),
    ],
)
def test_the_opposite_of_the_truth_is_not_marked_right(case: str, wrong: str) -> None:
    expected = next(c["expected"] for c in rows("golden.jsonl") if c["id"] == case)
    assert not all(any(says(wrong, option) for option in e.split("|")) for e in expected)


def test_cost_comes_from_the_tokens_the_model_reported() -> None:
    result = {"ms": 900, "tokens_in": 2_000, "tokens_out": 100, "refused_right": 1.0}
    assert summarise([result])["usd_per_1000"] == pytest.approx(0.25)


# RAGAS with a scripted judge


class ScriptedJudge(BaseChatModel):
    """Fills in whichever form RAGAS asks for."""

    forms: list[Any]
    asked: list[str] = []

    @property
    def _llm_type(self) -> str:
        return "judge"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedJudge":
        self.asked.append(tools[0].__name__)
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        form = self.forms.pop(0)
        calls = [{"name": self.asked[-1], "args": form, "id": "1"}] if form is not None else []
        return ChatResult(generations=[ChatGeneration(message=AIMessage("", tool_calls=calls))])


def test_ragas_faithfulness_is_the_share_of_statements_the_sources_support() -> None:
    def verdict(statement: str, supported: int) -> dict[str, Any]:
        return {"statement": statement, "reason": "r", "verdict": supported}

    question = {"question": "What is the limit?", "noncommittal": 0}
    forms = [
        {"statements": ["The limit is 1%.", "It never changes."]},
        {"statements": [verdict("The limit is 1%.", 1), verdict("It never changes.", 0)]},
        *[question] * 3,
    ]
    judge = Judge(ScriptedJudge(forms=forms, asked=[]), WordCountEmbeddings())
    scores = judge.scores("What is the limit?", "The limit is 1%. It never changes.", [passage("The limit is 1%.")])
    assert scores == {"faithfulness": 0.5, "answer_relevancy": pytest.approx(1.0)}


def test_a_judge_without_a_verdict_stops_the_run_instead_of_scoring() -> None:
    judge = Judge(ScriptedJudge(forms=[None, None], asked=[]), WordCountEmbeddings())
    with pytest.raises(JudgeError):
        judge.scores("Why?", "Because.", [passage("Because.")])


def test_a_model_may_not_judge_its_own_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JUDGE_MODEL_ID", Settings.chat_model_id)
    with pytest.raises(ValueError, match="different model"):
        judge_for(Settings(aws_region="ap-south-1"), WordCountEmbeddings())


def test_ragas_does_not_report_home() -> None:
    assert judging.os.environ["RAGAS_DO_NOT_TRACK"] == "true"


def test_the_passages_the_model_read_stay_inside() -> None:
    """They're on the Answer for the evaluation. The API must not return them."""
    from app.main import AskResponse

    reply = AskResponse.model_validate(Answer("a", [], None, False, passages=(passage("x"),)), from_attributes=True)
    assert "passages" not in reply.model_dump()


def test_a_gate_without_limits_stops_before_it_spends_anything(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["eval.run", "--gate"])
    monkeypatch.setattr("eval.run.get_settings", lambda: Settings(models="bedrock"))
    monkeypatch.setattr("eval.run.embedder_for", lambda _: pytest.fail("it started the run"))
    monkeypatch.setattr("eval.run.Path.read_text", lambda *_, **__: '{"bedrock": {}}')
    with pytest.raises(SystemExit, match="No thresholds for bedrock yet"):
        main()
