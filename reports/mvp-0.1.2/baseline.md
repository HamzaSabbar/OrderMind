# MVP 0.1.2 · Intake baseline v1

**Decision** | Keep the simple parser as a comparator. Its performance on repeated English templates leaves little room to improve the explicit fields there. French text, varied wording and history-dependent requests merit separate trials. Human speed, verified evidence, confirmed buyer selection and the value of model calls are still unmeasured.

## First frozen run

| Track | Explicit critical values | All literal fields and clarification set correct | Unnecessary questions |
|---|---:|---:|---:|
| English development | 277/277 | 32/32 | 0 |
| English held-out template | 60/60 | 3/7 | 0 |
| English challenge | 31/33 | 2/4 | 2 |
| French challenge | 14/33 | 0/4 | 19 |
| JSON control | 259/259 | 30/30 | 0 |

The held-out description included destination text in CMD011, CMD014, CMD041 and CMD065. EN1 lost a price and EN2 lost a city. French failures included all four quantities, cities and freight terms. No unsupported critical values, wrong customer IDs or missed required clarification flags appeared in these cases. A matched ID alone does not verify an account.

Six emails and seven controls require historical resolution. The comparator attempted none. The scorer separately counts a correct history ID and resolved SKU pair, attempts and eligible cases. A literal repeat request leaves the product ID empty. Copying a historical SKU into that field is an unsupported assumption.

## How to reproduce on Windows

From the project root with the existing virtual environment, run the following in PowerShell. Each new run uses a fresh output file. Preparation preserves existing timing entries.

```powershell
$python = ".venv/Scripts/python.exe"
& $python -m scripts.intake_benchmark prepare
$run = ".local/intake-v1/$([guid]::NewGuid()).jsonl"
& $python -m scripts.intake_benchmark baseline --run $run
& $python -m scripts.intake_benchmark score --run $run --sha256 b88b3b2018a9114d925475908672cad82369f357b1b11b56bf556423c1392fd6
& $python -m pytest -q tests/test_intake_benchmark.py
```

The hash above identifies the v1 comparator output. For a different run, retain its printed hash before scoring and pass that value instead. The scorer checks the frozen bytes, input fingerprint and case coverage before opening answers. This detects accidental changes. A future model must be isolated from the repository and labels. Supply only one body at a time, keeping case IDs in the runner. The JSON control is a direct field copy with deterministic clarification rules. Never send controls, the manifest, labels, pending orders, decisions or answer indexes to a model.

## Sampling and labels

The [inventory](../../benchmarks/intake/v1/inventory.csv) pins source hashes, language, family, flags and assignment. The manifest routes files only. All 40 emails are English. The seven beginning their request with “Can your team” form the reserved family. CMD081 shares C014 with that family and is excluded. The remaining 32 cover three other families. Across the emails there are six repeats, three vague designs, two missing budgets and one unspecified freight term. The 30 PDFs are inventoried only. The 30 JSON controls are reported separately. Never pool these tracks.

Source templates were inspected during design. The reserved group measures regression across templates. Seven synthetic emails cannot establish blind generalization or readiness for commercial use. Keep these results fixed and add fresh unseen requests for independent validation.

The eight [new prompts](../../benchmarks/intake/v1/cases.jsonl) have separately authored [provisional answers](../../benchmarks/intake/v1/labels/expected.jsonl) written before the comparator. Pairs 1–4 cover a prospect, conflicting ceilings, a superseded quote and an ambiguous numeric date. An independent bilingual reviewer should label the prompts without seeing the predictions, reconcile differences and version any changes before release testing. For CMD021 and CMD064 the source omits MAD, so the literal scoring reference uses an empty currency in memory. Original files remain unchanged.

Correct explicit values are divided by all stated critical values. Missing predictions count as errors. Empty reference fields earn no credit and filling them is counted separately. The scoring command breaks results down by language and field for customer, SKU, quantity, city, date, deadline inclusivity, ceiling, currency and freight inclusion. Exact cases also require the description, reference and clarification set. History is scored independently.

## Timed exercise · human results pending

1. Run preparation and open `.local/intake-v1/timings.csv`. Use a separate copy for each operator and method. Use an alias. Keep the supplied order for the first session. Rotate the order and alternate methods across participants in later trials to limit practice effects.
2. Start the normal local app with `.\scripts\start.ps1` if needed. Open a fresh [manual intake form](http://127.0.0.1:8000/intake). Keep answer keys and parser output out of sight. Use CMD005 as untimed practice from the supplied emails.
3. Start a stopwatch when opening the matching file in `.local/intake-v1/exercise`. Enter only supported details. Count each field changed after its first entry. Use Preview where possible. Include reading, review and corrections. Avoid Save draft and Save and evaluate.
4. Stop when the manager confirms the reviewed entry or can state exactly what needs clarification. Record total seconds, corrections, missing details and outcome. Use ready, needs clarification, blocked or interrupted. Leave unknowns blank and record form limitations in notes. Never invent terms just to reach Preview.
5. A reviewer checks the entry and questions against the source before clearing the form. Record missed fields, reviewer alias and any incorrect values. Mark unresolved errors as incorrect. Report all failures separately and keep clarification time separate from time to a correct completed request.
6. Compare matched correct cases by operator and language across manual, parser-assisted, single-call and tool-assisted entry once available. Report counts, median seconds and corrections. Calculate time saved as 100 × (1 − assisted median / manual median). The target is 60%. The explicit critical value target is 98% on held-out cases. Review every critical error and check verified origins and silent assumptions separately before any rollout.

No human observations or model results have been recorded. No provider or credentials are required for this exercise.
