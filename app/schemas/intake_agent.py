"""Wire format for suggestions. Usage and audit data belong to the application."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from app.schemas.intake_review import Claim, Contract, RunResult
from app.schemas.intake_tools import Key, Match


class Limits(Contract):
    rounds: int = Field(default=4, ge=1, le=4)
    lookups: int = Field(default=8, ge=0, le=8)
    seconds: float = Field(default=30, gt=0, le=30)
    message_bytes: int = Field(default=12000, gt=0, le=12000)
    request_bytes: int = Field(default=48000, gt=0, le=48000)
    output_tokens: int = Field(default=2048, gt=0, le=2048)
    cost_microusd: int = Field(default=0, ge=0)


class ToolCall(Contract):
    name: Key
    arguments: dict[str, str | None]


class Turn(Contract):
    claims: tuple[Claim, ...] = Field(max_length=48)
    calls: tuple[ToolCall, ...] = Field(max_length=8)


class Completion(Contract):
    """Reported by the adapter outside model-generated JSON."""

    content: str
    output_tokens: int = Field(ge=0)
    cost_microusd: int = Field(ge=0)


State = Literal["REVIEW", "SELECT_BUYER", "MANUAL"]
Reason = Literal[
    "complete",
    "buyer_required",
    "disabled",
    "input_limit",
    "output_limit",
    "cost_limit",
    "round_limit",
    "lookup_limit",
    "timeout",
    "invalid_response",
    "model_unavailable",
    "tool_denied",
    "tool_unavailable",
    "duplicate_call",
    "uncertain",
    "technical_review",
    "price_review",
]


class Audit(Contract):
    run_id: UUID
    model: Key
    prompt: Key
    state: State
    reason: Reason
    rounds: int
    tools: tuple[str, ...]
    references: tuple[str, ...]
    validations: tuple[str, ...]
    corrections: tuple[str, ...]
    elapsed_ms: int
    preview_ms: int
    output_tokens: int
    cost_microusd: int


class Outcome(Contract):
    review: RunResult
    audit: Audit
    matches: tuple[Match, ...] = ()
