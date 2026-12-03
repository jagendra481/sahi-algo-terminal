"""SQLAlchemy database engine and session management (SQLite dev / PostgreSQL prod)."""

from __future__ import annotations

from pathlib import Path
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Declarative base for all ORM tables."""


_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def init_db_engine(database_url: str) -> AsyncEngine:
    """Initialize the SQLAlchemy async engine for SQLite or PostgreSQL."""
    global _engine, _session_factory
    if database_url.startswith("sqlite"):
        # Ensure parent directory exists for file-based SQLite
        db_part = database_url.split("///", 1)[-1]
        if db_part and db_part != ":memory:":
            Path(db_part).parent.mkdir(parents=True, exist_ok=True)
        _engine = create_async_engine(database_url, echo=False, future=True)
    else:
        _engine = create_async_engine(
            database_url,
            echo=False,
            future=True,
            pool_pre_ping=True,
            pool_size=10,
            max_overflow=20,
        )
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False, class_=AsyncSession)
    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return initialized session factory."""
    if _session_factory is None:
        raise RuntimeError("Database engine not initialized. Call init_db_engine() first.")
    return _session_factory


async def create_all_tables() -> None:
    """Create database tables if they do not exist."""
    if _engine is None:
        raise RuntimeError("Database engine not initialized.")
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding an async database session."""
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def dispose_db() -> None:
    """Dispose the database engine on shutdown."""
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
        _engine = None
        _session_factory = None
