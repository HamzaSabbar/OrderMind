# OrderMind 0.1.1 architecture and compatibility

## Phase 12 boundary

The running application retains the 0.1 endpoints. Phase 2 adds a PostgreSQL
workspace, a separate login, Alembic migrations and Python repositories.
Phase 3 adds Python entry points for new requests and workspace drafts.
Phase 4 resolves registered buyers, prospects, eligible designs and factory prices.
Phase 5 supports alternate locations and partial manufacturing results.
Phase 6 prices new requests and drafts from verified shipment plans.
Phase 7 adds the local `/api` endpoints for intake, previews, saved decisions,
input versions and scenario links. Phase 8 adds the English dashboard,
opening order details, directory, draft starter and workspace lists.
Phase 9 replaces the starter with the full order intake and draft editor.
Phase 10 adds the evaluation details and production timeline.
Phase 11 adds comparison of independent results and linked scenarios.
Phase 12 adds repeatable acceptance checks and a release assessment.

## Release validation

The [release checks](../TECHNICAL_GUIDE.md#mvp-011-release-checks-phase-12) run
against the local project cluster and both simulators. The end-to-end
browser test starts a separate instance of the application on an ephemeral
loopback port. It directs workspace transactions to a disposable database
and uses the existing read-only factory connection. Writes commit normally.
A second browser context opens history. After shutdown, a new Python process
checks persisted inputs, approval requirements, arithmetic and scenario
links. The disposable database is removed on exit.

The original rollback-based browser check remains available. Failure
injection tests replace individual partner methods only within the test
process. The saved history must distinguish an unverified route from a
successful later evaluation. Comparison uses account IDs for registered
buyers, including when one side is a fresh opening-order evaluation.

## Browser data sources

The HTML routes in `app/web.py` share the FastAPI application and stay out
of the API schema. Jinja templates render the pages and escape displayed
data. Local CSS, SVG and JavaScript provide charts, dialogs and responsive
navigation. Filters and page numbers live in the URL. Page responses request
no caching. The opening report and factory view must match on order ID,
quantity, product and last delivery date. A missing or inconsistent report
leaves the directory and workspace accessible.

The page reads the report without rerunning the evaluation engine. Opening
results never appear as saved workspace evaluations. Directory and workspace
lists use the existing repositories. The intake form loads buyer-specific
sites, eligible delivered orders and factory prices through the existing API.
The browser displays the initial decision summary and opens detailed
evidence on demand.

## Comparison and scenario lifecycle

`/compare?a=...&b=...` accepts opening order IDs and saved evaluation UUIDs.
Opening orders use the existing independent evaluation API. Saved results
load the immutable evaluation and version. The page compares original terms
and reports B minus A. Missing values do not count as zero.

`POST /api/evaluations/{evaluation_id}/scenarios` uses the parent's frozen
draft, buyer and site. The input contains a request UUID and replacement
quantity, deadline, deadline type, budget, freight basis, pricing mode and
optional manual price. Identical terms are rejected. A retry with the same
UUID and terms returns the recorded result. A conflicting retry returns 409.

The service evaluates in a new read-only factory snapshot. Its final
transaction checks the parent snapshot and writes a version, evaluation
and scenario link together. The draft revision denotes the source revision.
Scenario versions carry the parent evaluation ID in `scenario_source`.
The original draft evaluation endpoint retains its current revision checks.

## Evaluation evidence

The renderer uses the returned decision for previews and the immutable
evaluation and linked version for history. New versions store the opening
inventory plan under `resolved_inputs.inventory` in the same factory
transaction as the decision. Older versions with missing evidence never
fall back to fresh inventory. For live results only, the read-only
`GET /api/products/{product_id}/inventory?quantity=...` endpoint supplements
the decision with material requirements. The browser checks stock and
production starts before displaying that breakdown.

Opening-order details explicitly rerun the existing stored-order endpoint.
No additional quote requests are made when switching between returned offers.
Production intervals are placed on a shared elapsed-time axis using their
recorded dates, start times and activity minutes.

## Intake and draft editing

`GET /intake` starts an order and `GET /intake?draft=<uuid>` loads a saved
draft. The editor normalizes older flat payloads before display. Selection
changes clear the previous buyer's history and locations. Request-only
receiving conditions remain independent of registered locations, including
when the two addresses are in the same city.

`POST /api/intake/drafts` accepts a complete draft payload and optional buyer,
site, new prospect or reusable-site selection. A single workspace transaction
creates the requested records and saves the draft. Editing requires the
draft ID and expected revision. The source order link stays untouched.
An outdated edit returns 409 and the form requires a reload. A failed save
rolls back the new buyer and site with the draft.

Preview uses `POST /api/requests/evaluate` with current form values and any
selected site ID. It creates no workspace records. Save and evaluate uses
the existing draft evaluation endpoint after the save transaction ends.
An unconfirmed evaluation can be retried unchanged in the same form with
the same request UUID. An unconfirmed draft save requires a workspace
check before resubmitting.

## HTTP evaluation lifecycle

The [API guide](../TECHNICAL_GUIDE.md#intake-and-history-api-mvp-011-phase-7)
lists all operations and includes a two-version example. Preview responses
can contain either an early validation result or a complete quoted result.
Direct requests and draft previews never save history.

An explicit draft evaluation supplies an expected revision and a request
UUID. On retry the service returns the saved evaluation for the same draft,
revision and parent. A different command with the same UUID conflicts.
A fresh evaluation takes a detached snapshot of the draft, prospect and
site, then releases its workspace transaction. The factory reader resolves
inputs and decides against that same context in a single read-only snapshot.
The service serializes the normalized request, resolved context and result.
A second short workspace transaction verifies the inputs and writes the
version, evaluation and optional scenario link atomically. The repository
serializes concurrent retries at save time. Concurrent attempts may perform
planning twice and still create just one matching saved evaluation.

Scenario links require a change to the same draft for the same buyer.
The service derives before and after values from the stored snapshots.
Profiles and sites can be edited later without changing an earlier result.
No client-supplied decision, approval, engine version or factory time is
accepted as a saved evaluation. The local API does not execute approvals,
reserve resources or send commercial offers.

## Stored-order contract

Keep `POST /orders/{order_id}/evaluate`, the CLI decision command and
`app.services.evaluation.evaluate_order(order_id)` read-only. A stored-order
lookup must never create a workspace record. Existing API consumers should
keep receiving the same field names, nulls, Decimal strings, dates, approvals,
supporting records and ordered plan alternatives. Preserve the 404 for an
unknown pending ID. New prospects enter through an explicit prospect request.

The fixture in [tests/fixtures/mvp_0_1.json](../tests/fixtures/mvp_0_1.json)
contains the complete parsed responses to 100 live requests. Each matched the
previous Phase 11 capture. It includes the factory clock, fingerprints of all
23 factory tables and the empty hold-file state. It excludes request timings,
database credentials and workspace data. It is synthetic test data.

- The decision tests compare all 100 Python results to this reference.
- The acceptance audit applies the same comparison to the API capture before
  generating reports. It still independently checks operational and financial evidence.
- Refreshing the local capture never updates the reference. Investigate a
  mismatch by order ID and top-level field. Inspect the source data, version
  and decision logic before accepting an intentional contract change.
- The acceptance suite depends on the supplied opening data and local simulators.
  Workspace activity must not alter those inputs. Each order is independent.

## Data ownership for Phase 2

| Resource | Intended access |
| --- | --- |
| Existing PostgreSQL `ordermind` schema | Keep the existing `om_reader` and repeatable-read transaction. No factory DDL or DML. |
| PostgreSQL `workspace` schema | `om_workspace` can select and insert business rows and edit limited columns on prospects, sites and drafts. No factory access or schema creation. |
| Workspace schema ownership and migrations | Setup-time credentials, separate from application roles. Limit Alembic schema discovery and its version table to `workspace`. |
| Partner simulators | GET quote lookups only. No customer messages, inventory reservations or external holds. |

Use separate SQLAlchemy connections and schema-qualified queries. Never
weaken the reader account to save a draft. Restrict mutable tables to
prospects, receiving sites and draft content. Treat evaluated input versions
and evaluation results as append-only. Associate a scenario with its parent
evaluation and a new input version. Record the real evaluation timestamp
separately from the simulated factory clock and engine version.

### Using the repositories

The context manager commits on normal exit and rolls back on errors. Read
results are detached Pydantic records. The following example creates a real
draft if executed. A prospect and a registered customer are mutually exclusive.
A draft may omit both until the buyer is known. A workspace site must belong
to that buyer. References to factory IDs are text values. The factory reader
will resolve them at evaluation time.

```python
from app.workspace.database import workspace_transaction

with workspace_transaction() as repo:
    buyer = repo.create_prospect("Example buyer")
    site = repo.create_site("Agadir", prospect_id=buyer.id)
    draft = repo.create_draft(
        {"product_id": "BOX001"}, prospect_id=buyer.id, site_id=site.id
    )

with workspace_transaction() as repo:
    updated = repo.update_draft(
        draft.id, draft.revision, payload={**draft.payload, "quantity": 20000}
    )
    inputs = repo.load_inputs(updated.id)
```

Updates use the expected revision and replace each supplied field as a whole.
For a sufficiently complete draft, call `evaluate_draft(inputs)` outside
the transaction. Then use a new transaction for an explicit `save_evaluation`.
Provide the resolved inputs, result, request UUID, engine version and timezone-aware
factory snapshot. An optional parent evaluation UUID and nonempty changes
document create a scenario link. Each successful save appends a version with
the complete draft, prospect and site as evaluated. Decimal values should be
supplied as Decimal or decimal strings to preserve precision in JSON.

A retry with the same request UUID and same data returns the saved evaluation.
Conflicting retries or stale input revisions raise `WorkspaceConflict`. Reload
the inputs and rerun the calculation if they have changed. On `WorkspaceError`
do not claim a save succeeded. Retry identical data with the original UUID
to resolve an uncertain commit. Never hold the workspace transaction open
while requesting supplier or carrier quotes.

### Migration scope

`python -m scripts.workspace` checks the local PostgreSQL data directory,
prepares the login and upgrades the workspace using a setup-only connection.
The revision table is `workspace.alembic_version`. Add future Alembic revisions
under `migrations/versions` and qualify all workspace objects explicitly.
The first migration intentionally has no destructive downgrade. Back up
workspace data before changing a populated deployment. The Phase 1 source
archive excludes PostgreSQL data.

## Buyer and design resolution

Factory and workspace searches are separate. A literal search returns candidates.
Only a selected customer ID loads a validated contract, delivery site, negotiated
price or order history. An unknown account is an error for review. A prospect
can be evaluated by name or by a matching saved UUID and name. A draft uses
its own detached profile snapshot. A prospect stays a prospect across evaluations.
No operation here promotes it to a registered account or records an approval.

`PREVIOUS_ORDER` uses the latest delivered order as of receipt, with history ID
as the tie breaker. `HISTORY` selects a particular earlier delivery. The buyer,
date and any supplied SKU must match. Use the current price for the resolved SKU.
Historical payments do not set the new price. Unknown codes and `CUSTOM` require
technical review. `UNRESOLVED` asks for a design reference.

`resolve_factory_price` preserves the distinction between a negotiated rate
and a SKU standard. A new request without a rate can use the SKU standard.
Invalid rates stop evaluation. A stored order still requires its original
pricing record. Only the stored evaluation entry point sets that policy.
Request labels cannot select it. Automatic factory prices support both
freight arrangements. Manual prices retain discount and margin checks.

A prospect has no assigned priority, contractual fee or registered site.
General delivery terms apply. For a complete receiving profile the carrier
query omits the customer ID and OrderMind filters city quotes locally.
The simulator does not validate street addresses. Incomplete conditions
allow manufacturing checks with no delivery promise or margin. Unverified
routes require investigation. The first-order approval stays on viable
original and revised offers. A proven failure still allows rejection.

## Delivery sites and partial results

For a direct request, the optional workspace site UUID is a keyword argument
to `evaluate_request`. Drafts carry their site UUID outside the payload.
`with_saved_site` checks buyer ownership and conflicting delivery inputs.
The workspace transaction ends before manufacturing or carrier calls.
Saved sites contribute their UUID and revision to the evaluation evidence.
An already loaded draft snapshot continues to use its detached site revision.

`resolve_site` chooses the registered site only when the city matches and no
override was provided. A supplied site always uses city quotes without the
registered customer filter. The account's contract, current price and
approval rules still apply. Every proposed shipment is checked against the
same site, including revised deadlines and split loads.

If customer details are missing, return `NEEDS_CLARIFICATION` and list only
the missing or inconsistent fields. Do not contact the carrier for an
incomplete site. If the carrier cannot verify a supplied route, return
`REVIEW`. Keep available manufacturing results, required approvals and
schedule evidence in both cases. Unknown delivery, cost and margin values
stay null. Missing prices on new sites can also leave a partial evaluation.
An invalid product reference, quantity or planning window still blocks
manufacturing. The stored 0.1 path keeps its original rules.

## Phase 6 pricing

The stored-order entry point sets `stored=True` and retains the original
freight allowance through all revisions. New requests and drafts resolve
the current negotiated or standard rate. Separately billed freight has
zero allowance. An inclusive sale starts with an unknown allowance until
an actual delivery plan is available.

`plan_terms` collects production and logistics evidence. For inclusive
sales `quote_inclusive` evaluates each candidate separately against its
own selling price, freight allowance, discount floor and margin. Total
the actual charges across drops before rounding the per-box allowance up
to the next centime. Use the exact sum for financial costs. Manual prices
replace the suggested selling price and retain their original input in
the quotation. Do not add freight to a manual price a second time.

Prefer a viable plan within budget, then avoid changes and extra approvals
where possible. If none passes, retain a low-cost candidate for a revised
price check. Requote for each proposed date and price. For a stock-only
order whose contract forbids splits, the cheapest full-load fare through
the last permitted date can prove the 15% margin unreachable. More complex
plans still need a valid lower bound to support rejection.

`QuotedEvaluation` and `QuotedScenario` extend the result models only for
new intake. Each quotation identifies the factory price source, shipment
quote IDs, actual freight, allowance, suggested price, manual input, selling
price and effective factory component. A missing quote leaves freight-dependent
calculations unknown. Unresolved inputs can return an ordinary evaluation.
The 0.1 HTTP response and compatibility fixture remain unchanged.

## Shared input and evaluation path

The frozen `OrderRequest` is the common input. Stored requests use
`OrderRequest.from_order`. Direct requests use `evaluate_request` with that
model or a nested dictionary. `request_from_draft` copies a draft's payload,
adds its buyer and selected site, and labels it with its draft UUID. The
source order ID is provenance only. Flat Phase 2 fields such as
`product_id`, `delivery_deadline` and `deadline_inclusive` are also supported.
Mixing flat and nested forms of one block is rejected.

`decide_request` validates and resolves the original terms once. For a
complete supported request, `EvaluationContext` contains the immutable
source, normalized terms, customer, product, pricing, contract, receiving
site, discount and postponement rules and opening freight allowance. The
commercial recheck starts from those original terms. Every offer reruns
operational and financial checks within the same factory transaction.
An explicit workspace site never falls back to the registered site, even
in the same city. The remaining business extensions are planned below.

1. **Resolve inputs.** Keep buyer, site and design fixed across revisions. Preserve
   provenance for negotiated prices, SKU defaults, quotes and manual overrides.
2. **Plan inside one factory snapshot.** Keep all alternatives in that same
   context and snapshot. Do not insert synthetic rows into the factory schema.
3. **Check pricing and delivery.** Preserve the historical pricing path.
   For new inclusive quotes start with negotiated or standard factory price
   plus verified freight per box. Keep manual overrides explicit. A missing
   freight quote leaves dependent amounts unknown. Keep available partial
   findings and identify the missing evidence.
4. **Decide.** Keep the hard 15% minimum and approval rules. A feasible
   first order for a prospect requires REVIEW. Unknown designs go to
   technical review. Unsupported destinations require investigation.
   Show requirements without implementing approval actions.
5. **Persist only for an explicit workspace action.** Read the draft with
   its revision, release the workspace connection, evaluate, then save
   linked input and result records atomically. Protect retries with an
   idempotency key and detect stale draft revisions. Avoid holding a write
   transaction while waiting for quote services. Report save failures.
6. **Present the evidence.** English templates and API clients use the same
   services. Compare input versions and different orders independently.
   Always display the simulated date and the calendar coverage. Missing
   coverage does not establish impossibility.

## Development dependencies

`scripts/install_dependencies.py` installs the existing runtime requirements
plus the workspace and development groups. Alembic supports schema migrations,
Jinja2 and python-multipart support browser forms, and Playwright supports
browser tests using installed Microsoft Edge. The initial screens need
no external asset service, JavaScript build, HTMX or Chart.js. Keep native
Windows and PostgreSQL startup through the project launcher.
