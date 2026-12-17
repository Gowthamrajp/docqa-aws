"""Put the three made-up example documents into the demo workspace, in place of whatever is there.

python -m scripts.fill_demo     uses the same settings as scripts.migrate, which has to run first

It can run again at any time. Everybody who can open the page can ask about what is in this workspace.
"""

import tempfile
from pathlib import Path

from app.db import SCRIPT_RESUME_WAIT_SECONDS, Database, connect
from app.embed import Embedder
from app.ingest.pipeline import ingest
from app.service import DEMO_WORKSPACE, embedder_for
from app.settings import get_settings
from eval.corpus import build
from eval.remember import remembered


def fill(db: Database, embedder: Embedder) -> None:
    # The PDFs are new files each time, so without this every run would add copies.
    db.execute("DELETE FROM documents WHERE workspace_id = :workspace_id", {"workspace_id": DEMO_WORKSPACE})
    with tempfile.TemporaryDirectory() as folder:
        for pdf in build(Path(folder)):
            print("read:", ingest(db, embedder, pdf, workspace_id=DEMO_WORKSPACE).title)


if __name__ == "__main__":
    settings = get_settings()
    fill(connect(settings, SCRIPT_RESUME_WAIT_SECONDS), remembered(embedder_for(settings), settings))
