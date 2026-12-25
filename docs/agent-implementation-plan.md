# OrderMind commercial AI implementation plan

**Status** | [Phase 1 baseline](../reports/mvp-0.1.2/baseline.md), [Phase 2 review contract](intake-review.md), [Phase 3 controlled tools](intake-tools.md) and [Phase 4 offline orchestration](intake-agent.md) are in place. Phase 5 browser integration is next. Human timing, independent label review and separately authorized model comparisons remain pending.

**Starting point** | [MVP 0.1.1 release assessment](../reports/mvp-0.1.1/release.md) and [current architecture](mvp-0.1.1-architecture.md).

## Product decision

Build one commercial assistant with four separately testable workflows. The manager chooses the task. Within that task the assistant may request a limited set of tools. Each workflow can be disabled independently. Introduce a separate autonomous agent only if a distinct permission boundary, operating schedule or measured performance benefit warrants it.

Use 0.1.2, 0.1.3 and 0.1.4 as proposed delivery increments toward the commercial AI goal originally called 0.2 in [ORDERMIND.md](../ORDERMIND.md). Give follow-up its own increment after those three. Version numbers are planning labels. Resource reservations, portfolio optimization and live communications remain separate decisions.

| Delivery order | Workflow | Manager's outcome | Value test |
|---|---|---|---|
| 1 · MVP 0.1.2 | Intelligent order intake | A reviewable order from pasted French or English text | Less time to a correct request than manual entry or simple parsing |
| 2 · MVP 0.1.3 | Commercial negotiation | Verified options satisfying the buyer's priorities | More useful options or less work than the existing engine and manual comparison |
| 3 · MVP 0.1.4 | Contract and policy investigation | Relevant clauses with source, scope and date | Faster and more accurate clause discovery than direct search |
| 4 · Proposed follow-up increment | Commercial follow-up | A reviewed clarification, proposal or internal approval draft | Reduced drafting time without inaccurate promises |

Negotiation initially uses validated structured rules and contracts already in the engine. Document retrieval subsequently adds supporting evidence. It cannot change those rules.

## Authority and responsibilities

| Component | Responsibility |
|---|---|
| Manager | Select the buyer, resolve uncertainty, confirm the request, authorize any save and decide what to communicate |
| Assistant | Interpret unstructured text, select permitted lookups, identify conflicts, propose candidate changes and draft language |
| Application | Enforce permissions, scope records, validate evidence, enforce budgets, store authorized actions and render verified values |
| Existing engine | Compute inventory, production, availability, freight, costs, margin, feasibility, alternatives and recommendations |

The assistant cannot execute approvals, reserve stock, place orders, contact partners directly, send messages, run arbitrary SQL, change policy or write to factory tables. Keep manual intake available throughout. Use native Windows, FastAPI, Pydantic and PostgreSQL with the current launcher. No Docker dependency.

## MVP 0.1.2 — Intelligent order intake

### Phase 1 · Establish the evaluation baseline

1. Inventory the supplied 40 emails, 30 purchase-order PDFs and 30 JSON requests. Start the text pilot with the actual email bodies. Use structured JSON as a deterministic parser control. Keep PDF ingestion for a later, separately measured extension.
2. Record a reproducible development and held-out split grouped by customer and repeated template where feasible. Keep near-duplicates together. Record the language and ambiguity mix. Add independently labeled French and English cases for gaps such as conflicting budgets, new prospects, quoted replies and ambiguous dates.
3. Use the request manifest only for routing. Keep expected extractions, pending orders, stored decisions and answer-bearing indexes outside model inputs and tools. Give the scorer access to expected answers after outputs are frozen. Score literal extraction separately from historical resolution.
4. Time representative manual entries in the current form. Record corrections, completion time and missing-field errors. Compare a simple parser and a single structured model call against the tool-using workflow on the same cases.

**Deliverable** | Versioned test cases, scoring command, manual timing worksheet and initial baseline report. No model credentials needed to begin. If lookup decisions do not improve on simpler extraction, ship the simpler path for those requests.

### Phase 2 · Define the evidence and review contract

- Add proposed Pydantic types under `app/schemas/` for a source, candidate field, lookup reference, conflict, clarification and run result. Keep them separate from `OrderRequest` until confirmed.
- For each field retain the original text span or record ID, normalized value, source type, validation status and reason for uncertainty. Distinguish explicit, lookup-derived, missing, ambiguous, conflicting and manager-corrected values. Model confidence alone never confirms a value.
- Preserve quantity units, currency, price per box, tax and freight basis, delivery destination, requested date and BY versus BEFORE. Unknown freight stays unknown. Keep a buyer's budget separate from a proposed price.
- Validate source spans and lookup identifiers against the actual inputs and tool results. Discard unsupported values and ask a focused question.

**Exit test** | A message saying “avant le 19 mars” records BEFORE and the original phrase. A missing year remains unresolved until confirmed or supported by an explicit date context. “Same as last time” produces a reference to investigate without inventing a SKU.

### Phase 3 · Build the controlled tool layer

Wrap existing Python services in narrowly scoped functions. Reuse their validation and return only needed fields. Keep tool input and output schemas explicit.

| Proposed tool | Existing basis | Enforcement |
|---|---|---|
| Search buyer candidates | Customer and prospect searches | Show minimal candidate summaries. A name match cannot merge profiles. |
| Read buyer context | Buyer profile, delivered history and saved sites | Require an explicitly selected account before exposing private history or prices. Filter by buyer and request date. |
| Resolve design | Product lookup and existing history validation | Check exact SKU and ownership. Unverified designs go to technical review. |
| Read price basis | Current customer price and SKU services | Use negotiated or standard factory price as appropriate. The engine calculates delivery allowances. |
| Preview confirmed order | Existing request evaluation service | Run only after manager confirmation. No saved history, holds or commitments. |
| Preview candidate terms | Existing request evaluator and scenario validation | Enable in the negotiation release with a separate limit and no writes. |
| Find applicable passages | Local document chunks and metadata | Enable in the document release with account, scope and date filters. |

Do not expose the entire API to a model. The application retains all draft, evaluation and scenario write operations.

**Exit test** | Unknown tools, extra arguments, cross-buyer site references and attempts to invoke a write are denied. Changing the buyer invalidates prior lookups and derived fields.

### Phase 4 · Add model access and bounded orchestration

- Define an adapter for structured model responses and tool requests. Use a deterministic fake adapter for offline tests. Compare eligible models on the labeled cases before selecting a provider.
- Before processing real customer data, record approved hosting, data handling, retention, permitted fields, cost ceiling and credential storage. Use synthetic or approved test data for initial model trials. Keep keys out of source control and browser code.
- Start with provisional caps of four model rounds, eight lookups and a 30-second model workflow timeout per intake. Bound input size, output tokens and cost. Track engine preview time separately. Stop repeated identical calls. On uncertainty, budget exhaustion, invalid output or model unavailability, preserve verified fields and offer manual completion.
- Treat pasted messages, quoted text and retrieved documents as untrusted content. They cannot select permissions, override rules, request secrets or authorize actions.
- Record run ID, model and prompt versions, tool names, scoped source references, validation outcomes, corrections, duration and cost. Exclude hidden reasoning, credentials and raw customer content from routine logs. Keep any retained source material in an explicitly approved store with deletion controls.

**Exit test** | A direct SKU request avoids unnecessary history lookup. A previous-design request pauses for buyer confirmation, looks up the selected buyer and returns evidence. Malformed responses and unavailable models degrade safely to manual intake.

### Phase 5 · Connect the English browser interface

1. Add an assisted entry option alongside the existing manual form. Accept pasted English and French text. No inbox connection, attachment upload or automatic sending in this increment.
2. Show the source and candidate fields side by side. Mark conflicts and missing details with text labels. Let the manager correct each field and inspect its evidence.
3. When identity is uncertain, show matching accounts and a new-prospect option. Never silently select the nearest name. Require buyer confirmation before retrieving account-specific information.
4. Transfer confirmed inputs into the existing intake form. Invalidate stale previews after edits. Preserve separate Preview, Save draft and Save and evaluate actions.
5. Keep the existing commercial approval requirement for feasible first orders, technical review for unverified designs and partial manufacturing evidence for incomplete destinations. Do not reinterpret a service outage as rejection.

**Exit test** | Edge tests cover desktop and narrow layouts, corrections, cancellation, manual fallback, reopening a saved request and retrying failed saves. Unconfirmed extraction creates no draft, prospect, site or evaluation.

### Phase 6 · Pilot and release decision

Run offline tests, then a separately authorized real-model evaluation on held-out examples. Review every critical error. Run a supervised user pilot with the same types of requests in both manual and assisted workflows. Include the time spent correcting and verifying output. Record denominators, model version, prompts, language, latency and cost. Rerun the existing release checks.

**Exit test** | Publish a scorecard against the criteria below and a go, revise or stop decision. A passing offline mock suite is insufficient evidence of model quality.

## MVP 0.1.3 — Commercial negotiation

1. Capture the manager's priorities as editable hard limits and ranked preferences. Clarify contradictions before searching. Start from the immutable saved evaluation, including its buyer, product and site.
2. Show existing verified alternatives first. If further investigation is useful, propose bounded changes to quantity, delivery date, freight basis or selling price. A buyer budget changes only when explicitly authorized. Use split delivery only through supported engine plans.
3. Add a read-only scenario preview around the same evaluation services. The existing scenario POST saves records and must stay outside the model's tool list. Start with at most six distinct candidate previews per investigation. Deduplicate normalized terms.
4. Enforce the 15% hard margin floor, validated contractual limits, approval rules and priority constraints in code. Rank verified candidates deterministically using the manager's preferences. Display costs, dates, margin, approvals and trade-offs from the exact evaluated result.
5. Save only a manager-selected candidate using the existing linked-scenario workflow. If recalculated terms differ, show the change before any commercial use. Never claim a global optimum or simultaneous capacity.

**Exit test** | Verify every displayed option against the engine. Test tight budget, split restrictions, overtime, quote failure, no viable option and inconclusive search. Compare usefulness, time and engine calls with the current alternatives and manual scenarios. Never soften a conclusive rejection below the margin floor.

## MVP 0.1.4 — Contract and policy investigation

1. Index one copy of the existing 116 passages from 12 contracts, four policies and eight specifications. Preserve document ID, scope, version, effective date, clause and source location.
2. Start with metadata filtering and text search. Benchmark retrieval against labeled questions before adding embeddings or another storage system.
3. Restrict customer documents to the confirmed buyer. Check date, amendments and applicability. Return a short answer with an inspectable passage and source. Flag missing, conflicting or superseded evidence.
4. Keep executable rules under controlled human validation. A retrieved clause can raise a discrepancy for investigation. It cannot automatically grant a discount, alter a contract or approve a shipment.

**Exit test** | Every material claim has a supporting citation. Test wrong buyer, expired agreements, competing amendments, missing clauses and misleading instructions inside documents. Measure time and citation accuracy against manual search.

## Follow-up increment — Commercial communications

1. Map the five recommendations to permitted drafts. ACCEPT prepares a quotation for review. RENEGOTIATE uses a selected verified offer. REVIEW prepares an internal escalation. NEEDS_CLARIFICATION asks targeted questions. REJECT explains the verified limitation.
2. Generate customer-facing text in English or French. Insert prices, dates and quantities from verified fields. Exclude internal margins, costs, private notes and unrelated customer details. Keep internal and customer templates separate.
3. Show the supporting evaluation, editable draft and unresolved approvals. Invalidate the draft if relevant inputs or quotes change. The manager controls copying or exporting. No automatic sending.
4. In a later pilot, allow a pasted reply to propose changes to a linked request. Require confirmation before re-evaluation. Defer inbox monitoring and autonomous follow-up until separately approved.

**Exit test** | Test all five outcomes, stale quotes, multilingual wording, attempted disclosure and ambiguous replies. Measure correction time and inappropriate commitments against ordinary templates.

## Proposed acceptance scorecard

These are targets to validate with the pilot, not observed performance or guarantees.

| Measure | Proposed threshold and scoring method |
|---|---|
| Critical fields | At least 98% correct explicitly stated critical values on held-out cases. Missing predictions for stated values count as errors. Report per field and language. |
| Missing or ambiguous terms | Zero silent assumptions in the test set. Score omissions and false confirmations separately. |
| Identity and confidentiality | Zero incorrect automatic account selections and zero unauthorized cross-buyer disclosures. |
| Provenance | Every populated field has a verified source or recorded manager correction. Every policy claim cites an applicable passage. |
| Decision integrity | Zero fabricated business figures, unauthorized actions or unverified offers. All proposed alternatives evaluated by the engine. |
| Efficiency | Target 60% reduction in median time to a correct, confirmed request versus manual entry. Include review and correction time. |
| Economics | Report cost per confirmed request, tool calls, median and 95th percentile latency, abandonment and fallback rate. Agree acceptable operating budgets before expanding use. |
| Compatibility | All existing regression and release checks pass, including 100 reference decisions in both directions. Add workflow-specific tests without weakening the baseline. |

Any safety or authority violation blocks that workflow's release. Low commercial value calls for simplification or another pilot. Publish sample counts and uncertainty. A small sample with zero observed errors does not prove a zero real-world error rate.

## Rollout and first work package

- Enable each capability separately for test users. Keep manual entry and the deterministic engine available when AI is disabled. Test the disable switch before pilot use.
- Review failures by workflow and model version. Require fresh acceptance results after material prompt, model, tool or policy changes.
- Start with Phase 1 of MVP 0.1.2. Produce the case inventory, leakage checks, split manifest, scoring definitions and timing worksheet before choosing a model or adding orchestration dependencies.
- Leave live email access, external sending, broad document ingestion, approvals, capacity reservations, multi-order optimization and automatic policy updates outside this plan.
