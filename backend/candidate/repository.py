"""PostgreSQL-ready database repository helper for Candidate Data Foundation (SJA-002).

Always reads ``db.DB_PATH`` dynamically so tests that redirect ``db.DB_PATH`` remain isolated.
Centralizes transaction management, foreign-key enforcement, and parameterized query execution.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import sqlite3
from typing import Any, Iterator

import db
from db_config import get_database_config

IST = timezone(timedelta(hours=5, minutes=30))


def now_iso() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def adapt_sql(sql: str, engine: str = "sqlite") -> str:
    """Translate SQLite ``?`` placeholders to PostgreSQL ``%s`` when migrating engines."""
    if engine == "postgresql":
        return sql.replace("?", "%s")
    return sql


class CandidateRepository:
    """Thin transactional DB boundary isolating candidate services from SQLite specifics."""

    def __init__(self, db_path: str | None = None) -> None:
        self._explicit_db_path = db_path

    def current_engine(self) -> str:
        return str(get_database_config().get("engine") or "sqlite")

    def resolve_db_path(self):
        return self._explicit_db_path or db.DB_PATH

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.resolve_db_path())
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def fetch_one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self.transaction() as conn:
            row = conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def fetch_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]
