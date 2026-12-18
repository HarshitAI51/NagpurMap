"""SQLAlchemy 2.x engine, connection pooling, and transaction management."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


class DatabaseError(RuntimeError):
    """Raised when a database connection, schema initialization, or query fails."""


def create_db_engine(
    database_url: str,
    pool_size: int = 5,
    max_overflow: int = 10,
    echo: bool = False,
) -> Engine:
    """Create a pooled SQLAlchemy 2.x engine for PostgreSQL or SQLite test engines."""
    kwargs: dict[str, object] = {"future": True, "echo": echo}
    if not database_url.startswith("sqlite"):
        kwargs.update(
            {
                "pool_size": pool_size,
                "max_overflow": max_overflow,
                "pool_pre_ping": True,
            }
        )
    try:
        return create_engine(database_url, **kwargs)
    except Exception as exc:
        raise DatabaseError(f"Failed to create database engine: {exc}") from exc


class DatabaseManager:
    """Manages SQLAlchemy engine lifecycle, transactions, and PostGIS schema init."""

    def __init__(self, database_url: str, engine: Engine | None = None) -> None:
        self.database_url = database_url
        self.engine = engine or create_db_engine(database_url)
        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
            future=True,
        )

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Provide a transactional SQLAlchemy Session with automatic commit/rollback."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise DatabaseError(f"Database transaction failed: {exc}") from exc
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def health_check(self) -> bool:
        """Verify database connectivity."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError as exc:
            raise DatabaseError(f"Database health check failed: {exc}") from exc

    def init_schema(self, schema_path: Path = SCHEMA_PATH) -> None:
        """Execute DDL statements from schema.sql idempotently."""
        sql_text = Path(schema_path).read_text(encoding="utf-8")
        try:
            with self.engine.begin() as conn:
                # Execute statements cleanly for psycopg3
                for stmt in _split_sql_statements(sql_text):
                    conn.execute(text(stmt))
        except SQLAlchemyError as exc:
            raise DatabaseError(f"Failed to initialize PostGIS schema: {exc}") from exc

    def dispose(self) -> None:
        self.engine.dispose()


def _split_sql_statements(sql_text: str) -> list[str]:
    lines = [
        line for line in sql_text.splitlines() if not line.strip().startswith("--")
    ]
    cleaned = "\n".join(lines)
    return [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]
