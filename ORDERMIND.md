# OrderMind

OrderMind helps a manufacturer answer a sales question before promising anything to a customer. Can we deliver this order on the requested terms, protect commitments we have already made and earn enough contribution margin? If we cannot, what specific change would make the order viable?

The intended user is a sales or planning manager. Show the evidence behind the recommendation and leave the final commitment to that person.

## The factory

Cannelure Ouest is a fictional corrugated packaging company in Casablanca, Morocco. It buys corrugated sheets and converts them into printed boxes. For each request, the team identifies the design, checks finished stock and plans production for the shortfall. Each production batch needs compatible board, ink, adhesive and strapping or banding. It passes through one printing press, one die cutter and one folder-gluer, in that order. Product compatibility and processing speed depend on the machine.

A box on the shelf may already belong to another order. A free machine may be incompatible with the design. A box ready on Friday may miss a Friday delivery because newly made goods can only leave the following day. These distinctions drive the recommendation.

## What we are building

| Milestone | Responsibility |
| --- | --- |
| **0.1 — current** | Evaluate one structured order against the opening factory state. Use deterministic Python functions to check terms, production, transport and margin. |
| 0.2 | Let an AI agent interpret emails and purchase orders, retrieve customer history and contracts, ask for missing information and call the same verified functions to investigate alternatives. |
| 0.3 | Use mathematical optimization to choose among competing orders. Maximize total contribution while allocating shared stock, machine time and transport capacity only once. |
| 1.0 | Give managers a review interface with supporting evidence, comparison of alternatives, approval and a final availability check before any reservation. |

The dataset and partner simulators already exist. Inspect the repository to determine which application components exist. Treat the roadmap as intended scope. Keep model calls, batch optimization and the approval interface outside 0.1.

## Where to look

Locate the extracted `OrderMind_MVP/` folder or `OrderMind_MVP_Data.zip`. The following paths are relative to the dataset root.

- `README.md` explains the simulated clock, assumptions and test cases. The opening snapshot is 7 March 2027 at 08:00 UTC. Use that clock for reproducible tests.
- `01_postgresql/load.sql` creates the `ordermind` schema. Inspect `01_postgresql/data_dictionary.csv`, `pending_orders`, `v_order_context`, `v_available_inventory`, `v_firm_receipts` and `v_free_capacity`. Use the existing schema and preserve the supplied data.
- `02_rag/` contains contracts, policies and product specifications. Use validated structured terms in 0.1. Check the relevant clauses when a rule is unclear.
- `04_external/API.md` documents the local supplier and carrier simulators. Use quote lookups only during evaluation. The raw requests in `03_requests/` are for later intake work. Keep `00_checks/` out of application inputs.

## MVP 0.1 behavior

Expose `evaluate_order(order_id)` through `POST /orders/{order_id}/evaluate`. Suggested stack is Python, PostgreSQL, SQLAlchemy, Pydantic, FastAPI, Docker and pytest. Keep the calculation functions independent of HTTP and reusable by future agents.

1. **Understand the request.** Check product, quantity, customer terms, proposed price, budget, freight basis, destination and deadline. Resolve “same as last order” from the latest delivered design. Interpret “before” as exclusive and “by” as inclusive.
2. **Plan production.** Use available stock after reservations and safety stock. Avoid subtracting these twice. For the shortfall, round up `shortfall / 0.98` once. Apply the bill of materials, dated receipts and supplier offers. Find the earliest compatible slots in order, allowing for setup, maintenance, existing work and overtime approval.
3. **Check delivery.** Round pallets up per shipment. Compare pickup dates, carrier quotes, notice periods, receiving hours and unloading time. Check both the requested deadline and the arrival date.
4. **Calculate contribution.** Use decimal MAD amounts excluding tax. Price the order at the proposed selling price. The buyer’s maximum is a limit. Value finished stock at its recorded cost and charge production only for new units. Include attributable labor, freight and penalties. The normal minimum contribution margin is 15%.
5. **Explain the decision.** Return the recommendation, binding constraints, stock used, production needs, delivery plan, costs, margin, supporting records and required approvals. Recheck any proposed change in price, date or split shipment through the full evaluation.

Use `ACCEPT` when the agreed terms pass, `RENEGOTIATE` for a verified alternative requiring customer agreement, or `REJECT` when no permitted alternative works. Use `NEEDS_CLARIFICATION` for missing customer information and `REVIEW` for uncertainty or an outstanding internal exception. A failed quote service or an inconclusive scheduling search warrants review. Evaluating an order must leave all reservations and external communications unchanged.

## First checks against the opening snapshot

| Order | Expected evidence |
| --- | --- |
| CMD007 | 3,000 boxes from 22,000 free, zero production, three pallets. Freight billed separately. Revenue MAD 11,970, variable cost MAD 8,070 and contribution MAD 3,900 (32.58%). Expected delivery 9 March 2027. Recommend ACCEPT for this isolated evaluation. |
| CMD001 | History H00100 identifies BOX001. The last permitted delivery day is 14 March. For 50,000 boxes, 9,000 free units leave 41,000 to manufacture, requiring 41,837 starts. Check 100 pallets. |
| CMD015, CMD018, CMD021 | Request clarification of the design, freight terms and budget respectively. |

These are test expectations. Derive every result from the underlying records and rules. A single-order recommendation does not guarantee that all 100 pending requests can be accepted together.
