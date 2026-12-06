"""SQLite connections and transactional schema migrations."""

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3


class Database:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path, isolation_level=None)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA secure_delete = ON")
            yield conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def migrate(self) -> None:
        migrations = Path(__file__).with_name("migrations")
        with self.transaction() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (filename TEXT PRIMARY KEY)")
            for path in sorted(migrations.glob("*.sql")):
                if conn.execute(
                    "SELECT 1 FROM schema_migrations WHERE filename = ?", (path.name,)
                ).fetchone():
                    continue
                # executescript commits a pending transaction before running the script.
                script = path.read_text(encoding="utf-8")
                start = 0
                for end, character in enumerate(script, start=1):
                    if character == ";" and sqlite3.complete_statement(script[start:end]):
                        conn.execute(script[start:end])
                        start = end
                if script[start:].strip():
                    conn.execute(script[start:])
                conn.execute("INSERT INTO schema_migrations (filename) VALUES (?)", (path.name,))
