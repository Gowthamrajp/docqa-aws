"""Turns the AI review's result into a passed or failed check. Reads it from the REVIEW environment variable.

Only "blocking" findings fail the check. The rest stay as comments for a person to judge: a reviewer that blocks on
opinions gets switched off within a week.
"""

import json
import os
import sys


def verdict(review: str) -> tuple[int, str]:
    if not review.strip():
        # A review that never ran must not look like a clean one.
        return 1, "The AI review gave no result. Read the job log, then run it again."
    findings = json.loads(review)["findings"]
    lines = [f"- **{f['severity']}** `{f['file']}:{f['line']}` {f['problem']}" for f in findings]
    blocking = sum(f["severity"] == "blocking" for f in findings)
    head = f"AI review: {len(findings)} findings, {blocking} blocking"
    return (1 if blocking else 0), "\n".join([head, "", *lines])


if __name__ == "__main__":
    code, text = verdict(os.environ.get("REVIEW", ""))
    print(text)
    sys.exit(code)
