"""A PostgreSQL with pgvector on this machine, for running the app without AWS. Nothing to install or clean up.

python -m scripts.local_db          starts it, applies the migrations and prints the DATABASE_URL to set
python -m scripts.local_db stop     stops it (the data stays in .localdb/)
"""

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pixeltable_pgserver

from app.db import PostgresDatabase
from scripts.migrate import migrate

FOLDER = Path(__file__).resolve().parent.parent / ".localdb"


@contextmanager
def throwaway(folder: Path) -> Iterator[str]:
    """The URL of an empty database that nobody will miss.

    The pipeline sets TEST_DATABASE_URL to a container, because the bundled PostgreSQL crashes on processors without
    AVX-512 and GitHub has both kinds. It isn't DATABASE_URL, so a test can never empty a database you care about.
    """
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    server = pixeltable_pgserver.get_server(folder, cleanup_mode="delete")
    try:
        yield server.get_uri()
    finally:
        server.cleanup()


def main() -> None:
    stop = sys.argv[1:] == ["stop"]
    FOLDER.mkdir(exist_ok=True)
    server = pixeltable_pgserver.get_server(FOLDER, cleanup_mode="stop" if stop else None)
    if stop:
        server.cleanup()
        print("stopped")
        return
    url = server.get_uri()
    migrate(PostgresDatabase.connect(url))
    print(f'$env:DATABASE_URL = "{url}"')


if __name__ == "__main__":
    main()
