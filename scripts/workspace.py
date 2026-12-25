"""Provision the project-local workspace and run its Alembic upgrades."""

import secrets
from pathlib import Path

from alembic import command
from alembic.config import Config
from dotenv import dotenv_values, set_key
from psycopg import sql
from sqlalchemy import URL, create_engine
from sqlalchemy.pool import NullPool

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / ".env"
LOCAL = ROOT / ".local"


def admin_engine(database):
    settings = dotenv_values(ENV)
    url = URL.create(
        "postgresql+psycopg",
        username="postgres",
        password=(LOCAL / "admin-password").read_text(encoding="ascii"),
        host="127.0.0.1",
        port=int(settings["DB_PORT"]),
        database=database,
    )
    return create_engine(
        url, poolclass=NullPool, hide_parameters=True, connect_args={"connect_timeout": 5}
    )


def verify_cluster(connection):
    directory = connection.exec_driver_sql("SHOW data_directory").scalar_one()
    if Path(directory).resolve() != (LOCAL / "pgdata").resolve():
        raise RuntimeError("Expected the project-local OrderMind PostgreSQL cluster")


def prepare_writer():
    with admin_engine("postgres").begin() as connection:
        verify_cluster(connection)
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(1101001)")
        role = connection.exec_driver_sql("""
            SELECT rolcanlogin AND NOT (rolsuper OR rolcreatedb OR rolcreaterole
                OR rolreplication OR rolbypassrls)
                AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=pg_roles.oid)
            FROM pg_roles WHERE rolname='om_workspace'
        """).scalar_one_or_none()
        password = dotenv_values(ENV).get("WORKSPACE_DB_PASSWORD")
        if role is not None:
            if not role or not password:
                raise RuntimeError("Check the existing writer role and local workspace credential")
            return
        if not password:
            password = secrets.token_urlsafe(32)
            set_key(ENV, "WORKSPACE_DB_PASSWORD", password)
        with connection.connection.driver_connection.cursor() as cursor:
            cursor.execute(
                sql.SQL("CREATE ROLE om_workspace LOGIN PASSWORD {}").format(sql.Literal(password))
            )


def migrate(database="ordermind"):
    with admin_engine(database).begin() as connection:
        verify_cluster(connection)
        connection.exec_driver_sql("SELECT pg_advisory_xact_lock(1101002)")
        connection.exec_driver_sql("CREATE SCHEMA IF NOT EXISTS workspace AUTHORIZATION postgres")
        connection.exec_driver_sql("REVOKE ALL ON SCHEMA workspace FROM PUBLIC")
        connection.exec_driver_sql("GRANT USAGE ON SCHEMA workspace TO om_workspace")
        config = Config()
        config.set_main_option("script_location", str(ROOT / "migrations"))
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        return connection.exec_driver_sql(
            "SELECT version_num FROM workspace.alembic_version"
        ).scalar_one()


def main():
    prepare_writer()
    revision = migrate()
    # Load runtime credentials only after first-time provisioning.
    from app.workspace.database import workspace_engine

    with workspace_engine().connect() as connection:
        connection.exec_driver_sql("SELECT id FROM workspace.order_drafts LIMIT 0")
    print(f"Workspace ready at {revision} with om_workspace")


if __name__ == "__main__":
    main()
