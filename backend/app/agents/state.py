"""Shared graph state for the email-agent supervisor.

Per LangGraph guidance: store raw data only; nodes format prompts on demand.
Each Gmail message id becomes a thread_id for the checkpointer, so this state
is per-email and survives restarts and human-in-the-loop interrupts.
"""
from __future__ import annotations

from typing import Annotated, Literal, TypedDict

from langgraph.graph.message import add_messages
from langchain_core.messages import AnyMessage


Priority = Literal["Urgent", "High", "Normal", "Low"]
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


class TriageResult(TypedDict, total=False):
    category: str          # e.g. "work", "personal", "promo", "notification"
    priority: Priority
    needs_reply: bool
    reason: str            # one-line justification, surfaced in dashboard
    confidence: float      # 0..1


class DraftResult(TypedDict, total=False):
    subject: str
    body: str
    tone: str
    rationale: str


class CriticResult(TypedDict, total=False):
    score: float           # 0..1
    issues: list[str]
    approved_by_critic: bool


class EmailAgentState(TypedDict, total=False):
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

    # Specialist outputs
    triage: TriageResult
    draft: DraftResult
    critic: CriticResult
    critic_attempts: int

    # Lifecycle
    status: Status
    skip_reason: str       # populated when drafter bails (e.g. already replied)
    sent_message_id: str
    error: str

    # Chat-style trace (useful for LangSmith and for letting nodes confer)
    messages: Annotated[list[AnyMessage], add_messages]
