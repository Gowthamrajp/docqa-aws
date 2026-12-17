"""Does the search find the right section? No model answers here, so it is quick and uses up no answers.

python -m eval.search       for each setup: how many of the golden and of the everyday questions find their evidence

The golden questions use the documents' own words, and people don't. eval/everyday.jsonl asks the way they type: "can i
claim for specs", where the policy says "glasses". Use MODELS=gemini or bedrock: the stand-in only compares words.
"""

import sys
import tempfile
from pathlib import Path

from app.documents import STRATEGIES
from app.ingest.pipeline import ingest
from app.service import embedder_for
from app.settings import get_settings
from app.store import hybrid_search, search
from app.text import contains
from eval.corpus import build
from eval.remember import remembered
from eval.run import WORKSPACE, database, rows
from scripts.migrate import migrate

FILES = {"golden": "golden.jsonl", "everyday": "everyday.jsonl"}


def main(k: int = 5) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    settings = get_settings()
    embedder = remembered(embedder_for(settings), settings, questions=True)
    cases = [(name, case) for name, file in FILES.items() for case in rows(file) if case["evidence"]]
    vectors = {case["question"]: embedder.embed_query(case["question"]) for _, case in cases}
    with database(settings) as db:
        migrate(db)
        db.execute("DELETE FROM documents WHERE workspace_id = :workspace_id", {"workspace_id": WORKSPACE})
        with tempfile.TemporaryDirectory() as folder:
            for pdf in build(Path(folder)):
                ingest(db, embedder, pdf, workspace_id=WORKSPACE)
        for strategy in STRATEGIES:
            for mode in ("hybrid", "vector"):
                found: dict[str, list[bool]] = {name: [] for name in FILES}
                missed = []
                for name, case in cases:
                    question = case["question"]
                    where = {"workspace_id": WORKSPACE, "strategy": strategy, "vector": vectors[question], "k": k}
                    if mode == "hybrid":
                        passages = hybrid_search(db, question=question, **where)
                    else:
                        passages = search(db, **where)
                    ok = all(any(contains(p.text, quote) for p in passages) for quote in case["evidence"])
                    found[name].append(ok)
                    missed += [] if ok else [question]
                scores = ", ".join(f"{name} {sum(oks)} of {len(oks)}" for name, oks in found.items())
                print(f"{strategy} chunks, {mode} search, k={k}: {scores}")
                for question in missed:
                    print(f"  missed: {question}")


if __name__ == "__main__":
    main()
