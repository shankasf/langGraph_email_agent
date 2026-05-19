"""Shared graph state for the email-agent supervisor.

Per LangGraph guidance: store raw data only; nodes format prompts on demand.
Each Gmail message id becomes a thread_id for the checkpointer, so this state
is per-email and survives restarts and human-in-the-loop interrupts.
"""
# Module docstring — explains *what* this file holds (state schema) and the
# *why* behind the design (raw data only, per-email thread_id).

from __future__ import annotations
# PEP 563 lazy annotations. Important here because we forward-reference
# helper types within the same module without ordering constraints.

from typing import Annotated, Literal, TypedDict
# `Annotated` (PEP 593): attach metadata to a type without changing its
# meaning at runtime. LangGraph uses this to identify reducer functions on
# state fields.
# `Literal` constrains a value to a fixed set of strings — gives us
# enum-like type checking without the ergonomics of `enum.Enum`.
# `TypedDict` (PEP 589): typed dict with declared keys. LangGraph nodes
# return dicts that conform to this schema.

from langgraph.graph.message import add_messages
# `add_messages` is LangGraph's built-in reducer for appending to a list
# of messages. Combined with `Annotated`, it tells the graph: "when a node
# returns {"messages": [...]} merge by appending, not overwriting."
from langchain_core.messages import AnyMessage
# `AnyMessage` is the base union of human/AI/system/tool messages used by
# LangChain throughout — handy as the element type for `messages`.


Priority = Literal["Urgent", "High", "Normal", "Low"]
# Type alias defining the legal priority strings. Anywhere we type a value
# as `Priority`, mypy/IDEs will flag typos.
Status = Literal[
    "new",
    "triaged",
    "drafted",
    "awaiting_approval",
    "approved",
    "sent",
    "skipped",
    "error",
]
# Status state machine — listed in the order an email moves through it for
# easy mental modeling. Every node only assigns one of these strings.


class TriageResult(TypedDict, total=False):
    # `TypedDict` declares the dict shape; `total=False` makes every key
    # optional (Pydantic's "partial" equivalent). Useful because nodes may
    # populate only a subset of the fields.
    category: str          # e.g. "work", "personal", "promo", "notification"
    priority: Priority
    needs_reply: bool
    reason: str            # one-line justification, surfaced in dashboard
    confidence: float      # 0..1


class DraftResult(TypedDict, total=False):
    # Output shape of the Drafter LLM. Keeps the LLM output structured and
    # the supervisor logic free of string parsing.
    subject: str
    body: str
    tone: str
    rationale: str


class CriticResult(TypedDict, total=False):
    # Output shape of the Critic. `approved_by_critic` is the gate that
    # decides whether we proceed to human approval or retry the drafter.
    score: float           # 0..1
    issues: list[str]
    approved_by_critic: bool


class EmailAgentState(TypedDict, total=False):
    # The top-level state passed between graph nodes. `total=False` because
    # most fields are populated incrementally — `email_id` exists from the
    # start but `critic` only appears after the critic node runs.
    # Inputs (set when the graph is invoked)
    email_id: str
    thread_id: str
    from_addr: str
    to_addr: str
    subject: str
    body: str
    received_at: int

    # Supervisor routing
    next: Literal["triage", "drafter", "critic", "human", "done"]
    # Explicit routing hint — supervisor reads/writes this field. Constraining
    # to a Literal prevents typos like "drafer" from going unnoticed.

    # Specialist outputs
    triage: TriageResult
    draft: DraftResult
    critic: CriticResult
    critic_attempts: int
    # Counter tracking how many times we've looped through the critic on
    # the same email — supervisor caps retries to avoid infinite loops.

    # Lifecycle
    status: Status
    skip_reason: str       # populated when drafter bails (e.g. already replied)
    sent_message_id: str
    error: str

    # Chat-style trace (useful for LangSmith and for letting nodes confer)
    messages: Annotated[list[AnyMessage], add_messages]
    # `Annotated[X, metadata]` — `X` is the actual type, `metadata` is
    # consumed by LangGraph as the reducer for this field. So each node's
    # `{"messages": [new_msg]}` returns *append* to the existing list rather
    # than replacing it.
