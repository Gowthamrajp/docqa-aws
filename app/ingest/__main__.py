"""python -m app.ingest file.pdf [more.pdf ...] [--workspace demo]"""

import argparse
import sys
from pathlib import Path

from app.db import SCRIPT_RESUME_WAIT_SECONDS, connect
from app.ingest.pipeline import ingest
from app.service import DEMO_WORKSPACE, embedder_for
from app.settings import get_settings


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.ingest", description="Read PDFs into the database.")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--workspace", default=DEMO_WORKSPACE)
    args = parser.parse_args()

    settings = get_settings()
    db, embedder = connect(settings, SCRIPT_RESUME_WAIT_SECONDS), embedder_for(settings)
    failed = 0
    for path in args.files:
        try:
            done = ingest(db, embedder, path, workspace_id=args.workspace)
        except (OSError, ValueError, RuntimeError) as error:  # PyMuPDF's errors are RuntimeErrors
            print(f"{path.name}: failed: {error}", file=sys.stderr)
            failed += 1
            continue
        if done.already_there:
            print(f"{path.name}: already there")
            continue
        counts = ", ".join(f"{n} {strategy}" for strategy, n in done.chunks.items())
        print(f"{path.name}: {done.pages} pages, {counts} chunks, {done.tokens} tokens embedded")
        if done.scanned_pages:
            print(f"  skipped (scanned, needs OCR): pages {', '.join(map(str, done.scanned_pages))}")
        if done.hidden_pages:
            print(f"  left out text that readers can't see: pages {', '.join(map(str, done.hidden_pages))}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
