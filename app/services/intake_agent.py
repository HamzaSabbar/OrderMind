"""Single-message model loop. No browser, storage or live provider is enabled here."""

import asyncio
import json
import logging
import re
from datetime import datetime
from time import monotonic
from uuid import UUID, uuid4

from pydantic import ValidationError

from app.config import SNAPSHOT
from app.integrations.intake_model import INSTRUCTIONS, PROMPT_VERSION, Model
from app.schemas import intake_tools as t
from app.schemas.intake_agent import Audit, Limits, Outcome, Reason, ToolCall, Turn
from app.schemas.intake_review import Claim, LookupReference, ManagerCorrection, Source, Span
from app.schemas.request import OrderRequest
from app.services.intake_tools import ARGUMENTS, Buyer, IntakeTools, ToolDenied

logger = logging.getLogger(__name__)
# Preview runs separately under the manager's authority, never inside a model round.
READS = {k: v for k, v in ARGUMENTS.items() if k != "preview_confirmed_order"}


class Stop(Exception):
    def __init__(self, reason: Reason):
        self.reason = reason


class IntakeAgent:
    """One serial workflow per message. Only a buyer pause can resume."""

    def __init__(
        self,
        source: Source,
        model: Model | None = None,
        *,
        received_at: datetime = SNAPSHOT,
        limits: Limits | None = None,
    ):
        self.source = source
        self.model = model
        self.limits = limits or Limits()
        self.tools = IntakeTools(source, received_at)
        self.run_id = uuid4()
        self.state = "NEW"
        self.reason = "disabled"
        self._claims: list[Claim] = []
        self._corrections: tuple[ManagerCorrection, ...] = ()
        self._review = self.tools.assess(())
        self._results = []
        self._matches: tuple[t.Match, ...] = ()
        self._pending: list[ToolCall] = []
        self._seen = set()
        self._names = []
        self._selected = False
        self._rounds = self._cost = self._tokens = 0
        self._elapsed = self._preview = 0.0
        self._stage = "model_unavailable"

    def _request(self):
        payload = {
            "instructions": INSTRUCTIONS,
            "response_schema": Turn.model_json_schema(),
            "tools": {name: s.model_json_schema() for name, s in READS.items()},
            "buyer_selected": self._selected,
            "untrusted_data": {
                "message": self.source.model_dump(),
                "tool_results": self._results,
                "prior_claims": [c.model_dump(mode="json") for c in self._claims],
            },
        }
        request = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
        if len(request) > self.limits.request_bytes:
            raise Stop("input_limit")
        return request

    def _assess(self):
        self._review = self.tools.assess(tuple(self._claims), corrections=self._corrections)

    async def _turn(self, deadline):
        self._stage = "model_unavailable"
        if self._rounds >= self.limits.rounds:
            raise Stop("round_limit")
        request = self._request()
        cap = self.limits.output_tokens
        max_cost = self.model.upper_cost(request, cap)
        if (
            type(max_cost) is not int
            or max_cost < 0
            or self._cost + max_cost > self.limits.cost_microusd
        ):
            raise Stop("cost_limit")
        self._rounds += 1
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise Stop("timeout")
        result = await self.model.complete(request, output_tokens=cap, timeout=remaining)
        self._stage = "invalid_response"
        self._cost += result.cost_microusd
        self._tokens += result.output_tokens
        if monotonic() >= deadline:
            raise Stop("timeout")
        if result.cost_microusd > max_cost:
            raise Stop("cost_limit")
        if result.output_tokens > cap or len(result.content.encode()) > 16384:
            raise Stop("output_limit")
        try:
            turn = Turn.model_validate_json(result.content)
        except ValidationError:
            raise Stop("invalid_response") from None
        previous = {c.field for c in self._review.candidates}
        before = list(self._claims)
        for claim in turn.claims:
            if claim not in self._claims:
                self._claims.append(claim)
        self._assess()
        # A bad follow-up cannot erase previously verified evidence. Keep real conflicts.
        lost = {
            q.field for q in self._review.clarifications if q.status == "UNSUPPORTED"
        } & previous
        if lost:
            self._claims = before + [c for c in self._claims[len(before) :] if c.field not in lost]
            self._assess()
            raise Stop("uncertain")
        self._pending.extend(turn.calls)

    def _guard(self, call):
        schema = READS.get(call.name)
        if not schema:
            raise Stop("tool_denied")
        try:
            args = schema.model_validate(call.arguments)
        except ValidationError:
            raise Stop("tool_denied") from None
        key = (call.name, args.model_dump_json(exclude_none=True))
        if key in self._seen:
            raise Stop("duplicate_call")
        if len(self._seen) >= self.limits.lookups:
            raise Stop("lookup_limit")
        values = {c.field: c.value for c in self._review.candidates}
        repeat = values.get("design_reference") == "PREVIOUS_ORDER" and not values.get("product_id")
        if isinstance(args, t.Search):
            if args.query.casefold() not in self.source.text.casefold():
                raise Stop("tool_denied")
        elif isinstance(args, t.Design):
            if args.mode == "SKU" and args.product_id != values.get("product_id"):
                raise Stop("tool_denied")
            if args.mode == "CUSTOM":
                raise Stop("technical_review")
            if args.mode == "HISTORY" and (
                values.get("product_id")
                or not re.fullmatch(r"H[0-9]{5}", args.history_id)
                or not re.search(rf"\b{args.history_id}\b", self.source.text)
            ):
                raise Stop("tool_denied")
            if args.mode == "PREVIOUS_ORDER" and not repeat:
                raise Stop("tool_denied")
        elif (
            isinstance(args, t.Context)
            and not repeat
            or isinstance(args, t.Price)
            and args.product_id != values.get("product_id")
        ):
            raise Stop("tool_denied")
        if not self._selected and (
            isinstance(args, (t.Context, t.Price))
            or isinstance(args, t.Design)
            and args.mode in ("PREVIOUS_ORDER", "HISTORY")
        ):
            raise Stop("buyer_required")
        self._seen.add(key)
        self._names.append(call.name)

    async def _lookup(self):
        call = self._pending[0]
        self._guard(call)
        self._stage = "tool_unavailable"
        result = await asyncio.to_thread(self.tools.call, call.name, call.arguments)
        self._pending.pop(0)
        if isinstance(result, t.Matches):
            self._matches = result.matches
            if not self._selected:
                raise Stop("buyer_required")
            return
        if isinstance(result, t.ReviewNeeded):
            raise Stop(
                "technical_review"
                if result.status == "TECHNICAL_REVIEW_REQUIRED"
                else "price_review"
            )
        self._results.append({"name": call.name, "result": result.model_dump(mode="json")})
        if isinstance(result, (t.VerifiedDesign, t.FactoryBasis)):
            # Retain verified evidence even if a later model round fails.
            ref = LookupReference(call_id=result.call_id, record_id=result.record_id)
            field = "product_id" if isinstance(result, t.VerifiedDesign) else "factory_unit_price"
            self._claims.append(Claim(field=field, evidence=ref))
            self._assess()

    async def _loop(self, buyer, deadline):
        if self.model is None:
            raise Stop("disabled")
        if len(self.source.text.encode()) > self.limits.message_bytes:
            raise Stop("input_limit")
        if buyer is not None:
            self._stage = "tool_unavailable"
            await asyncio.to_thread(self.tools.select_buyer, buyer)
            self._selected = True
            self._matches = ()
            self._results.clear()
            self._claims = [c for c in self._claims if isinstance(c.evidence, Span)]
            self._assess()
        while True:
            while self._pending:
                await self._lookup()
            await self._turn(deadline)
            if not self._pending:
                values = {c.field: c.value for c in self._review.candidates}
                if "design_reference" in values and "product_id" not in values:
                    self._pending.append(
                        ToolCall(name="resolve_design", arguments={"mode": "PREVIOUS_ORDER"})
                    )
                    continue
                if not values or any(q.status != "MISSING" for q in self._review.clarifications):
                    raise Stop("uncertain")
                return

    async def run(self, *, buyer: Buyer | None = None) -> Outcome:
        if self.state not in ("NEW", "SELECT_BUYER") or (
            self.state == "SELECT_BUYER" and buyer is None
        ):
            raise ValueError("Start a new intake or resume a buyer pause with a manager selection")
        self.state = "RUNNING"
        start = monotonic()
        remaining = self.limits.seconds - self._elapsed
        try:
            async with asyncio.timeout(remaining):
                await self._loop(buyer, start + remaining)
            self.reason = "complete"
        except Stop as stop:
            self.reason = stop.reason
        except TimeoutError:
            self.reason = "timeout"
        except ToolDenied:
            self.reason = "tool_denied"
        except Exception:  # noqa: BLE001 - sanitize arbitrary adapter failures at the trust boundary
            # Provider and repository exceptions may contain private data.
            self.reason = self._stage
        finally:
            self._elapsed += monotonic() - start
        self.state = {"complete": "REVIEW", "buyer_required": "SELECT_BUYER"}.get(
            self.reason, "MANUAL"
        )
        return self._outcome()

    def _outcome(self) -> Outcome:
        result = self._review.model_copy(update={"run_id": self.run_id})
        refs = set()
        for candidate in result.candidates:
            ref = candidate.evidence
            if isinstance(ref, Span):
                refs.add(f"message:{ref.start}-{ref.end}")
            elif isinstance(ref, LookupReference):
                refs.add(f"lookup:{ref.call_id}")
        audit = Audit(
            run_id=self.run_id,
            model=self.model.version if self.model else "disabled",
            prompt=PROMPT_VERSION,
            state=self.state,
            reason=self.reason,
            rounds=self._rounds,
            tools=tuple(self._names),
            references=tuple(sorted(refs)),
            validations=tuple(
                f"{item.field}:{item.status}"
                for item in (*result.candidates, *result.clarifications)
            ),
            corrections=tuple(c.field for c in self._corrections),
            elapsed_ms=round(self._elapsed * 1000),
            preview_ms=round(self._preview * 1000),
            output_tokens=self._tokens,
            cost_microusd=self._cost,
        )
        logger.info("intake %s", audit.model_dump_json())
        return Outcome(review=result, audit=audit, matches=self._matches)

    def correct(self, edits: tuple[ManagerCorrection, ...]) -> Outcome:
        if self.state not in ("REVIEW", "MANUAL") or self.reason == "timeout":
            raise ValueError("Use a fresh manual request for this state")
        updates = {edit.field: edit for edit in self._corrections}
        updates.update({edit.field: edit for edit in edits})
        self._corrections = tuple(updates.values())
        self._assess()
        return self._outcome()

    def preview(self, request: OrderRequest, *, site_id: UUID | None = None) -> t.PreviewSummary:
        """Application-only action after the manager confirms the exact order."""
        if self.state != "REVIEW":
            raise ToolDenied("Complete manual review first")
        self.tools.confirm(request, site_id=site_id)
        start = monotonic()
        try:
            self._names.append("preview_confirmed_order")
            return self.tools.call("preview_confirmed_order", {})
        finally:
            self._preview += monotonic() - start
            self.tools.invalidate_confirmation()
            self._outcome()
