# OrderMind

**Order feasibility, pricing and negotiation for packaging manufacturers**

A customer asks for the same boxes as last time, delivered two days earlier.
Can the factory meet the deadline? What would expedited delivery cost?
How much room is there to negotiate?

OrderMind brings stock, materials, machine schedules, freight and contribution
margin into one commercial decision. Sales and planning teams can compare
offers, inspect the calculations and decide what to promise the customer.

[Four agents](#four-commercial-agents) · [Example order](#one-order-four-perspectives) · [Decision engine](#decision-engine) · [Quick start](#quick-start) · [Technical guide](TECHNICAL_GUIDE.md)

## Four commercial agents

The OrderMind architecture assigns four roles to a commercial assistant.
Each role answers a different question about the same order.

| Agent | Commercial question | Deliverable |
| --- | --- | --- |
| **Order Intake** | What exactly did the buyer request? | A structured order with source excerpts, verified design references and questions for missing details |
| **Commercial Negotiation** | Which terms can we change while protecting the customer's priorities? | A comparison of feasible offers showing the effect of price, quantity and delivery date on margin |
| **Contract and Policy Investigation** | Which agreement governs this offer? | Applicable clauses with the document version, effective date and source location, plus any conflicts requiring review |
| **Commercial Follow-up** | What should we communicate next? | A clarification, counteroffer or internal approval draft for the manager to review |

## One order, four perspectives

An illustrative exchange with a packaging buyer in Morocco shows how the roles fit together.

> Bonjour, nous souhaitons commander 15 000 cartons, comme la dernière fois.
> Livraison à Tanger avant le 19 mars 2027. Notre budget maximum est de
> 10 MAD par carton, transport compris.

### 1. Order Intake

The phrase *avant le 19 mars* makes **18 March** the last acceptable delivery
date. The 10 MAD ceiling includes freight. The phrase *comme la dernière fois*
identifies a previous design, so the manager must select the buyer before
the assistant can investigate the order history.

### 2. Commercial Negotiation

The buyer has two constraints. To find out which one is easier to relax,
compare the earliest delivery within budget with the lowest viable price
that meets the deadline. The factory engine checks each option against
available materials, machine time, transport and the margin requirement.

### 3. Contract and Policy Investigation

Before offering a discount, check the agreement in force for the selected
customer. Trace the applicable price and freight terms to their clauses.
If an amendment conflicts with the general policy, flag the discrepancy for
the manager before quoting.

### 4. Commercial Follow-up

If the original terms cannot be met together, a manager can review a
clarification like this one before making a commitment.

> Bonjour, pour vos 15 000 cartons à destination de Tanger, quelle est votre
> priorité si un ajustement est nécessaire : une livraison au plus tard le
> 18 mars ou le maintien du plafond de 10 MAD par carton, transport compris ?

## Decision engine

The engine checks the original request and revised offers using the same
business rules. The commercial manager retains authority over approvals,
customer communications and commitments.

```mermaid
flowchart LR
    A[Order terms] --> B[Buyer and design]
    B --> C[Finished stock]
    C -->|Shortfall| D[Materials and procurement]
    D --> E[Production schedule]
    C -->|Stock covers order| F[Delivery plan]
    E --> F
    F --> G[Costs and margin]
    G --> H[Recommendation and evidence]
```

| Recommendation | Meaning |
| --- | --- |
| **ACCEPT** | The evaluated terms meet the applicable requirements. |
| **RENEGOTIATE** | A verified change to the offer makes it viable. |
| **NEEDS_CLARIFICATION** | Essential information is missing from the request. |
| **REVIEW** | An approval or unresolved operational question requires human judgment. |
| **REJECT** | The engine found no acceptable solution under the applicable rules. |

## Quick start

The local edition includes a browser workspace and a fictional factory in
Casablanca with 100 customer requests. Each evaluation starts from the same
7 March 2027 snapshot. Comparing scenarios leaves inventory and machine
capacity unchanged.

Use Windows PowerShell with Git, Python 3.11 and PostgreSQL 18 command-line
tools on PATH.

```powershell
git clone https://github.com/HamzaSabbar/OrderMind.git
Set-Location OrderMind
.\scripts\setup.ps1
.\scripts\start.ps1
```

Open the [dashboard](http://127.0.0.1:8000/), [order form](http://127.0.0.1:8000/intake)
or [API documentation](http://127.0.0.1:8000/docs). Keep the terminal open.

### Try a verified example

1. Select customer **C007** and product **BOX005**.
2. Enter **3,000 boxes** for delivery to **Fez** by **19 March 2027**.
3. Set a ceiling of **4.35 MAD per box**, include freight and choose automatic pricing.
4. Select **Preview** and inspect the price and margin breakdown.

The reference result is **4.12 MAD per box** with a **31.62% contribution
margin**. Save an evaluation to compare alternative terms against the original.

## Engineering

| Component | Technology |
| --- | --- |
| Browser workspace | Jinja2, HTML, CSS, JavaScript, SVG |
| Application and APIs | Python 3.11, FastAPI, Uvicorn, Pydantic |
| Commercial calculations | Python services and decimal arithmetic |
| Persistence | PostgreSQL 18, SQLAlchemy, Psycopg, Alembic |
| Supplier and carrier simulators | HTTPX and REST APIs |
| Intake orchestration | Asyncio, structured tool calls, evidence validation and a provider-neutral adapter |
| Verification | Pytest, Playwright, Ruff |

The browser uses manual intake. The offline intake tests use a scripted
model and require no API credentials. The [technical guide](TECHNICAL_GUIDE.md)
covers configuration, data boundaries, service interfaces and verification.

With the local services running, use a second PowerShell window in the project directory.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check app scripts tests migrations
```
