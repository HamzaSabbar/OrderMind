# OrderMind MVP 0.1 acceptance results

**Passed for the supplied opening state.** The factory clock was 2027-03-07T08:00:00+00:00.
The live run started at 2026-12-24T00:22:43.775855+00:00 and ended at 2026-12-24T00:26:00.739940+00:00.
[Per-order results](orders.csv) list terms, constraints, approvals and both response times.

## Recommendations

| Outcome | Independent orders |
| --- | ---: |
| ACCEPT | 28 |
| RENEGOTIATE | 21 |
| REVIEW | 31 |
| REJECT | 6 |
| NEEDS_CLARIFICATION | 14 |

Each call starts from the same inventory and capacity. These counts cannot
be used to promise simultaneous fulfillment.

## Verified evidence

| Check | Count |
| --- | ---: |
| Component rounding differences | 17 |
| Inconclusive searches | 8 |
| Machine segments | 338 |
| Margin rejections | 5 |
| Opening costed plans | 77 |
| Overnight pauses | 34 |
| Production schedules | 91 |
| Rechecked alternatives | 40 |
| Reviews for internal approval | 23 |
| Shipments | 157 |
| Supply rejections | 1 |

Plan counts include opening and revised scenarios. A shipment or machine
segment can appear in both. Checks compare retrieved schedules, bills of
materials, prices, delivery requirements, quotes and pool limits against
PostgreSQL records and the simulator catalogs. Each model must serialize back
to the full response. The audit calculates costs from quantities and rates.

In 17 plans the sum of displayed components differs from the
displayed total by at most 0.01 MAD.
The CSV shows the signed difference. Totals and margin checks use unrounded
amounts. Rounded cost lines are for presentation only.

The following scheduling searches remain inconclusive and require human
review. CMD004, CMD005, CMD012, CMD022, CMD025, CMD044, CMD057, CMD071.

## Repeatability and state

All 200 local POST requests returned HTTP 200. All 100 parsed response pairs
matched when the order sequence was reversed. Sorted row fingerprints of
all 23 factory tables and the local hold-file state matched before and after
each pass. No partner hold files were present. These are boundary checks,
not a continuous trace of all activity.

## Response times

| Metric | Milliseconds |
| --- | ---: |
| Median | 589.3 |
| Mean | 972.5 |
| 95th percentile | 3303.2 |
| Maximum (CMD034) | 11955.3 |

The client sent one request at a time over a reused loopback connection,
timed through receipt of the response body. Percentiles use nearest rank.
These measurements describe the local run only. They do not establish a
concurrent throughput target or a production service guarantee.
