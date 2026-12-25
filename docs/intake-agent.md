# MVP 0.1.2 · Offline intake orchestration

[Model boundary](../app/integrations/intake_model.py) · [Wire format](../app/schemas/intake_agent.py) · [Workflow](../app/services/intake_agent.py) · [Executable scenarios](../tests/test_intake_agent.py)

## Current decision

The default is disabled. The only implemented model is a scripted test double. It returns predetermined suggestions and makes no network requests. The application has no live model credentials, provider SDK, paid budget or automatic model selection. The manual form stays available. Browser integration belongs to Phase 5.

The user chose provider-neutral development and offline verification. A future, separately authorized comparison may use synthetic cases and supplied sample factory data. That scope excludes real customer data, personal workspace records, credentials, expected labels and stored decisions. Use an isolated sample workspace. A live trial still requires approval of the provider, permitted fields, hosting, retention, deletion, credential storage and a cost limit. No such trial has been run. Select a provider only after comparing eligible models on the same labeled inputs against the parser and a single structured call.

## One order, step by step

1. The application creates one IntakeAgent for a single original message and receipt time. Keep sessions separate by manager and order. Use a fresh instance if the message or selected account changes. Only the application supplies a manager selection.
2. Await run(). The adapter receives a versioned instruction, allowed argument schemas, the response schema and a separate untrusted data object. That object contains the message, prior claims and issued tool results. Each turn returns claims and requested calls. The model has no direct database, browser or application access.
3. The application checks claims against the [evidence contract](intake-review.md). It restricts lookups through the [controlled tools](intake-tools.md). An exact SKU skips historical investigation. A repeat can request the latest delivered design. An explicit historical ID must occur in the source. A factory price must correspond to the reviewed SKU.
4. SELECT_BUYER pauses before account-specific work. A search returns matches to the manager. Resume the same instance with run(buyer=selection) after selection. Prior public tool responses are cleared, literal claims remain, and the original run ID, limits and pending operations continue. No account is selected from a name match.
5. REVIEW returns suggestions for human review. Check all open questions and evidence. MANUAL gives a reason and any retained candidates for the manual form. Neither state authorizes acceptance. Use correct() for manager edits where available. A timed-out session is terminal, so carry the returned suggestions to manual intake and discard the session.
6. After explicit manager confirmation only, the application can call preview() with the reviewed immutable request and optional site ID. The manager selection must match. Preview runs separately from the model, records its own duration and clears confirmation. It never saves a draft or evaluation. For a direct request without a prior selection, use the existing manual confirmation and preview path.

## Limits and measurement

| Control | Default |
|---|---|
| Model rounds | 4 per intake |
| Read tool calls | 8 per intake, duplicate normalized calls stopped |
| Active workflow time | 30 seconds across calls and lookups. Human wait and engine preview excluded |
| Message | 12,000 UTF-8 bytes |
| Serialized request | 48,000 bytes per round including schemas and evidence |
| Output | 2,048 tokens and 16,384 bytes per round |
| Spend | Zero micro-USD per intake |

The byte and output caps are provisional engineering settings. The scripted adapter counts one unit per UTF-8 output byte as a conservative test proxy. Future adapters must provide versioned identifiers, an upper cost estimate before dispatch, a cancellable stateless request with output and time limits, and trusted usage metadata separate from generated text. A timed-out worker performing a synchronous local read may finish in the background. Its result is ignored and cannot resume the workflow.

The returned audit and application log use a generated run ID, model and prompt versions, stage outcomes, field names and statuses, source offsets or lookup call IDs, corrected field names, timings and reported usage. No quotes, customer names, price values, raw arguments, provider exceptions, credentials or reasoning are logged by the workflow. The full review and search matches contain sensitive material. Keep those objects in memory and out of routine logs.

## Verification

Run from the repository root with the local sample database and simulators available. No model account is needed.

```powershell
.venv/Scripts/python.exe -m pytest -q tests/test_intake_agent.py
.venv/Scripts/python.exe -m pytest -q
```

The repeat-order scenario pauses before a private read, resumes with manager-selected C007 and verifies BOX012 from H00700. Tests also cover disabled mode, malformed responses, unavailable tools, timeouts, conflicting permissions, budget exhaustion and retained evidence. They assess workflow behavior. Real-model accuracy, human time savings and live operating cost remain unmeasured.
