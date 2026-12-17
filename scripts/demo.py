"""Everything on this machine with one command: database, three example documents, and the page to ask them.

python -m scripts.demo               then open http://127.0.0.1:8000
MODELS=gemini python -m scripts.demo     the same with Google's free API (needs a key, see app/gemini.py)
MODELS=bedrock python -m scripts.demo    the same with the real models (needs an AWS sign-in, costs a little)

Without MODELS the "model" only picks the sentence that shares the most words with the question.
"""

import os
import tempfile
from pathlib import Path

import pixeltable_pgserver
import uvicorn

from app.db import PostgresDatabase
from app.ingest.pipeline import ingest
from app.service import DEMO_WORKSPACE, embedder_for
from app.settings import get_settings
from eval.corpus import build
from eval.remember import remembered
from scripts.migrate import migrate


def main(port: int = 8000) -> None:
    os.environ.setdefault("MODELS", "offline")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        server = pixeltable_pgserver.get_server(Path(folder) / "db", cleanup_mode="delete")
        os.environ["DATABASE_URL"] = server.get_uri()
        try:
            db = PostgresDatabase.connect(server.get_uri())
            migrate(db)
            embedder = remembered(embedder_for(get_settings()), get_settings())
            for pdf in build(Path(folder) / "pdf"):
                print("read:", ingest(db, embedder, pdf, workspace_id=DEMO_WORKSPACE).title)
            print(f"models: {get_settings().models}. Open http://127.0.0.1:{port}  (Ctrl+C stops it)")
            uvicorn.run("app.main:app", port=port, log_level="warning")
        finally:
            server.cleanup()


if __name__ == "__main__":
    main()
