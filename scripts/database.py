"""Manage only the native PostgreSQL instance inside this project."""

import os
import secrets
import subprocess
import sys
from pathlib import Path

import psycopg
from dotenv import dotenv_values, set_key
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
PG = LOCAL / "pgdata"
ENV = ROOT / ".env"
ADMIN = LOCAL / "admin-password"
DATA = ROOT / "data/OrderMind_MVP/01_postgresql/load.sql"


def running():
    return (
        subprocess.run(
            ["pg_ctl", "status", "-D", PG], check=False, stdout=subprocess.DEVNULL
        ).returncode
        == 0
    )


def main(action):
    if action == "stop":
        if PG.exists() and running():
            subprocess.run(["pg_ctl", "stop", "-D", PG, "-m", "fast"], check=True)
        return
    if action == "setup":
        LOCAL.mkdir(exist_ok=True)
        if not ENV.exists():
            ENV.write_bytes((ROOT / ".env.example").read_bytes())
        if not dotenv_values(ENV).get("DB_PASSWORD"):
            set_key(ENV, "DB_PASSWORD", secrets.token_urlsafe(32))
        if not PG.exists():
            ADMIN.write_text(secrets.token_urlsafe(32), encoding="ascii")
            subprocess.run(
                [
                    "initdb",
                    "-D",
                    PG,
                    "-U",
                    "postgres",
                    "--auth=scram-sha-256",
                    "--pwfile",
                    ADMIN,
                    "--encoding=UTF8",
                    "--locale=C",
                ],
                check=True,
            )
    config = dotenv_values(ENV)
    port = int(config["DB_PORT"])
    if not (PG / "PG_VERSION").exists():
        raise SystemExit("Run scripts/setup.ps1 first.")
    if not running():
        subprocess.run(
            [
                "pg_ctl",
                "start",
                "-D",
                PG,
                "-l",
                LOCAL / "postgres.log",
                "-o",
                f"-h 127.0.0.1 -p {port}",
                "-w",
            ],
            check=True,
        )
    if action != "setup":
        return
    params = {"host": "127.0.0.1", "port": port, "user": "postgres", "password": ADMIN.read_text()}
    with psycopg.connect(**params, dbname="postgres", autocommit=True) as db:
        if not db.execute("SELECT 1 FROM pg_database WHERE datname='ordermind'").fetchone():
            db.execute("CREATE DATABASE ordermind")
    with psycopg.connect(**params, dbname="ordermind", autocommit=True) as db:
        if not db.execute("SELECT to_regnamespace('ordermind')").fetchone()[0]:
            subprocess.run(
                [
                    "psql",
                    "-X",
                    "-w",
                    "-h",
                    "127.0.0.1",
                    "-p",
                    str(port),
                    "-U",
                    "postgres",
                    "-d",
                    "ordermind",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-f",
                    DATA,
                ],
                env={**os.environ, "PGPASSWORD": params["password"]},
                check=True,
            )
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname='om_reader'").fetchone():
            db.execute("CREATE ROLE om_reader LOGIN")
        db.execute(
            sql.SQL("ALTER ROLE om_reader PASSWORD {}").format(sql.Literal(config["DB_PASSWORD"]))
        )
        db.execute("GRANT USAGE ON SCHEMA ordermind TO om_reader")
        db.execute("GRANT SELECT ON ALL TABLES IN SCHEMA ordermind TO om_reader")
        db.execute("ALTER ROLE om_reader SET default_transaction_read_only = on")
    with psycopg.connect(
        **{**params, "user": "om_reader", "password": config["DB_PASSWORD"]}, dbname="ordermind"
    ) as db:
        for table, expected in [("pg_tables", 23), ("pg_views", 4)]:
            count = db.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE schemaname='ordermind'").format(
                    sql.Identifier(table)
                )
            ).fetchone()[0]
            print(table, count)
            if count != expected:
                raise SystemExit("Unexpected database structure.")
        for name in (
            "pending_orders",
            "v_order_context",
            "v_free_capacity",
            "v_available_inventory",
            "v_firm_receipts",
        ):
            count = db.execute(
                sql.SQL("SELECT count(*) FROM ordermind.{}").format(sql.Identifier(name))
            ).fetchone()[0]
            print(name, count)
            if not count or (name in ("pending_orders", "v_order_context") and count != 100):
                raise SystemExit("Unexpected snapshot contents.")


if __name__ == "__main__":
    main(sys.argv[1])
