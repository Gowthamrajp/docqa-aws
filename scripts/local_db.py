"""A PostgreSQL with pgvector on this machine, for running the app without AWS. Nothing to install or clean up.

python -m scripts.local_db          starts it, applies the migrations and prints the DATABASE_URL to set
python -m scripts.local_db stop     stops it (the data stays in .localdb/)
"""

import sys
from pathlib import Path

import pixeltable_pgserver

from app.db import PostgresDatabase
from scripts.migrate import migrate

FOLDER = Path(__file__).resolve().parent.parent / ".localdb"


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
