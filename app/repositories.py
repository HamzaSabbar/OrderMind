"""Read-only factory lookups scoped to one caller-owned database transaction."""

from datetime import datetime
from typing import TypeVar

from sqlalchemy import Connection, text

from app.config import SNAPSHOT
from app.schemas import records as r

Row = TypeVar("Row", bound=r.Record)


class FactoryRepository:
    def __init__(self, connection: Connection, as_of: datetime = SNAPSHOT):
        self.connection = connection
        self.as_of = as_of

    def _one(self, model: type[Row], query: str, **params) -> Row | None:
        row = self.connection.execute(text(query), params).mappings().one_or_none()
        return model.model_validate(row) if row is not None else None

    def _many(self, model: type[Row], query: str, **params) -> list[Row]:
        rows = self.connection.execute(text(query), params).mappings()
        return [model.model_validate(row) for row in rows]

    def get_order(self, order_id: str) -> r.Order | None:
        return self._one(
            r.Order, "SELECT * FROM ordermind.pending_orders WHERE order_id=:id", id=order_id
        )

    def get_order_context(self, order_id: str) -> r.OrderContext | None:
        return self._one(
            r.OrderContext,
            """
            SELECT o.*, i.available_quantity AS available_finished_stock
            FROM ordermind.v_order_context o
            LEFT JOIN ordermind.v_available_inventory i
              ON i.item_code=o.product_id AND i.item_type='finished'
            WHERE o.order_id=:id
        """,
            id=order_id,
        )

    def get_customer(self, customer_id: str) -> r.Customer | None:
        return self._one(
            r.Customer, "SELECT * FROM ordermind.customers WHERE customer_id=:id", id=customer_id
        )

    def search_customers(
        self, query: str = "", *, limit: int = 25, offset: int = 0
    ) -> list[r.Customer]:
        """Search literal fragments. Only an explicit ID selects an account."""
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid customer page")
        return self._many(
            r.Customer,
            """
            SELECT * FROM ordermind.customers
            WHERE strpos(lower(customer_id), lower(:q)) > 0
               OR strpos(lower(name), lower(:q)) > 0
               OR strpos(lower(email), lower(:q)) > 0
               OR strpos(lower(city), lower(:q)) > 0
            ORDER BY lower(customer_id)=lower(:q) DESC, name, customer_id
            LIMIT :limit OFFSET :offset
            """,
            q=query.strip(),
            limit=limit,
            offset=offset,
        )

    def get_product(self, product_id: str) -> r.Product | None:
        return self._one(
            r.Product, "SELECT * FROM ordermind.products WHERE product_id=:id", id=product_id
        )

    def search_products(
        self, query: str = "", *, limit: int = 25, offset: int = 0
    ) -> list[r.Product]:
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid product page")
        return self._many(
            r.Product,
            """
            SELECT * FROM ordermind.products
            WHERE strpos(lower(product_id), lower(:q)) > 0
               OR strpos(lower(name), lower(:q)) > 0
            ORDER BY product_id LIMIT :limit OFFSET :offset
            """,
            q=query.strip(),
            limit=limit,
            offset=offset,
        )

    def get_customer_pricing(self, customer_id: str, product_id: str) -> r.Pricing | None:
        return self._one(
            r.Pricing,
            """
            SELECT * FROM ordermind.customer_pricing
            WHERE customer_id=:customer AND product_id=:product
        """,
            customer=customer_id,
            product=product_id,
        )

    def get_contract_constraints(self, customer_id: str) -> r.Contract | None:
        return self._one(
            r.Contract,
            """
            SELECT * FROM ordermind.contract_constraints
            WHERE customer_id=:id AND validation_status='validated'
        """,
            id=customer_id,
        )

    def get_order_history(self, customer_id: str) -> list[r.History]:
        return self._many(
            r.History,
            """
            SELECT * FROM ordermind.order_history
            WHERE customer_id=:id AND order_date<=:day
            ORDER BY order_date DESC, history_id DESC
        """,
            id=customer_id,
            day=self.as_of.date(),
        )

    def get_receiving_site(self, customer_id: str) -> r.ReceivingSite | None:
        return self._one(
            r.ReceivingSite,
            "SELECT * FROM ordermind.receiving_sites WHERE customer_id=:id",
            id=customer_id,
        )

    def get_available_inventory(self, item_code: str) -> r.Inventory | None:
        return self._one(
            r.Inventory,
            "SELECT * FROM ordermind.v_available_inventory WHERE item_code=:id",
            id=item_code,
        )

    def get_inventory_bins(self, item_code: str) -> list[r.InventoryBin]:
        # Aggregate holds before joining so each bin's safety floor is applied once.
        return self._many(
            r.InventoryBin,
            """
            WITH holds AS (
                SELECT resource_id, sum(reserved_quantity) AS reserved
                FROM ordermind.resource_reservations GROUP BY resource_id
            )
            SELECT i.item_id, i.bin_code, coalesce(i.product_id,i.material_id) AS item_code,
                   i.item_type, i.unit, i.unit_cost, i.physical_quantity, i.safety_stock,
                   coalesce(h.reserved,0) AS reserved_quantity,
                   i.physical_quantity-i.safety_stock-coalesce(h.reserved,0) AS available_quantity
            FROM ordermind.inventory i LEFT JOIN holds h ON i.item_id=h.resource_id
            WHERE coalesce(i.product_id,i.material_id)=:id ORDER BY i.item_id
        """,
            id=item_code,
        )

    def get_firm_receipts(self, material_id: str) -> list[r.Receipt]:
        return self._many(
            r.Receipt,
            """
            SELECT * FROM ordermind.v_firm_receipts WHERE material_id=:id AND unallocated>0
            ORDER BY expected_arrival_date, purchase_order_id
        """,
            id=material_id,
        )

    def get_bill_of_materials(self, product_id: str) -> list[r.Ingredient]:
        return self._many(
            r.Ingredient,
            """
            SELECT * FROM ordermind.bill_of_materials WHERE product_id=:id ORDER BY material_id
        """,
            id=product_id,
        )

    def get_production_routing(self, product_id: str) -> list[r.Route]:
        return self._many(
            r.Route,
            """
            SELECT r.*, m.status, m.hourly_cost
            FROM ordermind.production_routing r JOIN ordermind.machines m USING(machine_id)
            WHERE r.product_id=:id ORDER BY r.operation_sequence, r.machine_id
        """,
            id=product_id,
        )

    def get_machine_availability(self, machine_id: str) -> list[r.FreeSlot]:
        return self._many(
            r.FreeSlot,
            """
            SELECT * FROM ordermind.v_free_capacity WHERE machine_id=:id
            ORDER BY work_date, start_time, end_time
        """,
            id=machine_id,
        )

    def get_machine_schedule(self, machine_id: str) -> list[r.ScheduledSlot]:
        return self._many(
            r.ScheduledSlot,
            """
            SELECT s.*, c.product_id FROM ordermind.machine_schedule s
            LEFT JOIN ordermind.confirmed_orders c ON c.order_id=s.assigned_order
            WHERE s.machine_id=:id ORDER BY s.work_date, s.start_time, s.slot_id
        """,
            id=machine_id,
        )

    def get_setup_times(self, machine_id: str, product_id: str | None = None) -> list[r.SetupTime]:
        return self._many(
            r.SetupTime,
            """
            SELECT * FROM ordermind.setup_times WHERE machine_id=:id
              AND (CAST(:product AS text) IS NULL OR previous_product=:product OR next_product=:product)
            ORDER BY previous_product, next_product
        """,
            id=machine_id,
            product=product_id,
        )

    def get_production_costs(self) -> list[r.ProductionCost]:
        return self._many(
            r.ProductionCost, "SELECT * FROM ordermind.production_costs ORDER BY operation"
        )

    def get_business_rules(self) -> list[r.BusinessRule]:
        return self._many(
            r.BusinessRule,
            """
            SELECT * FROM ordermind.business_rules WHERE effective_date<=:day ORDER BY rule_id
        """,
            day=self.as_of.date(),
        )
