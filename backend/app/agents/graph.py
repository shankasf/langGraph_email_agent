from __future__ import annotations

import logging
from typing import Any

from langgraph.graph import START, StateGraph

from ..memory.checkpointer import get_checkpointer
from ..memory.store import get_store
from .critic import critic_node
from .drafter import drafter_node
from .human import human_node
from .state import EmailAgentState
from .supervisor import supervisor_node
from .triage import triage_node

logger = logging.getLogger(__name__)

_compiled: Any = None


def build_graph() -> Any:
    global _compiled
    if _compiled is not None:
        return _compiled

    builder = StateGraph(EmailAgentState)
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("triage", triage_node)
    builder.add_node("drafter", drafter_node)
    builder.add_node("critic", critic_node)
    builder.add_node("human", human_node)

    builder.add_edge(START, "supervisor")
    # Specialists return Command(goto="supervisor"|"__end__"|...), so no static edges needed.

    _compiled = builder.compile(checkpointer=get_checkpointer(), store=get_store())
    logger.info("graph: compiled email-agent supervisor graph")
    return _compiled


def get_graph() -> Any:
    return _compiled if _compiled is not None else build_graph()


def make_thread_config(email_id: str) -> dict:
    return {"configurable": {"thread_id": email_id}}
