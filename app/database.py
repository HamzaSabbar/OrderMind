"""One read-only, repeatable PostgreSQL snapshot per evaluation."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import URL, Connection, create_engine

from app.config import config

engine = create_engine(
    URL.create(
        "postgresql+psycopg",
        username="om_reader",
        password=config["DB_PASSWORD"],
        host="127.0.0.1",
        port=int(config["DB_PORT"]),
        database="ordermind",
    ),
    connect_args={"connect_timeout": 3, "options": "-c timezone=UTC"},
    pool_pre_ping=True,
)


@contextmanager
def read_snapshot() -> Iterator[Connection]:
    with engine.begin() as connection:
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        yield connection
