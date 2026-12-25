# MVP 0.1.2 · Controlled intake tools

[Argument and reply types](../app/schemas/intake_tools.py) · [Session](../app/services/intake_tools.py) · [Tests](../tests/test_intake_tools.py) · [Review contract](intake-review.md)

## What the assistant can request

Only expose the five names in `ARGUMENTS` through `IntakeTools.call(name, arguments)`. Each call validates its arguments before invoking a service. Any additional field is rejected. Responses are explicit Pydantic projections with an application-generated call ID. Keep all other Python methods private to the application.

| Tool | Accepted arguments | Result and limits |
|---|---|---|
| search_buyers | query, 2–100 characters after trimming | Up to five existing customers and five prospects. Type, ID and name only. A match never selects an account. |
| read_buyer_context | Optional site_id | Selected buyer, up to five recent historical designs and ten sites. A specific site must belong to the selection. No historic prices, contacts, contract details or full addresses. |
| resolve_design | SKU with product_id, HISTORY with history_id, PREVIOUS_ORDER or CUSTOM | Exact catalog match or a verified delivered design. Unknown, custom and unverified designs require technical review. A direct SKU does not read history. |
| read_price_basis | product_id | Selected buyer's negotiated rate or the standard catalog rate when no agreement applies. Invalid rates require review. Freight and final pricing stay with the engine. |
| preview_confirmed_order | Empty object | Recommendation, missing fields, constraints and required approvals from a direct preview of the confirmed request. No save or reservation. |

## Application responsibilities

1. Create a new session per message and manager. Pass the actual timezone-aware receipt time when available. The default is the factory snapshot. Serialize calls within a session. Never share a session across users, requests or concurrent workers.
2. Search results are suggestions. After a manager action call `select_buyer` with an existing customer, saved prospect or unsaved prospect. A prospect whose name matches a customer retains prospect status. Use `None` to clear the selection.
3. Resolve previous orders through the same ownership, date and tie-breaking rule as the engine. History ends at the earlier of the UTC request date and factory snapshot. Saved sites and pricing are current records. The underlying data offers no historical rate versions.
4. Pass claims to `assess` using the returned call ID and record ID. Context history is for discovery. Only a verified design supplies SKU evidence. Site evidence includes the workspace revision. Factory rate evidence must match the reviewed SKU. It cannot supply the customer's ceiling or the final proposal.
5. On buyer change discard displayed results and any model conversation containing old private data. The session clears evidence and confirmation even when the same account is selected again. Rebuild candidates with `assess`. Discard the entire session when replacing a message.
6. When the manager explicitly approves the exact inputs, call `confirm` with the immutable OrderRequest and optional workspace site UUID. Only then offer preview. Call `invalidate_confirmation` on any form edit. Reassessment or buyer selection also cancels confirmation. A changed site revision requires fresh confirmation.
7. Treat `ToolDenied` as a request for correction or selection. Handle service outages separately and offer manual completion. Never send raw exceptions, database records, other sessions or credentials to a model.

## Example from the sample factory

For C007 at the opening snapshot, the previous design comes from H00700 and is BOX012. For a request dated 11 February 2027, H00698 is the latest eligible record and yields BOX024. A history ID owned by another customer provides no SKU. An unrelated buyer's receiving site is denied.

These are internal tools. Model connections, call budgets and browser controls belong to subsequent phases. Negotiation, document retrieval, saves, communications and approvals are outside the tool list.

## Local verification

Run with the normal local database and simulators available. Test workspace edits are rolled back.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/test_intake_tools.py tests/test_intake_review.py tests/test_buyers.py tests/test_intake.py tests/test_intake_api.py
```
