# OrderMind MVP 0.1.1 | Phase 12 release assessment

## Decision

Proceed with supervised local demonstrations and user acceptance testing on
the supplied simulation. Keep a planner responsible for commitments and
approvals. The evaluation covers one order at a time against the opening
state of 7 March 2027 at 08:00 UTC. Transport departures are covered through
24 March 2027. The tests do not establish joint capacity or production
readiness with live enterprise systems.

## Acceptance evidence

| Area | Observed result |
| --- | --- |
| Automated regression | 248 tests passed. Ruff checks and formatting passed across 76 Python files. |
| Opening orders | All 100 results matched the fixed MVP 0.1 reference. Both forward and reverse passes returned the same decisions and evidence. |
| Factory integrity | All 23 table fingerprints matched at each pass boundary. No simulator holds appeared. All 167 supplied files verified. |
| Intake and pricing | Registered buyer C007, 3,000 BOX005 boxes, freight included and 4.35 MAD budget produced 4.12 MAD per box and 31.62% margin in preview. |
| Buyer and site rules | Incomplete receiving conditions retained manufacturing evidence. A feasible first order required commercial review. Unverified routes and custom designs stayed under review. |
| Failure recovery | Simulated supplier failure returned REVIEW. A carrier failure left the inclusive price and margin unknown. After recovery the saved draft evaluated to ACCEPT while its earlier REVIEW remained intact. |
| Scenario integrity | An independent 4,000-box scenario preserved the 3,000-box source draft and its original evaluation. Swapping reversed the quantity difference. |
| Persistence | Edge wrote two drafts, a prospect, a site, three evaluations and a scenario through HTTP. A fresh browser context opened the records. A second Python process verified the results after the test server shut down and migrations were reapplied. |
| Financial checks | Independently recomputed revenue, contribution and margin for the baseline and scenario at 4.20 MAD per box. The automated threshold test distinguishes a true 15% margin from a lower value that rounds to 15.00%. |
| Isolation | Temporary test databases were removed. All six tables in the working workspace were empty after testing. |

The [opening-order audit](validation.md) and [order-level CSV](orders.csv)
contain the two-pass results. The report title refers to the MVP 0.1
compatibility contract tested by MVP 0.1.1. The 100 independent requests
cover 1,608,000 boxes. The outcomes were 28 ACCEPT, 21 RENEGOTIATE,
31 REVIEW, 14 NEEDS_CLARIFICATION and 6 REJECT.

## Findings and operating limits

- Mixed comparisons previously used a customer name on one side and an
  account ID on the other. Both sides now use buyer identifiers when
  available. The browser regression verifies that the same C007 buyer
  appears unchanged and disappears when filtering for differences.
- Eight schedule searches were inconclusive. Keep CMD004, CMD005, CMD012,
  CMD022, CMD025, CMD044, CMD057 and CMD071 with a planner. The other 23
  reviews required internal approval.
- For 17 plans, displayed cost components differed from the displayed
  total by at most 0.01 MAD. Margin checks use unrounded values.
- The 200 sequential local HTTP calls had a median of 0.59 seconds and a
  95th percentile of 3.30 seconds. CMD034 took up to 11.96 seconds.
  These measurements include local machine contention. Concurrent-user
  capacity and live partner reliability remain untested.
- Browser coverage used Microsoft Edge on Windows, including narrow
  viewport checks. The release has no approval execution, booking,
  reservation or outbound messaging workflow.

## Suggested user acceptance walkthrough

1. Open [CMD002](http://127.0.0.1:8000/orders?q=CMD002), re-evaluate and
   verify that 250 available boxes leave 13,750 to produce.
2. Preview C007 using the terms above, the registered Fez site, automatic
   pricing and delivery by 19 March. Check the quoted freight of 0.13 MAD.
3. Save the request and create a 4,000-box scenario. Compare the two
   quantities, then reopen the original evaluation and confirm 3,000 boxes.
4. Enter a prospect and leave receiving details incomplete. Confirm the
   questions, then provide the site details and check the approval requirement.

Steps that save data create workspace history. Use the
[repeatable release checks](../../TECHNICAL_GUIDE.md#mvp-011-release-checks-phase-12)
for isolated verification instead of saving demonstration records.
