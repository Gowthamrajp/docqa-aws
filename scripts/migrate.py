"""Apply the SQL files in db/migrations that haven't run yet, in order.

python -m scripts.migrate        uses DATABASE_URL, or DB_CLUSTER_ARN and DB_SECRET_ARN
"""

import re
from pathlib import Path

from app.db import SCRIPT_RESUME_WAIT_SECONDS, Database, connect
from app.settings import get_settings

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def statements(sql: str) -> list[str]:
    """Split a file into single statements: the Data API takes one per call. Migrations keep a ; only at line ends."""
    without_comments = re.sub(r"^\s*--.*$|\s--\s.*$", "", sql, flags=re.MULTILINE)
    return [s.strip() for s in re.split(r";\s*$", without_comments, flags=re.MULTILINE) if s.strip()]


def migrate(db: Database, folder: Path = MIGRATIONS) -> list[str]:
    db.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
    )
    done = {row["version"] for row in db.execute("SELECT version FROM schema_migrations")}
    applied = []
    for path in sorted(folder.glob("*.sql")):
        if path.stem in done:
            continue
        # All or nothing: a file that fails halfway leaves the schema as it was.
        with db.transaction() as tx:
            for statement in statements(path.read_text(encoding="utf-8")):
                tx.execute(statement)
            tx.execute("INSERT INTO schema_migrations (version) VALUES (:version)", {"version": path.stem})
        applied.append(path.stem)
    return applied


if __name__ == "__main__":
    database = connect(get_settings(), SCRIPT_RESUME_WAIT_SECONDS)
    print("applied:", ", ".join(migrate(database)) or "nothing new")
