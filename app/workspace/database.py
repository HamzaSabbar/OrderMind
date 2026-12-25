"""Workspace connections use a separate login and never use the factory engine."""

from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import URL, create_engine
from sqlalchemy.exc import SQLAlchemyError

from app.config import config


class WorkspaceError(RuntimeError):
    """The operation failed and must not be presented as a successful save."""


@lru_cache
def workspace_engine(database: str = "ordermind"):
    password = config.get("WORKSPACE_DB_PASSWORD")
    if not password:
        raise WorkspaceError("Workspace is not configured. Run python -m scripts.workspace")
    url = URL.create(
        "postgresql+psycopg",
        username="om_workspace",
        password=password,
        database=database,
        host="127.0.0.1",
        port=int(config["DB_PORT"]),
    )
    return create_engine(
        url,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": 5, "options": "-c timezone=UTC -c lock_timeout=5000"},
    )


@contextmanager
def workspace_transaction(*, database="ordermind"):
    """Commit only on successful exit, including all related history records."""
    from app.workspace.repository import WorkspaceRepository

    try:
        with workspace_engine(database).begin() as connection:
            yield WorkspaceRepository(connection)
    except SQLAlchemyError as exc:
        raise WorkspaceError(
            "Workspace transaction failed. Check saved state before retrying."
        ) from exc
