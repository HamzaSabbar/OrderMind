"""Live smoke tests. Run after scripts/start.ps1."""

from datetime import UTC, datetime

import httpx
from sqlalchemy import text

from app.config import config
from app.database import read_snapshot
from app.schemas.evaluation import SupplierQuote, TransportQuote


def test_snapshot():
    with read_snapshot() as connection:
        assert connection.scalar(text("SHOW transaction_isolation")) == "repeatable read"
        assert connection.scalar(text("SHOW transaction_read_only")) == "on"
        assert connection.scalar(text("SELECT count(*) FROM ordermind.pending_orders")) == 100
        assert (
            connection.scalar(
                text(
                    "SELECT available_quantity FROM ordermind.v_available_inventory WHERE item_code='BOX005'"
                )
            )
            == 22000
        )


def test_factory_reader_cannot_write():
    with read_snapshot() as connection:
        assert connection.scalar(text("SELECT current_user")) == "om_reader"
        assert not connection.scalar(
            text("""
            SELECT EXISTS (
                SELECT FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname IN ('ordermind', 'workspace')
                  AND c.relkind IN ('r','p','v','m')
                  AND has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
            )
        """)
        )
        assert not connection.scalar(
            text("""
            SELECT EXISTS (
                SELECT FROM pg_namespace WHERE nspname IN ('ordermind', 'workspace')
                AND has_schema_privilege(oid, 'CREATE')
            )
        """)
        )


def test_api():
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=15) as client:
        assert client.get("/docs").status_code == 200
        result = client.get("/health").raise_for_status().json()
        assert result["status"] == "ok"
        assert datetime.fromisoformat(result["snapshot"]) == datetime(2027, 3, 7, 8, tzinfo=UTC)


def test_quotes():
    with httpx.Client(trust_env=False, timeout=10) as client:
        offers = (
            client.get(
                config["SUPPLIER_URL"] + "/get_supplier_availability",
                params={"material_id": "P01", "quantity": 10000, "required_date": "2027-03-10"},
            )
            .raise_for_status()
            .json()
        )
        quotes = [SupplierQuote.model_validate(row) for row in offers]
        assert any(q.supplier_id == "SUP001" and q.total_cost == 41500 for q in quotes)
        lanes = (
            client.get(
                config["TRANSPORT_URL"] + "/get_transport_quotes",
                params={
                    "origin": "Casablanca",
                    "destination": "Fez",
                    "pallets": 3,
                    "customer_id": "C007",
                    "pickup_date": "2027-03-08",
                    "delivery_before": "2027-03-10",
                },
            )
            .raise_for_status()
            .json()
        )
        transport = [TransportQuote.model_validate(row) for row in lanes]
        assert any(q.expected_arrival.isoformat() == "2027-03-09" for q in transport)
