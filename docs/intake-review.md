# MVP 0.1.2 · Evidence and manager review

[Contract types](../app/schemas/intake_review.py) · [Review service](../app/services/intake_review.py) · [Executable examples](../tests/test_intake_review.py)

The review service is an in-memory boundary between a future extractor and the commercial manager. It accepts suggested fields and produces a review sheet. It never constructs an OrderRequest, confirms a customer, looks up records, contacts a model or writes data.

## What a manager sees in a review

| Message or evidence | Supported value | Still open |
|---|---|---|
| avant le 19 mars | BEFORE with the original quote | Delivery date including year |
| on or before 19 March 2027 | BY and 2027-03-19 | Manager review |
| Same as last time | PREVIOUS_ORDER | Select buyer and investigate delivered history |
| 20 pallets | 20 and PALLET | No conversion into boxes |
| 500 total | Budget amount 500 and TOTAL | Per-box ceiling, currency and tax if absent |
| 9 or 12 per box | Both alternatives with their sources | Which ceiling applies? |
| No freight instruction | No freight value | Should the price include delivery? |

## How to call the contract

1. Keep the unmodified message with its application-assigned source ID in memory. Supply one Claim per suggested field or alternative. Reuse the full phrase for both deadline and deadline type. Use zero-based Python Unicode character offsets, end exclusive. Convert browser UTF-16 offsets before submission. Do not trim or normalize the original.
2. The extractor can cite a Span or a LookupReference. Its optional normalized value is checked against the cited evidence. Use integers for quantities, booleans for freight, decimal strings for prices and ISO dates. Never send confidence, correction actions, approval state or tool results as part of a claim.
3. Call review with trusted application inputs. Supply year_context only for an explicitly established four-digit delivery year. Never use the clock, receipt year or snapshot year as a fallback. Supply only current, authorized tool results. Each reference binds a call ID and record ID. Private records require a buyer ID matching the application selection. Reserve unscoped records for public data. Phase 3 owns authorization, freshness, field restrictions and selection changes.
4. Render candidates with their origins and exact evidence. Show conflicts and clarification reasons beside unresolved fields. Unknown freight has no candidate. Missing optional information can be absent without a question. An unsupported value is omitted. A valid quote can remain attached to the question.
5. Apply corrections through trusted ManagerCorrection objects with action IDs. Re-run review on the original claims. Keep prior results available during review if the manager needs to inspect earlier evidence. Every result still requires manager review. No save or transfer is implemented here.

## Limits and checks

SUPPORTED means the supplied evidence passed the implemented checks. An exact quote alone cannot verify customer identity, catalog ownership, whether a quoted reply is current or whether the extractor omitted competing terms. The bilingual phrase list is deliberately limited. Unsupported constructions can require manual completion. This phase validates submitted claims and does not read arbitrary messages on its own.

Run the offline contract and baseline tests from the project root.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/test_intake_review.py tests/test_intake_benchmark.py
```
