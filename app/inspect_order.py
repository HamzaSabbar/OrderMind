"""Inspect a pending order or evaluate its terms without making a commitment."""

import argparse
from datetime import date

from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.services.commercial import assess_order
from app.services.evaluation import evaluate_order
from app.services.financial import evaluate_financial_feasibility
from app.services.inventory import assess_inventory
from app.services.logistics import evaluate_logistics_feasibility
from app.services.procurement import assess_procurement
from app.services.production import evaluate_production_feasibility


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("order_id")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--decision", action="store_true", help="Explain the recommendation and verified changes"
    )
    mode.add_argument(
        "--financial", action="store_true", help="Cost the selected delivery and alternatives"
    )
    mode.add_argument(
        "--logistics", action="store_true", help="Check delivery options and receiving conditions"
    )
    mode.add_argument(
        "--production", action="store_true", help="Schedule production for the original terms"
    )
    mode.add_argument("--procurement", action="store_true", help="Compare verified supply plans")
    parser.add_argument(
        "--required-date", type=date.fromisoformat, help="Materials needed by YYYY-MM-DD"
    )
    mode.add_argument(
        "--inventory", action="store_true", help="Plan stock and dated material draws"
    )
    mode.add_argument(
        "--commercial", action="store_true", help="Check terms and missing information"
    )
    args = parser.parse_args()
    if args.required_date and not args.procurement:
        parser.error("--required-date requires --procurement")
    order = evaluate_order(args.order_id) if args.decision else inspect_stage(args, parser)
    if order is None:
        parser.error(f"Unknown pending order {args.order_id}")
    print(order.model_dump_json(indent=2))


def inspect_stage(args, parser):
    with read_snapshot() as connection:
        factory = FactoryRepository(connection)
        if args.required_date and args.required_date < factory.as_of.date():
            parser.error("--required-date requires a date on or after the snapshot")
        if args.financial:
            return evaluate_financial_feasibility(factory, args.order_id)
        if args.logistics:
            return evaluate_logistics_feasibility(factory, args.order_id)
        if args.production:
            return evaluate_production_feasibility(factory, args.order_id)
        if args.procurement:
            return assess_procurement(factory, args.order_id, args.required_date)
        if args.inventory:
            return assess_inventory(factory, args.order_id)
        if args.commercial:
            return assess_order(factory, args.order_id)
        return factory.get_order_context(args.order_id)


if __name__ == "__main__":
    main()
