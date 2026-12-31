"""Alembic migration environment for PowerWise.

Loads SQLAlchemy metadata from app.models without opening any database connection
at module import time. Supports offline SQL generation (--sql) and online execution
for PostgreSQL (primary) and SQLite (isolated tests).
"""

from __future__ import annotations

from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.core.config import get_settings, normalize_database_url
import app.models  # noqa: F401 - registers all 37 ORM tables on Base.metadata
from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_database_url(*, offline: bool) -> str:
    """Resolve DATABASE_URL strictly from environment/settings (no hardcoded secrets)."""
    explicit_override = os.environ.get("ALEMBIC_DATABASE_URL", "").strip()
    if explicit_override:
        return normalize_database_url(explicit_override)

    configured = config.get_main_option("sqlalchemy.url", "").strip()
    if configured:
        return normalize_database_url(configured)

    settings = get_settings()
    if settings.is_database_configured:
        return normalize_database_url(settings.database_url)

    if offline:
        # Allows `alembic upgrade head --sql` on PostgreSQL dialect without live DB credentials.
        return "postgresql+psycopg://"

    raise RuntimeError(
        "DATABASE_URL is not configured. Set DATABASE_URL (or ALEMBIC_DATABASE_URL) "
        "in backend/.env or the environment before running online Alembic migrations."
    )


def run_migrations_offline() -> None:
    """Generate SQL scripts without establishing a database connection."""
    url = _resolve_database_url(offline=True)
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        render_as_batch=url.startswith("sqlite"),
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against an active database connection."""
    url = _resolve_database_url(offline=False)
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = url

    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        connect_args=connect_args,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            render_as_batch=connection.dialect.name == "sqlite",
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
