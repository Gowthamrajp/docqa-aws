"""May this run ask Gemini today? The free API answers 500 questions a day for the whole project, and people use it too.

.github/workflows/gemini.yml runs this first. GitHub keeps the list of earlier runs, so nothing has to be stored: each
run that started since midnight in California, when Google's day begins, counts with the questions it may have asked. A
cancelled one counts in full. So this can stop too early, never too late.

It uses only the standard library, because it runs before anything is installed.
"""

import json
import os
import urllib.request
from collections.abc import Mapping
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

DAILY = 120  # questions a day for the pipeline, of Google's 500
PULL_REQUEST, FULL = 12, 40  # questions in one run; tests/test_pipeline.py compares them with eval/
GOOGLES_DAY = ZoneInfo("America/Los_Angeles")


def questions(event: str) -> int:
    return PULL_REQUEST if event == "pull_request" else FULL


def asked_today(runs: list[dict[str, Any]], run_id: int, attempt: int, now: datetime) -> int:
    """What earlier runs may have used. A later run waits behind this one, and then counts this one itself."""
    midnight = now.astimezone(GOOGLES_DAY).replace(hour=0, minute=0, second=0, microsecond=0)
    total = 0
    for run in runs:
        started = datetime.fromisoformat(run["run_started_at"])
        if started < midnight or run["id"] > run_id or run["conclusion"] == "skipped":
            continue
        attempts = attempt - 1 if run["id"] == run_id else run["run_attempt"]
        total += attempts * questions(run["event"])
    return total


def decide(env: Mapping[str, str], runs: list[dict[str, Any]], now: datetime) -> tuple[bool, str]:
    used = asked_today(runs, int(env["GITHUB_RUN_ID"]), int(env["GITHUB_RUN_ATTEMPT"]), now)
    this = questions(env["GITHUB_EVENT_NAME"])
    if used + this > DAILY:
        return False, f"The pipeline has used {used} of its {DAILY} questions today, and this run needs {this}."
    return True, f"{used} of {DAILY} questions used today. This run asks {this}."


def recent_runs(env: Mapping[str, str]) -> list[dict[str, Any]]:
    url = f"{env['GITHUB_API_URL']}/repos/{env['GITHUB_REPOSITORY']}/actions/workflows/gemini.yml/runs?per_page=100"
    headers = {"Authorization": f"Bearer {env['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as reply:
        return json.load(reply)["workflow_runs"]


def main() -> None:
    if os.environ.get("HAS_KEY") != "true":
        allowed, why = False, "Skipped: this repository has no secret called GEMINI_API_KEY."
    else:
        try:
            allowed, why = decide(os.environ, recent_runs(os.environ), datetime.now(GOOGLES_DAY))
        except (OSError, ValueError, KeyError) as error:  # no count, no questions
            allowed, why = False, f"GitHub's list of earlier runs couldn't be read ({type(error).__name__})."
    print(why if allowed else f"::warning title=Gemini's answers were NOT SCORED::{why}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"ask={str(allowed).lower()}\n")
    if not allowed:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
            summary.write(f"**NOT SCORED.** {why}\n")


if __name__ == "__main__":
    main()
