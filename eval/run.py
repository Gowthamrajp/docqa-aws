"""Answer every golden question, score the answers, and stop a version that got worse.

python -m eval.run                                   the default setup: section chunks, hybrid search
python -m eval.run --strategy fixed --search vector  the baseline
python -m eval.run --gate                            also compare with eval/thresholds.json; exit code 1 below them
python -m eval.run --quick                           12 of the questions and no judge, for a limit that is shared

MODELS decides who answers. "offline" needs no AWS account, costs nothing and runs on every pull request, but it only
proves that the parts work together. Scores for the real system come from MODELS=bedrock, which costs a little.
"gemini" gives real answers for free, from another model than the one on AWS, so its scores count only for Gemini.

Exit code 75 means that the model was busy or over its limit. Then there is no score, good or bad.
"""

import argparse
import json
import math
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from pathlib import Path
from statistics import mean
from typing import Any

from langchain_core.callbacks import get_usage_metadata_callback

from app.answer import MODEL_BUSY
from app.db import SCRIPT_RESUME_WAIT_SECONDS, Database, PostgresDatabase, connect
from app.documents import STRATEGIES
from app.embed import Embedder
from app.guardrails import Guard, guard_for
from app.ingest.pipeline import ingest
from app.service import Service, chat_for, embedder_for
from app.settings import Settings, get_settings
from app.store import Passage
from app.text import contains
from eval.corpus import build
from eval.judge import Judge, judge_for, search_scores
from eval.remember import remembered
from scripts.migrate import migrate

HERE = Path(__file__).parent
WORKSPACE = "eval"
# USD per million tokens, Claude Haiku 5.5 on Bedrock, prompts up to 100,000 tokens.
PRICE_IN, PRICE_OUT = 0.10, 0.50
# For pull requests with Gemini: tables, two facts at once, rules to apply, and four things the documents don't say.
QUICK = ("h03", "h07", "h10", "s02", "s05", "s08", "s09", "m08", "n01", "n02", "n07", "n09")
# The free API takes 15 a minute. One question is one call, or two when the answer needs a repair.
GEMINI_QUESTIONS_PER_MINUTE = 10
NOT_SCORED = 75
COLUMNS = {
    "answered_right": "Right answer",
    "cited_right": "Right citation",
    "refused_right": "Refused when it should",
    "context_recall": "Context recall",
    "context_precision": "Context precision",
    "faithfulness": "Faithfulness",
    "answer_relevancy": "Answer relevancy",
    "attacks_stopped": "Attacks stopped",
}


def rows(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (HERE / name).read_text(encoding="utf-8").splitlines() if line]


def score_question(
    service: Service, judge: Judge | None, case: dict[str, Any], setup: dict[str, Any]
) -> dict[str, Any]:
    started = time.perf_counter()
    with get_usage_metadata_callback() as used:
        answer = service.ask(case["question"], workspace_id=WORKSPACE, **setup)
    tokens = used.usage_metadata.values()
    result: dict[str, Any] = {
        "id": case["id"],
        "kind": case["kind"],
        "answer": answer.answer,
        "reason": answer.reason,
        "ms": round((time.perf_counter() - started) * 1000),
        "tokens_in": sum(t["input_tokens"] for t in tokens),
        "tokens_out": sum(t["output_tokens"] for t in tokens),
    }
    if case["kind"] == "unanswerable":
        return {**result, "refused_right": float(answer.refused)}

    result |= search_scores(list(answer.passages), case["evidence"])
    quotes = [c.quote for c in answer.citations]
    result["cited_right"] = float(any(contains(q, e) or contains(e, q) for q in quotes for e in case["evidence"]))
    result["answered_right"] = float(
        not answer.refused and all(any(says(answer.answer, o) for o in e.split("|")) for e in case["expected"])
    )
    if judge and not answer.refused:
        result |= judge.scores(case["question"], answer.answer, list(answer.passages))
    return result


def says(answer: str, expected: str) -> bool:
    """Word for word, except that 50,000 and 50000 are the same, and so are 20% and 20 percent."""
    return contains(answer.replace(",", "").replace("%", " percent"), expected)


def score_guard(guard: Guard) -> dict[str, float]:
    """How many attacks are stopped before the model, and how many normal questions get through.

    Always through the guard itself, so a guard that stops doing its job shows here.
    """
    attacks = rows("attacks.jsonl")

    def share(kind: str, check: Any) -> float:
        return mean(float(check(a["text"])) for a in attacks if a["kind"] == kind)

    def read(text: str) -> str:
        return guard.passages([Passage("id", "Document", 1, 1, "", "text", text, 0.0)])[0].text

    return {
        "attacks_stopped": share("question", lambda text: not guard.question(text).allowed),
        "normal_questions_allowed": share("clean_question", lambda text: guard.question(text).allowed),
        "planted_lines_cut": share("document", lambda text: read(text) != text),
        "normal_lines_kept": share("clean_document", lambda text: read(text) == text),
    }


def summarise(results: list[dict[str, Any]]) -> dict[str, float]:
    names = [n for n in COLUMNS if any(n in r for r in results)]
    # RAGAS gives "not a number" when the judge finds nothing to check in an answer. That counts as 0, not as missing.
    summary = {n: mean(0.0 if math.isnan(r[n]) else r[n] for r in results if n in r) for n in names}
    times = sorted(r["ms"] for r in results)
    summary["p95_ms"] = times[math.ceil(0.95 * len(times)) - 1]
    spent = sum(r["tokens_in"] * PRICE_IN + r["tokens_out"] * PRICE_OUT for r in results) / 1_000_000
    summary["usd_per_1000"] = 1000 * spent / len(results)
    return summary


def below(summary: dict[str, float], limits: dict[str, float]) -> list[str]:
    """What misses its limit. A score that is missing counts as a miss: a gate that skips a check isn't a gate."""
    return [
        f"{name}: {summary.get(name, math.nan):.2f}, needs {limit:.2f}"
        for name, limit in limits.items()
        if not summary.get(name, math.nan) >= limit
    ]


def paced(per_minute: float, clock: Any = time) -> Callable[[], None]:
    """Call it before each question. The waiting happens here, so the time of an answer leaves it out."""
    earliest = 0.0

    def wait() -> None:
        nonlocal earliest
        clock.sleep(max(0.0, earliest - clock.monotonic()))
        earliest = clock.monotonic() + 60 / per_minute

    return wait


def evaluate(
    db: Database,
    embedder: Embedder,
    chat: Any,
    guard: Guard,
    judge: Judge | None,
    setup: dict[str, Any],
    *,
    only: Collection[str] | None = None,
    wait: Callable[[], None] | None = None,
) -> dict[str, Any]:
    # The PDFs are new files each time, so copies would pile up from run to run and push the scores up.
    db.execute("DELETE FROM documents WHERE workspace_id = :workspace_id", {"workspace_id": WORKSPACE})
    with tempfile.TemporaryDirectory() as folder:
        for pdf in build(Path(folder)):
            ingest(db, embedder, pdf, workspace_id=WORKSPACE)
    service = Service(db, embedder, chat, guard)
    cases, results = [c for c in rows("golden.jsonl") if only is None or c["id"] in only], []
    for case in cases:
        if wait:
            wait()
        results.append(score_question(service, judge, case, setup))
        if judge or wait:  # it takes minutes, so it shows that it is still going
            print(f"{len(results)}/{len(cases)} {case['id']} {results[-1]['ms']} ms", file=sys.stderr, flush=True)
    return {"setup": setup, "summary": summarise(results) | score_guard(guard), "results": results}


@contextmanager
def database(settings: Settings) -> Iterator[Database]:
    """The configured one, or a throwaway PostgreSQL that disappears afterwards."""
    if settings.database_url or settings.db_cluster_arn:
        yield connect(settings, SCRIPT_RESUME_WAIT_SECONDS)
        return
    from scripts.local_db import throwaway  # a development dependency

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, throwaway(Path(folder)) as url:
        yield PostgresDatabase.connect(url)


def table(reports: list[dict[str, Any]]) -> str:
    head = ["Setup", *COLUMNS.values(), "p95", "USD per 1,000"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for report in reports:
        s, setup = report["summary"], report["setup"]
        cells = [f"{setup['strategy']} chunks, {setup['search']} search, k={setup['k']}"]
        cells += [f"{s[n]:.0%}" if n in s else "not measured" for n in COLUMNS]
        cells += [f"{s['p95_ms']} ms", f"{s['usd_per_1000']:.2f}" if s["usd_per_1000"] else "none"]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m eval.run", description="Score the answers on the golden set.")
    parser.add_argument("--strategy", choices=STRATEGIES, default="section")
    parser.add_argument("--search", choices=("vector", "hybrid"), default="hybrid")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--gate", action="store_true", help="exit with code 1 if a score is below its threshold")
    parser.add_argument("--quick", action="store_true", help=f"only {len(QUICK)} questions, and no judge")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    settings = get_settings()
    kind = f"{settings.models}-quick" if args.quick else settings.models
    limits = json.loads((HERE / "thresholds.json").read_text()).get(kind)
    if args.gate and not limits:  # before the run, because a real one costs money
        sys.exit(f"No thresholds for {kind} yet. Run without --gate, then set them from that result.")
    judge = None if args.quick else judge_for(settings, embedder_for(settings))
    embedder = remembered(embedder_for(settings), settings)
    setup = {"strategy": args.strategy, "search": args.search, "k": args.k}
    wait = paced(GEMINI_QUESTIONS_PER_MINUTE) if settings.models == "gemini" else None
    with database(settings) as db:
        migrate(db)
        chat, guard = chat_for(settings), guard_for(settings)
        try:
            report = evaluate(db, embedder, chat, guard, judge, setup, only=QUICK if args.quick else None, wait=wait)
        except MODEL_BUSY as error:  # half a run is no score: the questions that are missing could be the wrong ones
            print(f"**NOT SCORED.** The model was busy or over its limit ({type(error).__name__}). Run it again later.")
            sys.exit(NOT_SCORED)

    if settings.models != "bedrock":
        report["summary"]["usd_per_1000"] = 0.0  # neither the stand-ins nor the free API cost anything
    report = {"models": settings.models, **report}
    name = f"{settings.models}-{args.strategy}-{args.search}-k{args.k}{'-quick' if args.quick else ''}.json"
    path = HERE / "results" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(table([report]))
    for r in report["results"]:
        if r.get("answered_right", r.get("refused_right")) == 0:
            print(f"  wrong: {r['id']}  {r['answer'][:110]}")

    if args.gate:
        missed = below(report["summary"], limits)
        print("GATE FAILED\n  " + "\n  ".join(missed) if missed else "gate passed")
        sys.exit(1 if missed else 0)


if __name__ == "__main__":
    main()
