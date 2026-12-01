"""SQLite engine and session management.

WAL journalling lets the batch worker write while the recruiter browses the
dashboard, which a default SQLite configuration would block.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.core.config import get_settings
from backend.core.logging_config import get_logger
from backend.models.entities import Base

logger = get_logger(__name__)

_engine: Optional[Engine] = None
_SessionFactory: Optional[sessionmaker[Session]] = None


def _configure_sqlite(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA busy_timeout=15000")
    cursor.close()


def get_engine() -> Engine:
    global _engine, _SessionFactory
    if _engine is None:
        db_path = Path(get_settings().storage.database_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        _engine = create_engine(
            f"sqlite:///{db_path.as_posix()}",
            future=True,
            pool_pre_ping=True,
            # The batch worker runs in a thread pool; sessions are per-thread.
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        event.listen(_engine, "connect", _configure_sqlite)
        _SessionFactory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
        logger.info("Database engine ready at %s", db_path)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    if _SessionFactory is None:
        get_engine()
    assert _SessionFactory is not None
    return _SessionFactory


def init_db() -> None:
    """Create tables if they do not exist, then apply lightweight migrations."""
    engine = get_engine()
    Base.metadata.create_all(engine)
    _apply_migrations(engine)
    logger.info("Schema ready (%d tables)", len(Base.metadata.tables))


def _apply_migrations(engine: Engine) -> None:
    """Additive column migrations.

    SQLite cannot drop or retype columns without a table rebuild, and this
    application only ever adds columns between versions, so comparing the ORM
    metadata against ``PRAGMA table_info`` is sufficient and avoids an Alembic
    dependency for a single-file local database.
    """
    from sqlalchemy import inspect, text

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    with engine.begin() as conn:
        for table_name, table in Base.metadata.tables.items():
            if table_name not in existing_tables:
                continue
            present = {col["name"] for col in inspector.get_columns(table_name)}
            for column in table.columns:
                if column.name in present:
                    continue
                col_type = column.type.compile(engine.dialect)
                logger.info("Migration: adding %s.%s", table_name, column.name)
                conn.execute(text(f'ALTER TABLE "{table_name}" ADD COLUMN "{column.name}" {col_type}'))


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional session for background work and scripts."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


def reset_engine() -> None:
    """Drop cached engine so a new database path takes effect. Used by tests."""
    global _engine, _SessionFactory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionFactory = None
