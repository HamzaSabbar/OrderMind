# OrderMind

**Order feasibility and commercial decision support for packaging manufacturers**

Can the factory deliver 15,000 boxes to Tangier before Friday, include freight
in the buyer's price, and still earn a 15% contribution margin? OrderMind
checks the request against stock, material availability, machine schedules,
carrier quotes and commercial rules. If the original terms fail, it looks
for a revised offer the factory can support.

**Available today** · A local browser workspace for entering orders, checking
feasibility, inspecting costs and production timelines, and comparing saved
scenarios. The intake agent runs in offline tests. Live AI is disabled.

[Quick start](#quick-start) · [Four agents](#four-commercial-agents) · [Architecture](#architecture) · [Validation](#validation) · [Technical guide](#technical-guide)

## Four commercial agents

The full product design gives a commercial manager one assistant with four
specialized workflows. Each agent has a distinct job and a point where the
manager takes over.

| Agent | What the manager asks | What the workflow provides | Implementation |
| --- | --- | --- | --- |
| **Order intake** | “They want the same design as last time. Which SKU is that?” | English or French request fields, source evidence, buyer selection and verified design history | Offline orchestration and tools implemented. Live extraction and assisted browser entry pending. |
| **Commercial negotiation** | “What can we offer if Friday is fixed?” | Options ranked against the buyer's priorities, with each offer checked by the decision engine | Agent planned. The engine already evaluates alternatives and the browser compares scenarios. |
| **Contract and policy investigation** | “Which clause governs this discount?” | Applicable clauses with document versions, dates and source references | Agent planned. Structured commercial rules are active and sample documents are included. |
| **Commercial follow-up** | “Draft a reply explaining the revised offer.” | A clarification, counteroffer or internal approval request for the manager to review | Agent planned. No automatic sending. |

### How the four agents work together

Consider a buyer asking for the previous design, delivered to Tangier before
19 March, with a ceiling of 10 MAD per box including freight. In the target
workflow, intake flags the missing year and waits for the manager to select
the buyer. The engine checks the confirmed request. Negotiation explores
which terms can change, and contract investigation shows the clauses that
apply. Follow-up drafts the reply using the verified offer. The manager
decides what to promise and what to send.

See the [agent implementation plan](docs/agent-implementation-plan.md) for
permissions, evaluation criteria and delivery stages.

## Architecture

```mermaid
flowchart TD
    Manager["Commercial manager"] --> UI["Browser workspace"]
    UI --> API["FastAPI and Pydantic"]
    API --> Engine["Deterministic order evaluation"]
    API --> Workspace[("PostgreSQL workspace")]
    Engine --> Factory[("Read-only factory snapshot")]
    Engine --> Partners["Supplier and carrier simulators"]
    Engine --> Result["Recommendation, evidence and alternatives"]
    Result --> UI
    Offline["Scripted model"] --> Agent["Intake orchestrator"]
    Agent --> Tools["Controlled read tools"]
    Tools --> Evidence["Evidence and clarification checks"]
    Evidence -. "Planned assisted entry" .-> UI
```

| Layer | Technology and responsibility |
| --- | --- |
| Browser | Jinja2, HTML, CSS, JavaScript and SVG for intake, timelines and comparison |
| Application | Python 3.11, FastAPI, Uvicorn and Pydantic for HTTP routes and validated requests |
| Planning | Python services for material requirements, scheduling, logistics and financial calculations with decimal arithmetic |
| Storage | PostgreSQL 18, SQLAlchemy, Psycopg and Alembic with separate factory and workspace roles |
| Integrations | HTTPX for simulated supplier and transport quotes |
| AI workflow | Asyncio, structured tool calls, a provider-neutral adapter and a scripted model for repeatable tests |
| Verification | Pytest, Playwright and Ruff |

The engine returns **ACCEPT**, **RENEGOTIATE**, **REJECT**, **REVIEW** or
**NEEDS_CLARIFICATION**. A feasible first order for a prospect still requires
commercial approval. Preview creates no saved records. Saving an evaluation
preserves the request version and the evidence behind the recommendation.

## Quick start

Use Windows PowerShell with Git, Python 3.11 and PostgreSQL 18 command-line
tools on PATH. Setup creates a dedicated local database and loads the
fictional factory. No Docker or model key is required.

```powershell
git clone https://github.com/HamzaSabbar/OrderMind.git
Set-Location OrderMind
.\scripts\setup.ps1
.\scripts\start.ps1
```

Open the [dashboard](http://127.0.0.1:8000/), [new order form](http://127.0.0.1:8000/intake)
or [API documentation](http://127.0.0.1:8000/docs). Keep the terminal open.

**Try a sample order.** Choose customer C007 and product BOX005, set 3,000
boxes for Fez by 19 March 2027, and enter a 4.35 MAD ceiling with freight
included. Select automatic pricing and preview. The [release assessment](reports/mvp-0.1.1/release.md)
records a proposed price of 4.12 MAD per box and a 31.62% contribution margin.

## Validation

The sample factory contains 100 requests for 1,608,000 boxes. Each evaluation
starts from the same 7 March 2027 snapshot. Comparing two feasible orders
does not establish that the factory can fulfill them together. The application
does not reserve stock, book transport or commit production.

With the local services running, open a second PowerShell window in the project directory.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check app scripts tests migrations
```

The Phase 4 regression run passed 318 tests, including 28 offline agent tests.
The scripted model exercises tool permissions, timeouts and manual fallback.
Live model accuracy, operating cost and time savings still require a pilot.

## Technical guide

OrderMind runs locally on Windows with Python 3.11 and the PostgreSQL 18 command-line
tools on PATH. Use PowerShell from the repository root.

The [commercial AI implementation plan](docs/agent-implementation-plan.md)
describes the proposed work after MVP 0.1.1 and the acceptance tests for
each workflow.

## MVP 0.1.2 · Intake benchmark

See the [Phase 1 baseline and timing exercise](reports/mvp-0.1.2/baseline.md)
for offline scoring, the manual worksheet and the limits of the current evidence.
The [review contract](docs/intake-review.md), [controlled tools](docs/intake-tools.md)
and [offline intake workflow](docs/intake-agent.md) are internal services.
The browser still uses manual intake. No live model is enabled.

## MVP 0.1.1 workspace

The [architecture and compatibility notes](docs/mvp-0.1.1-architecture.md)
describe the validated 0.1 behavior and Phase 2 persistence layer. Existing
installations with the project database running can upgrade from 0.1 with
the following commands. New installations use First setup below.

```powershell
.\.venv\Scripts\python.exe scripts/install_dependencies.py
.\.venv\Scripts\python.exe -m scripts.workspace
```

The workspace command provisions the local `om_workspace` login and applies
Alembic migrations inside the `workspace` schema. It is safe to rerun. It
does not reload factory data. Restart Python clients after initial setup
so they load the new credential. Stored-order evaluation remains read-only.
The local [intake API](http://127.0.0.1:8000/docs) also supports workspace saves.

Run the repository tests with PostgreSQL available. The second command
checks migration and persistence using a disposable database in the project
cluster. It needs the project setup credentials and removes its own test
database afterward. It leaves your working drafts untouched.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_workspace.py
.\.venv\Scripts\python.exe -m scripts.check_workspace
```

With the local services running, use the following focused checks to compare
all 100 stored decisions with the fixed reference and verify reader permissions.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_decision.py::test_all_stored_orders_match_mvp_0_1 tests/test_infrastructure.py::test_factory_reader_cannot_write
```

The full suite also runs these checks. The Phase 11 acceptance command
compares the live HTTP results with the same reference before writing reports.

## Structured requests and drafts (MVP 0.1.1 Phase 3)

The Python entry points in `app.services.evaluation` use the same decision
engine. `evaluate_order("CMD007")` still loads a pending order. To try an
independent request, run the following Python from the project root with
the database and both simulators running.

```python
from app.services.evaluation import evaluate_request

request = {
    "order_id": "DEMO-001",
    "customer": {"type": "EXISTING", "customer_id": "C007"},
    "product": {"resolution": "EXPLICIT", "product_id": "BOX005"},
    "quantity": 3000,
    "commercial": {
        "max_unit_price": "4.35",
        "proposed_unit_price": "3.99",
        "currency": "MAD",
        "pricing_mode": "MANUAL",
        "shipping_included": False,
    },
    "delivery": {
        "destination": "Fez",
        "deadline": "2027-03-19",
        "deadline_type": "BY",
    },
}
result = evaluate_request(request)
print(result.order_id, result.recommendation, result.model_dump(mode="json")["margin_ratio"])
```

Expected output is `DEMO-001 ACCEPT 32.58`. This call never saves an order.
The optional label defaults to `DIRECT`. An ID that matches an existing
pending order has no special meaning here. Use `PREVIOUS_ORDER` without a
SKU to resolve the buyer's latest eligible design. `BEFORE` excludes the
specified calendar day and `BY` includes it. The default received timestamp
is the opening factory snapshot. Send prices as decimal strings in MAD
excluding tax. New freight-inclusive requests use the verified delivery cost
for their discount checks. Stored orders keep their original freight allowance.

For a saved draft, pass its UUID or detached `DraftSnapshot` to
`evaluate_draft`. The workspace buyer and site links determine identity.
The payload contains the product, quantity, commercial and delivery blocks
above, without `customer` or `order_id`. The following example **saves a new
draft** using the request above. The evaluation itself does not write history.

```python
from app.services.evaluation import evaluate_draft
from app.workspace.database import workspace_transaction

with workspace_transaction() as repo:
    draft = repo.create_draft(
        {k: v for k, v in request.items() if k not in ("customer", "order_id")},
        customer_id="C007",
    )

result = evaluate_draft(draft.id)
print(result.order_id, result.recommendation)
```

Drafts can remain incomplete in storage. Evaluation needs an integer
quantity, deadline and deadline type. Malformed inputs raise validation
errors. Missing business terms such as the budget or freight basis trigger
clarification. The same nested input works at `POST /api/requests/evaluate`.

## Buyers and first orders (MVP 0.1.1 Phase 4)

Search the factory by ID, company name, city or email. Select a specific
account to load its contract, registered site and delivered orders.
Search products by SKU or name. Both searches use literal text and accept
`limit` and `offset` for paging.

```python
from app.database import read_snapshot
from app.repositories import FactoryRepository
from app.schemas.request import ExistingCustomer
from app.services.buyers import resolve_buyer, resolve_factory_price

with read_snapshot() as db:
    factory = FactoryRepository(db)
    buyer = factory.search_customers("C007")[0]
    product = factory.search_products("BOX005")[0]
    profile = resolve_buyer(factory, ExistingCustomer(customer_id=buyer.customer_id))
    price = resolve_factory_price(factory, profile, product)
    print(buyer.name, price.source, price.starting_price)
```

For the example above, the negotiated rate is 3.99 MAD. For a prospect,
the same product starts at its standard rate of 4.09 MAD. Try this
independent first order from the project root with the local services running.

```python
from app.services.evaluation import evaluate_request

first_order = {
    "customer": {"type": "PROSPECT", "company_name": "Example buyer"},
    "product": {"product_id": "BOX005"},
    "quantity": 3000,
    "commercial": {
        "max_unit_price": "4.35", "pricing_mode": "AUTOMATIC", "shipping_included": False,
    },
    "delivery": {
        "destination": "Fez", "deadline": "2027-03-19", "deadline_type": "BY",
        "receiving_site": {
            "address": "Example warehouse, Fez", "receiving_days": [1, 2, 3, 4, 5, 6],
            "opens_at": "09:00", "closes_at": "16:00", "unloading_minutes": 90,
            "max_pallets_per_drop": 32, "appointment_required": True, "notice_hours": 24,
            "vehicle_restrictions": ["Tail lift required"],
        },
    },
}
result = evaluate_request(first_order)
print(result.recommendation, result.expected_delivery, result.model_dump(mode="json")["margin_ratio"])
print(result.required_approvals)
```

Expect `REVIEW 2027-03-09 34.23` and commercial approval for the first order.
This example saves nothing. The carrier simulator quotes by city. OrderMind
checks the supplied receiving conditions locally. Remove `receiving_site`
to see stock and manufacturing results with questions about the new site and no margin.
An empty vehicle restrictions list explicitly permits any vehicle.

Use `repo.create_prospect`, `repo.search_prospects`, `repo.get_prospect` and
`repo.update_prospect` within a workspace transaction to manage saved profiles.
For a saved draft, link the prospect and site by their UUIDs. See the
[workspace example](docs/mvp-0.1.1-architecture.md#using-the-repositories).

| Product input | Treatment |
| --- | --- |
| `{"product_id":"BOX005"}` | Check the catalog. Unknown codes require technical review. |
| `{"resolution":"PREVIOUS_ORDER"}` | Use the latest eligible delivery for this account. |
| `{"resolution":"HISTORY","history_id":"H00698"}` | Verify that specific delivery for C007 and use BOX024. |
| `{"resolution":"CUSTOM","description":"New die layout"}` | Require technical review before planning. |
| `{"resolution":"UNRESOLVED"}` | Ask which design the customer means. |

Automatic prices cover both delivery arrangements. A manual proposed price
still goes through the discount and margin checks.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_buyers.py
```

## Additional delivery sites and partial results (MVP 0.1.1 Phase 5)

Each request uses one receiving site. A customer can have several saved
sites. An order for the registered city uses the registered site unless you
select a saved site or provide new receiving conditions. A new city needs
its own conditions. An empty inline object also selects a new site.

This read-only example uses a second location for C007, whose registered
site is in Fez. Run it with the local database and simulators running.

```python
from app.services.evaluation import evaluate_request

conditions = {
    "address": "Example warehouse", "receiving_days": [1, 2, 3, 4, 5, 6],
    "opens_at": "08:00", "closes_at": "18:00", "unloading_minutes": 60,
    "max_pallets_per_drop": 32, "appointment_required": True,
    "vehicle_restrictions": [],
}
order = {
    "customer": {"type": "EXISTING", "customer_id": "C007"},
    "product": {"product_id": "BOX005"}, "quantity": 23000,
    "commercial": {
        "max_unit_price": "4.35", "pricing_mode": "AUTOMATIC", "shipping_included": False,
    },
    "delivery": {
        "destination": "Agadir", "deadline": "2027-03-19",
        "deadline_type": "BY", "receiving_site": conditions,
    },
}
partial = evaluate_request(order)
print(partial.recommendation, partial.questions, partial.production_starts)
conditions["notice_hours"] = 24
complete = evaluate_request(order)
print(complete.recommendation, complete.expected_delivery, complete.model_dump(mode="json")["margin_ratio"])
```

The first call asks only for appointment notice and reports 1,021 production
starts. The second returns `ACCEPT 2027-03-13 32.34` for the opening snapshot.

| Situation | What the caller receives |
| --- | --- |
| Missing address, receiving window, unloading or access details | `NEEDS_CLARIFICATION` with field names and questions |
| Complete site with no matching carrier quote or a carrier failure | `REVIEW` with `UNVERIFIED_ROUTE` and any service error |
| Access rule the simulator cannot check | `REVIEW` with `UNSUPPORTED_VEHICLE_RESTRICTION` |
| Verified shipment | Ordinary commercial, scheduling and margin checks, including first-order approval |

When delivery is unknown, inspect available stock, manufacturing quantity,
production starts and the schedule. Delivery date, costs and margin remain
unknown. A schedule is provisional and reserves nothing. The carrier checks
city routes. Street addresses are collected for the site and are not independently verified.

Use weekdays 1 through 7 for Monday through Sunday and local times on the
factory clock. Unloading must fit within one receiving day. Supply
`notice_hours` when an appointment is required. Use an empty list to confirm
no vehicle restrictions. Supported entries are `Tail lift required`,
`Covered vehicles only`, `Rear unloading only`, `No articulated trucks` and
`Pallet label required`.

For a saved location, use `repo.list_sites(customer_id="C007")` or
`repo.list_sites(prospect_id=buyer.id)` inside a workspace transaction.
After leaving the transaction, call `evaluate_request(order, site_id=site.id)`
with the inline `receiving_site` removed. The city may be omitted or must
match. Drafts use their own `site_id` link. Selecting a site owned by another
buyer or mixing saved and inline conditions raises an error before planning.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_sites.py
```

## Automatic quotations and manual overrides (MVP 0.1.1 Phase 6)

Use `pricing_mode="AUTOMATIC"` without a proposed unit price for a new
request or draft. A manual price is the final price on the selected freight
basis. Use `pricing_mode="MANUAL"` and provide `proposed_unit_price`. The
default mode remains manual. Prices are MAD per box, excluding tax.

This example uses C007's registered site and a verified carrier quote.
It does not save the order or reserve a shipment.

```python
from app.services.evaluation import evaluate_request

order = {
    "customer": {"type": "EXISTING", "customer_id": "C007"},
    "product": {"product_id": "BOX005"},
    "quantity": 3000,
    "commercial": {
        "pricing_mode": "AUTOMATIC", "shipping_included": True, "max_unit_price": "4.35",
    },
    "delivery": {"destination": "Fez", "deadline": "2027-03-19", "deadline_type": "BY"},
}
result = evaluate_request(order)
print(result.recommendation, result.proposed_unit_price, result.model_dump(mode="json")["margin_ratio"])
print(result.quotation.model_dump(mode="json"))

order["commercial"].update(pricing_mode="MANUAL", proposed_unit_price="3.81")
override = evaluate_request(order)
print(override.recommendation, override.quotation.effective_factory_unit_price, override.required_approvals)
```

| Opening snapshot | Amount |
| --- | ---: |
| Negotiated factory price | 3.99 MAD |
| Carrier quote TQ0007 for 3,000 boxes | 381.83 MAD |
| Freight allowance per box, rounded up once | 0.13 MAD |
| Suggested unit price including delivery | 4.12 MAD |
| Revenue at the suggested price | 12,360.00 MAD |
| Finished stock plus actual freight | 8,451.83 MAD |
| Contribution margin | 31.62% |

The automatic result is `ACCEPT`. The 3.81 MAD override leaves 3.68 MAD
after removing the freight allowance. This falls below the 3.69 MAD
discount floor and requires commercial director approval. At 3.82 MAD
the factory component meets the threshold exactly.

- A verified negotiated rate takes precedence. Otherwise a new request
  starts from the SKU standard. A corrupt rate still requires investigation.
- For delivery included, add all shipment charges, divide by the order
  quantity and round up to one centime. Only the actual total carrier cost
  is deducted from margin. Separately billed freight stays outside the sale
  and its contribution calculation.
- The initial quote is independent of the buyer's ceiling. Check
  `result.alternatives` for revised offers and their own `quotation` values.
  Carrier, dates, amounts, discount authority and margin are rechecked.
- Without a verified delivery, an automatic inclusive price stays unknown.
  A manual entry remains visible. Neither produces a final margin without
  a costed plan. Early validation errors can return before a quotation exists.
- The stored-order API and CLI retain the original 0.1 behavior. Re-entering
  a stored order as a new request can change its approvals because current
  freight is used for the factory discount check.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_quotation.py
```

## Intake and history API (MVP 0.1.1 Phase 7)

Start the local services with `.\scripts\start.ps1` if needed. Open
[the interactive API documentation](http://127.0.0.1:8000/docs) and expand
`POST /api/requests/evaluate` under Evaluation. Select a sample, choose
**Try it out** and **Execute**. Both samples are read-only.

| Sample | Expected result |
| --- | --- |
| Registered customer, automatic price including delivery | `ACCEPT` at 4.12 MAD per box with 31.62% margin |
| New prospect, missing appointment notice | `NEEDS_CLARIFICATION`, 1,021 production starts and a question about notice hours |

The application binds to the local computer and has no login or user-level
access controls. Keep this development service local. All workspace records
are shared by clients using this installation.

### Endpoint reference

All paths below use the prefix `http://127.0.0.1:8000/api`. The original
`GET /health` and `POST /orders/{order_id}/evaluate` keep their original paths.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/customers`, `/products`, `/prospects` | Search using `q`, `limit` and `offset` |
| GET | `/customers/{customer_id}` | Account, validated contract, registered receiving site and delivered designs |
| GET | `/products/{product_id}`, `/customers/{customer_id}/prices/{product_id}` | Product details and factory rate |
| POST | `/prospects`, `/sites`, `/drafts` | Create an editable workspace record |
| GET, PATCH | `/prospects/{id}`, `/sites/{id}`, `/drafts/{id}` | Read or edit one record |
| GET | `/sites` | Supply either `customer_id` or `prospect_id` |
| GET | `/drafts` | Browse recent drafts |
| POST | `/requests/evaluate` | Evaluate a structured request without saving. Optional `site_id` query parameter |
| POST | `/drafts/{id}/preview` | Read-only draft evaluation with optional `expected_revision` query parameter |
| POST | `/drafts/{id}/evaluate` | Evaluate and save a version, result and optional scenario link |
| GET | `/evaluations`, `/evaluations/{id}` | Browse results, optionally filtered by `draft_id`, or open one result |
| GET | `/drafts/{id}/versions`, `/versions/{id}` | Reopen frozen inputs and the factory evidence used during evaluation |
| GET | `/evaluations/{id}/scenarios` | Find linked child evaluations and the changes for each |

Paginated lists default to 25 rows and allow up to 100 per page. A PATCH
must include `expected_revision` and at least one changed field. A supplied
`payload` or `conditions` object replaces the full previous object. Keep
buyer and site IDs outside the draft payload. Only explicit evaluation
saves write history. The server computes the result and scenario changes.

### Save a draft and a revised offer

The following PowerShell example **creates one real workspace draft and two
saved evaluations**. Use the Swagger preview above for a read-only check.

```powershell
$api = "http://127.0.0.1:8000/api"
$json = "application/json"
$payload = @{
    product = @{ product_id = "BOX005" }
    quantity = 3000
    commercial = @{ pricing_mode = "AUTOMATIC"; max_unit_price = "4.35"; shipping_included = $true }
    delivery = @{ destination = "Fez"; deadline = "2027-03-19"; deadline_type = "BY" }
}
$body = @{ customer_id = "C007"; payload = $payload } | ConvertTo-Json -Depth 8
$draft = Invoke-RestMethod -Method Post -Uri "$api/drafts" -ContentType $json -Body $body
$url = "$api/drafts/$($draft.id)"
$preview = Invoke-RestMethod -Method Post -Uri "$url/preview"
$preview | Select-Object recommendation, proposed_unit_price, margin_ratio
$save = @{ expected_revision = $draft.revision; request_id = [guid]::NewGuid().ToString() } | ConvertTo-Json
$original = Invoke-RestMethod -Method Post -Uri "$url/evaluate" -ContentType $json -Body $save

$payload.commercial.max_unit_price = "4.00"
$edit = @{ expected_revision = $draft.revision; payload = $payload } | ConvertTo-Json -Depth 8
$updated = Invoke-RestMethod -Method Patch -Uri $url -ContentType $json -Body $edit
$next = @{
    expected_revision = $updated.revision
    request_id = [guid]::NewGuid().ToString()
    parent_evaluation_id = $original.id
} | ConvertTo-Json
$revised = Invoke-RestMethod -Method Post -Uri "$url/evaluate" -ContentType $json -Body $next
$revised.result | Select-Object recommendation, alternatives
Invoke-RestMethod -Uri "$api/evaluations/$($original.id)/scenarios"
```

Reuse the exact save body on retry. A fresh evaluation needs a new request
UUID. A scenario links a changed version of the same buyer's draft to its
parent. Independent orders can be evaluated and retrieved separately.

Business decisions, including `REJECT` and `NEEDS_CLARIFICATION`, return 200.
An unknown resource returns 404, a stale edit or conflicting request UUID
returns 409, and malformed inputs return 422. A database outage returns
503. After a failed save, check history before retrying with the same UUID.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_intake_api.py
```

## Browser workspace (MVP 0.1.1 Phases 8 and 9)

With the local launcher running, open the [dashboard](http://127.0.0.1:8000/).

1. Switch between orders and boxes. Pick a bar to see the last permitted
   delivery dates, or choose a recommendation in the legend to filter by outcome.
2. Under **Opening orders**, search for `CMD054`. Open the row and compare
   the original price of 19.23 MAD with the proposed 18.56 MAD. The proposed
   delivery date and split shipments still require agreement.
3. Look up a registered customer or catalog product in **Directory**.
4. Use **New order** to start a request. **Drafts** lets you reopen and
   change saved inputs with **Edit**.
5. **Evaluations** lists saved results.
   Previews, opening results and saved versions are separate.

The dashboard reads the existing [opening report](reports/orders.csv) and
joins it to the read-only factory snapshot. Each order was checked independently.
Totals show requested demand, not committed work or joint capacity. The
simulation clock and transport coverage refer to the supplied case. Workspace
edit and save times are actual UTC timestamps. The sidebar status checks the
factory database and both partner simulators through `/health`.

The browser uses local files only. To verify the screens, run these commands
with the launcher running and Microsoft Edge installed for the second check.
The browser check rolls back its drafts, prospect, site and evaluation history.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_web.py
.\.venv\Scripts\python.exe -m scripts.check_browser
```

### Enter an order

1. Open [New order](http://127.0.0.1:8000/intake). Choose a registered
   customer, saved prospect or new prospect. A new prospect requires a
   company name. Commercial approval is required for a feasible first order.
2. Choose a catalog SKU, a delivered design belonging to the registered
   customer, or their latest delivered order. New or unverified designs
   require technical review. Enter the requested number of boxes.
3. Choose **By** to include the requested date or **Before** to exclude
   it. Check the last permitted date and receiving site. New locations
   support receiving days, hours, unloading, pallet limits, appointments
   and vehicle restrictions. Unknown access rules and confirmed absence
   of restrictions have different meanings. A saved site can be copied
   into an order without changing the original.
4. Enter the budget per box in MAD excluding tax. Choose the freight
   basis. Automatic pricing uses the negotiated factory price when
   available, otherwise the standard price. Inclusive prices add verified
   freight per box. A manual override supplies the full selling price on
   the selected basis. The engine still applies all pricing rules.
5. **Preview** evaluates current inputs without writing anything. **Save
   draft** stores incomplete work. **Save and evaluate** saves edits first,
   then records an independent evaluation. The draft remains available if
   the evaluation fails. Reopen the draft from the Drafts list to edit it.

For a read-only check, choose customer `C007`, product `BOX005`, 3,000 boxes,
**By** 19 March 2027, the registered Fez site, delivery included, budget
4.35 MAD and automatic pricing. **Preview** should show Accept and a 31.62%
margin on the opening snapshot. Missing receiving details can produce
follow-up questions alongside manufacturing results. An unverified route
requires review. No button grants approval or reserves resources.

### Inspect evaluation evidence (Phase 10)

Use **View full evaluation** after Preview or Save and evaluate. Reopen
recorded results with **View** under [Evaluations](http://127.0.0.1:8000/evaluations).
For a sample, open [CMD002](http://127.0.0.1:8000/orders?q=CMD002) and
choose **Re-evaluate and view details**. This runs a fresh read-only check
of the stored opening terms. It leaves the report and workspace unchanged.

The top section shows the decision, constraints, questions and approvals.
The inventory table measures shortage before and after firm receipts.
Check the selected supply plan for the actual receipts or purchases used.
Select a revised offer when available to inspect its schedule, shipments,
costs and evidence separately from the original terms.

The timeline uses UTC. It shows machine minutes for one order, including
setup, production and restoration. Gaps between segments are pauses.
The display does not measure plant-wide utilization. Carrier and supplier
quotes describe the selected plan. Unknown values remain unconfirmed.
The financial breakdown uses the delivery amount charged to margin, which
can differ from carrier cost when the buyer pays freight separately.

### Compare orders and create scenarios (Phase 11)

Open [Compare](http://127.0.0.1:8000/compare) or try
[CMD007 and CMD002](http://127.0.0.1:8000/compare?a=CMD007&b=CMD002).
Choose a baseline A and comparison B. Opening orders run a fresh evaluation
on first selection within the page. Saved evaluations use recorded results.
Each evaluation is independent. Two feasible requests may need the same
stock, machine slots or carrier capacity.

The difference column subtracts A from B. Margin differences use percentage
points (pp). Swap reverses the direction. Differences only hides equal
measures. View A and View B open the detailed evidence and revised offers.

1. Use **Save and evaluate** on a request in [New order](http://127.0.0.1:8000/intake).
2. Open [Evaluations](http://127.0.0.1:8000/evaluations) and select **Scenario**
   on the saved result. Alternatively select it as A in Compare.
3. Change quantity, deadline, budget, freight basis or pricing. The buyer,
   design and receiving location come from the selected saved version.
4. Select **Evaluate and save scenario**. The new result appears as B.
   The working draft and original evaluation stay unchanged.
5. Select a scenario as A and use **Compare with parent** to recover
   the original pair. The comparison URL also preserves both selections.

## MVP 0.1.1 release checks (Phase 12)

See the [release assessment](reports/mvp-0.1.1/release.md) for the tested
workflows, local timing measurements and limits on interpreting results.
With the local launcher running and Microsoft Edge installed, run the
following command from the project root. Allow several minutes. Avoid
editing the workspace during this check because it compares the state
before and after the run.

```powershell
.\.venv\Scripts\python.exe -m scripts.release
```

The checks cover supplied file integrity, formatting, the automated suite,
committed browser workflows in a disposable database, and two live passes
of all 100 opening orders. The local database administrator creates and
removes only the temporary test database. The opening dashboard report
stays in place. The new order-level CSV and audit are written to
`reports/mvp-0.1.1/`. The release assessment is maintained separately.

For a focused check, the first command below tests the full browser
workflow and checks committed records in a second process. The second
rechecks the last completed local capture against current factory data
without rerunning the browser or making new evaluation requests.

```powershell
.\.venv\Scripts\python.exe -m scripts.check_release
.\.venv\Scripts\python.exe -m scripts.release --replay
```

## First setup

```powershell
.\scripts\setup.ps1
```

This verifies the supplied files, creates .venv, installs dependencies, generates
local passwords, and starts a separate PostgreSQL cluster in .local/pgdata.
It imports data/OrderMind_MVP/01_postgresql/load.sql only when the ordermind
schema is absent. It checks 23 factory tables, four views and 100 requests,
then configures the separate workspace and upgrades it to the latest revision.

The application connects to database ordermind on 127.0.0.1:55432. Factory
lookups use om_reader and workspace transactions use om_workspace.
Keep .env and .local private and together. They contain application and setup
credentials respectively. Existing system PostgreSQL services remain independent.
If port 55432 is busy, set DB_PORT in .env before starting the cluster.

## Daily use

```powershell
.\scripts\start.ps1
```

Leave this terminal open. The launcher starts the project database if needed,
then starts three loopback-only servers. Wait for all three to finish startup.

- [OrderMind dashboard](http://127.0.0.1:8000/) opens the English browser workspace.
- [OrderMind health](http://127.0.0.1:8000/health) checks the order view and partner API definitions.
- [OrderMind Swagger](http://127.0.0.1:8000/docs) documents health, catalog, workspace, evaluation and history operations.
- [Supplier simulator](http://127.0.0.1:8001/docs)
- [Transport simulator](http://127.0.0.1:8002/docs)

Run live checks in another PowerShell terminal.

```powershell
.\scripts\test.ps1
```

Tests check the opening snapshot, the read-only database connection, Swagger,
health and both quote endpoints. The factory clock is 7 March 2027 at 08:00 UTC.
The partner simulators also expose hold endpoints. Avoid using them during
evaluation because they change availability in .local/holds.sqlite3.

Press Ctrl+C in the launcher terminal to stop the APIs. To stop only the
project database after closing the APIs, run the following command.

```powershell
.\.venv\Scripts\python.exe scripts/database.py stop
```

## Evaluate one order (Phase 10)

With the launcher running, send a POST request from a second terminal.
Only the stored pending order ID is needed. The endpoint takes no request body.

```powershell
$result = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/orders/CMD007/evaluate"
$result | Select-Object order_id, recommendation, expected_delivery, margin_ratio, justification
```

CMD007 should return ACCEPT, delivery on 2027-03-09 and a margin of 32.58%.
Try CMD054 to see a revised offer with a price change, postponement and split.

```powershell
$result = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/orders/CMD054/evaluate"
$result.alternatives[0] | Select-Object changes, unit_price, last_delivery_date, margin_ratio, required_approvals
$result.alternatives[0].delivery.shipments
```

In [Swagger UI](http://127.0.0.1:8000/docs), expand
`POST /orders/{order_id}/evaluate`, choose **Try it out**, enter an ID and
choose **Execute**. IDs are case-sensitive and use letters, digits, underscores
or hyphens. Each evaluation uses one read-only database snapshot, including
alternative checks. The endpoint creates no holds or orders.

| HTTP status | Meaning |
| --- | --- |
| 200 | Read `recommendation` for the business outcome, including REJECT, REVIEW and NEEDS_CLARIFICATION. |
| 404 | No pending order matches this ID. |
| 422 | The ID contains invalid characters. |
| 503 | The factory database connection is unavailable. |

Quote service failures during an evaluation return REVIEW with the relevant
constraints. A null feasibility flag means that check could not be completed.
Decimal values are JSON strings. Money is in MAD excluding tax and
`margin_ratio` is a percentage. The opening terms and costs remain at the top
level. See the Phase 9 section for revised offers and approval rules.

Python callers can use the same function without running the OrderMind web
server. Keep PostgreSQL and the quote simulators available.

```python
from app.services.evaluation import evaluate_order

result = evaluate_order("CMD007")
if result is not None:
    print(result.recommendation, result.justification)
```

The function returns an `EvaluationResult` or `None` for an unknown order.
The CLI's `--decision` flag calls this same function.

## Inspect a pending order

With the project database running, use this command from the repository root.
The web servers are optional for this lookup.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007
```

The output combines the existing order context and available finished inventory
views. Stock already excludes reservations and safety floors. Decimal values
are serialized as strings to retain precision. Missing data stays null.
This command makes no recommendation and creates no holds.

## Check the requested commercial terms (Phase 3)

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007 --commercial
.\.venv\Scripts\python.exe -m app.inspect_order CMD006 --commercial
.\.venv\Scripts\python.exe -m app.inspect_order CMD018 --commercial
```

The commercial check reads one database snapshot. It creates no holds and sends
no messages. A missing customer term produces NEEDS_CLARIFICATION and questions.
Unresolved internal issues produce REVIEW. A null recommendation leaves the
decision open for later production, logistics, margin and alternative checks.
A false commercial_feasibility means the current terms fail a check. A null
value means the commercial check could not be completed.

For an inclusive opening proposal, the supplied data defines the freight
allowance as the proposed price less the negotiated factory price. Compare
the full proposal with the customer ceiling. Compare only the factory portion
with the authorized discount floor. Preserve the original allowance when
testing a revised offer. Actual carrier costs belong to the later margin check.

The last delivery date includes the final permitted day. A possible split
or extension still needs the written consent shown in delivery_terms.
Required approvals for the current offer appear separately.

## Plan stock and materials (Phase 4)

With the project database running, try these independent examples.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007 --inventory
.\.venv\Scripts\python.exe -m app.inspect_order CMD001 --inventory
.\.venv\Scripts\python.exe -m app.inspect_order CMD002 --inventory
.\.venv\Scripts\python.exe -m app.inspect_order CMD008 --inventory
```

Each request sees the same opening state. Incomplete requests return the
commercial clarification questions. Over-budget requests can still be costed
for later price scenarios. Nothing is reserved or ordered.

The planner draws from net inventory in bin ID order. It applies the configured
loss rate once to the finished shortfall, rounds up to whole production starts,
then multiplies each recipe quantity without rounding fractional units.
Firm receipts are available on their arrival day, ordered by date and purchase
order ID. Only the quantity drawn from each source contributes to costs.

For CMD002, P07 starts 12,231 sheets short and reaches coverage on 12 March.
In Python, call `material.shortage_on(day)` for a date at or after the snapshot
to check an earlier production target. A material's remaining shortage is
measured after **all** firm receipts, even those after the delivery deadline.
Allocated costs omit uncovered quantities. A null materials_ready_date means
either no manufacturing is needed or a shortage remains. Inspect production_starts
and shortages_after_firm_receipts to distinguish them. The ready date does
not account for machine capacity, transport or supplier quotes.

## Compare material purchases and waiting (Phase 5)

Start the local supplier simulator and database with the project launcher.
Run these examples from another PowerShell terminal.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD002 --procurement
.\.venv\Scripts\python.exe -m app.inspect_order CMD002 --procurement --required-date 2027-03-11
.\.venv\Scripts\python.exe -m app.inspect_order CMD008 --procurement
```

The required date is the inclusive date materials must be available at the
plant. Without an explicit date the tool uses the last permitted delivery day
minus one day, since production cannot ship the same day. This optimistic
bound leaves out manufacturing and travel time. A date override is a
hypothetical supply check and never changes the customer's contract.

The planner uses net stock first, then dated firm receipts. For each change
in available supply it finds the lowest total purchase bill to cover the gap,
including minimum quantities and freight. It compares supplier subsets for
each material, with a limit of ten offers per material. The supplied catalog
has at most three. Each quoted supplier/material pool represents a separate
shipment. Earlier plans exclude receipts arriving after their readiness date.

The local catalog supplies minimum quantities for discovery. The engine uses
only GET requests to validate capacity and prices with the simulator. Empty
results mean no matching offer. Failed or inconsistent checks trigger REVIEW.
When a firm-receipt plan remains available during an outage, it is retained
as evidence. Each evaluation starts with a fresh quote cache.

- shortages_by_required_date records the gap before new purchases.
- purchase_total_mad includes all units ordered and inbound freight.
- material_cost_mad covers only consumed stock, receipts and purchased inputs.
- landed_cost_mad adds inbound freight once to material_cost_mad. Never add
  purchase_total_mad again. These costs exclude finished goods and production.

For CMD002, compare buying 4,731 sheets for 11 March with using PO027 on
12 March. No quotes are held and no purchase orders are created.

## Inspect production schedules (Phase 6)

With PostgreSQL and the supplier simulator running, use these commands.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007 --production
.\.venv\Scripts\python.exe -m app.inspect_order CMD002 --production
.\.venv\Scripts\python.exe -m app.inspect_order CMD017 --production
.\.venv\Scripts\python.exe -m app.inspect_order CMD001 --production
```

The production check evaluates one order against the unchanged opening
calendar. It leaves the commercial price and margin decision open. Finished
goods skip the machines and are eligible on the first pickup day, 8 March.
For a shortfall, the scheduler tests each verified material readiness option.
Manufacturing must finish at least one calendar day before the last permitted
delivery date. Phase 7 still needs to verify departures, transit and receiving.

The scheduler picks the earliest finish on compatible machines at each of
printing, cutting and folding/gluing. The whole batch finishes each stage
before starting the next. Setup and processing use half-open free intervals.
An overnight pause retains the same setup on the same machine across consecutive
shifts. Missing dates, maintenance and intervening work break continuity.
The previous product carries across idle periods. The cold setup is 30 minutes.
If the next confirmed job needs more setup than it has booked, the extra
minutes occupy open capacity and are charged to the inserted job. Completion
marks the end of processing, so the next machine can start during restoration.

The search compares regular hours and optional overtime per stage. It prefers
on-time regular schedules, then earliest completion, then lower new production
cost. A conditional overtime schedule requires plant manager approval and
returns REVIEW. An inconclusive search also returns REVIEW. An
earliest_late_schedule explains a missed cutoff and has no approval to ship.
The selected schedule's earliest_pickup is a readiness date only.
processing_cost_mad includes machine and labor time for setup, run and
restoration. new_production_cost_mad adds consumed inputs and inbound freight,
excluding finished inventory, outbound transport and penalties.

This is a single-batch earliest-slot search. It does not split production
between parallel machines, move booked work, reserve capacity, or optimize
cost across all possible factory schedules.

## Inspect delivery options (Phase 7)

With the database and both partner simulators running, try these examples.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007 --logistics
.\.venv\Scripts\python.exe -m app.inspect_order CMD002 --logistics
.\.venv\Scripts\python.exe -m app.inspect_order CMD020 --logistics
.\.venv\Scripts\python.exe -m app.inspect_order CMD001 --logistics
```

The first two examples cover stock and newly produced boxes. CMD020 needs
multiple drops. CMD001 shows a later arrival subject to both plant manager
approval and a written customer amendment. No dispatch or appointment is booked.

The logistics check uses the full range of pickup days from readiness through
the last allowed arrival. Each production schedule is considered separately.
The result names the production option from the production report. A stock-only
plan can leave on 8 March. New production can leave the following day.
Only existing stock can ship before the manufactured portion is ready.

The client requests customer-filtered quotes and verifies the lane, validity,
vehicle, notice, unloading window, pallet limits, price and capacity. The
exclusive carrier cutoff is one day after the last permitted arrival.
For each schedule it retains the earliest and cheapest single-load options.
The ranking prefers original customer terms, then regular hours, then earliest
arrival date and cost. Transport cost is reported even for separately billed freight.

When no single load fits and splitting is permitted, the planner fills available
lanes in pickup order, tracks shared pools, rounds pallets per drop and checks
each actual load with the simulator. It assumes one unloading operation at a
time per site. It ranks splits by final arrival date, dispatch count and fare.
The search stops at 25,000 candidate checks and returns REVIEW if inconclusive.
The search does not guarantee the lowest possible split cost.

If no original-window plan is found, the checker can explore the allowed
extension using existing production evidence. A selected plan with
customer_change_required is conditional. logistics_feasibility applies to the
original terms. Null means logistics was blocked or remains uncertain. Final
margin, full re-evaluation of changed terms, and order decisions come later.

## Inspect contribution and price floors (Phase 8)

Start the project database and both partner services, then run these checks
from a second PowerShell terminal.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007 --financial
.\.venv\Scripts\python.exe -m app.inspect_order CMD002 --financial
.\.venv\Scripts\python.exe -m app.inspect_order CMD006 --financial
.\.venv\Scripts\python.exe -m app.inspect_order CMD001 --financial
```

The report costs the Phase 7 selection and each retained alternative against
its own production schedule and supplier receipts. All amounts are MAD excluding
tax. Revenue means the hypothetical sale at the proposed unit price for the
whole order. It is never calculated at the buyer ceiling. A missing delivery
plan leaves financial feasibility unknown. Earlier clarification and review
results pass through without invented costs.

The report includes finished stock at bin cost and only the uncovered units'
material, machine and labor charges. The labor line is regular labor. Overtime
uses the full overtime rate. Purchased surplus is excluded and inbound freight
is charged once. Actual carrier costs are visible for every plan, but only
freight-inclusive quotes deduct them from contribution.

Late fees apply once per calendar day through the final drop. The main
calculation uses the original binding deadline. The optional
`if_deadline_amended_to_arrival` comparison assumes a signed replacement
deadline at the final arrival date, holding all other costs fixed.

- `financial_feasibility` tests the selected plan's margin at the proposed
  price. Check `within_budget`, required approvals and delivery changes separately.
- `margin_ratio` is a percentage. Monetary totals and percentages are displayed
  to two decimal places. The threshold uses unrounded values, so rounded
  components may differ from the total by a centime.
- `minimum_unit_price_mad` rounds the price needed for the required margin up to
  a centime. The effective threshold is at least 15% even if a lower rule is set.
- `minimum_without_discount_approval_mad` also respects factory discount
  authority and the original freight allowance. The two budget flags show
  whether the customer ceiling covers each floor.

These prices are calculations for a fixed plan. Revised offers require
full re-evaluation before a decision. No purchase, shipment or price is committed.

## Explain a recommendation (Phase 9)

With PostgreSQL and both partner simulators running, try the following commands
in another PowerShell terminal.

```powershell
.\.venv\Scripts\python.exe -m app.inspect_order CMD007 --decision
.\.venv\Scripts\python.exe -m app.inspect_order CMD054 --decision
.\.venv\Scripts\python.exe -m app.inspect_order CMD001 --decision
.\.venv\Scripts\python.exe -m app.inspect_order CMD006 --decision
.\.venv\Scripts\python.exe -m app.inspect_order CMD015 --decision
```

`app.services.decision.make_decision(factory, order_id)` operates inside a
read-only snapshot and returns None for an unknown order. Each evaluation uses
the opening state independently. No resources are reserved or customers contacted.

| Result | Meaning |
| --- | --- |
| ACCEPT | The original terms pass all four checks without pending approvals. |
| RENEGOTIATE | A rechecked offer meets the margin and budget and needs customer agreement. |
| REVIEW | Internal approval, inconsistent data, failed quotes or an inconclusive search requires a human decision. |
| REJECT | A verified constraint rules out fulfillment even within the permitted changes. |
| NEEDS_CLARIFICATION | The customer needs to supply the listed missing details. |

The top-level feasibility flags, schedule, delivery and costs describe the
opening proposal. A late or split plan can be costed even when logistics fails
on the original terms. Read `alternatives[0]`, when present, for the revised
terms, exact drops, production schedule, costs, margin and evidence. The
top-level required approvals apply to the recommended action. A revised deadline
assumes a signed amendment for the hypothetical calculation only.

The engine tries the requested date first and then each permitted extra day.
For an over-budget price it tries the buyer's ceiling. For a low margin it can
raise the price to a passing centime within budget, preferring ordinary discount
authority. Every offer runs the checks again with the original freight allowance
and a fixed deadline. A permitted split is checked against exact carrier loads.
The first feasible revised offer is shown, including any necessary internal
approvals. This search does not optimize all possible schedules or prices.

For a margin rejection the engine compares the maximum affordable cost at
the buyer's ceiling against a conservative lower bound at the last permitted
date. It includes mandatory stock draws and values each material gap at the
cheapest eligible unit price even if that source has limited capacity. It omits
freight, labor, machine costs and penalties from the lower bound. If this
already exceeds the allowable cost, no schedule can restore the minimum margin.
An unsuccessful scheduling search alone results in REVIEW.

## Validate MVP 0.1 end to end (Phase 11)

See the [validation results](reports/validation.md) and
[100-order decision and timing ledger](reports/orders.csv). These cover the
supplied single-order opening snapshot. Each row describes an independent
evaluation. Never sum accepted quantities or profit as a production commitment.

With the project launcher running, use a second PowerShell terminal from the
repository root. The acceptance audit uses Pydantic 2.12 or later from the
development dependencies. Keep the simulator state at its original opening
values and leave Python assertions enabled.

```powershell
.\.venv\Scripts\python.exe -B data/OrderMind_MVP/00_checks/verify_files.py
.\scripts\test.ps1
.\.venv\Scripts\python.exe -m scripts.validate
```

The last command sends all 100 IDs through the local API in ascending order,
then descending order. It compares the full JSON objects and checks sorted
row fingerprints for each PostgreSQL table and the simulator hold files
before and after both passes. It saves one response and two timings per ID
in the ignored file `.local/phase11.json`. The evidence audit compares that
capture to the factory rows and the supplied quote catalogs. It regenerates
both reports on success. A failed run leaves the previous reports in place.
Use the timestamp in the report to identify the run.

To repeat the evidence checks against the last completed capture, use
`.\.venv\Scripts\python.exe -m scripts.validate --replay`. This requires the
same database state. It neither exercises newly edited API code nor refreshes
the original timings. Run the full command after changing the application.

### Acceptance criteria

| [MVP 0.1 specification](https://app.notion.com/p/43c208a607db80ed9a7cd4dc365a24ae) | Verification |
| --- | --- |
| Environment and data access | The native Windows launcher, health checks and repository tests cover the read-only PostgreSQL connection and simulators. Docker is intentionally omitted. |
| Commercial terms | Reconcile order identity, latest history, deadline inclusivity, budget, discount authority, contract limits and approvals. |
| Materials and production | Check net stock, starts after 2% loss, recipe quantities, supply readiness, setups, restoration, booked work, maintenance and overtime. |
| Logistics | Reconcile exact load prices, pallets by drop, shared carrier pools, pickup readiness, access, appointments and unloading windows. |
| Finance | Recalculate cost components from bins, receipts, quotes and hourly rates. Check unrounded profitability and displayed totals separately. |
| Decisions | Check all five outcomes, revised dates, prices, splits and rejection bounds. Failed or inconclusive searches need review. |
| Python and HTTP | Compare representative live responses with the decision engine and exercise all pending orders through POST twice. |

### Reference cases

| Order | Opening-state finding |
| --- | --- |
| CMD001 | REVIEW. H00100 identifies BOX001. The exclusive deadline ends March 14. The March 16 offer needs overtime and customer approval. |
| CMD002 | ACCEPT. Waiting for firm receipt PO027 covers the shortage and supports March 15 delivery. |
| CMD006 | REJECT. The proposed price earns margin but exceeds budget. Stock and mandatory materials alone exceed the spending limit at the buyer's ceiling. |
| CMD007 | ACCEPT. Use 3,000 of 22,000 free boxes, ship three pallets on separate freight terms and deliver March 9. Revenue is MAD 11,970, cost MAD 8,070 and contribution MAD 3,900 at 32.58%. |
| CMD008 | REJECT. Insufficient supply through the last permitted delivery date of March 9. |
| CMD015, CMD018, CMD021 | NEEDS_CLARIFICATION for product, freight basis and budget respectively. |
| CMD082 | RENEGOTIATE. The opening delivery plan would use overtime. The revised split plan avoids it and requires written buyer consent. |

The tests validate the deterministic search on the supplied data. They do
not establish global optimality or simultaneous feasibility. The eight
inconclusive searches remain open for a planner. A REJECT needs a verified
blocking condition. A REVIEW must never be treated as authorization.

## Use the data access layer

```python
from app.database import read_snapshot
from app.repositories import FactoryRepository

with read_snapshot() as connection:
    factory = FactoryRepository(connection)
    order = factory.get_order_context("CMD007")
    bins = factory.get_inventory_bins("BOX005")
```

Keep related lookups in one read-only repeatable-read transaction. Each
single-record lookup returns a frozen Pydantic model or None. Multi-record
lookups return ordered lists, empty when there are no matches. History runs
newest first. The factory clock defaults to 7 March 2027 at 08:00 UTC.
The optional as_of argument filters dated rules and history only. The factory
data represents the supplied opening state.

Run just the repository tests with the database running.

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_repositories.py
```

See [project scope](ORDERMIND.md) and the [dataset guide](data/OrderMind_MVP/README.md).
