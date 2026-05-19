from __future__ import annotations
# PEP 563 — lazy annotations.

import logging
from typing import Any
# `Any` because LangGraph's compiled graph type isn't part of the public
# API surface — `Any` is the pragmatic annotation.

from langgraph.graph import START, StateGraph
# `START` is the sentinel for the graph entry edge. `StateGraph` is the
# builder for the directed graph of nodes.

from ..memory.checkpointer import get_checkpointer
from ..memory.store import get_store
# Long- and short-term memory backends — wired into the compiled graph so
# every node can read/write user prefs and the run can resume from a
# checkpoint after an interrupt.
from .critic import critic_node
from .drafter import drafter_node
from .human import human_node
from .state import EmailAgentState
from .supervisor import supervisor_node
from .triage import triage_node
# Each node is a callable with signature (state) -> Command — defined in
# its own module to keep imports flat.

logger = logging.getLogger(__name__)

_compiled: Any = None
# Module-level cache for the compiled graph. Build it once per process.


def build_graph() -> Any:
    global _compiled
    if _compiled is not None:
        return _compiled
        # Idempotent: subsequent calls return the cached instance.

    builder = StateGraph(EmailAgentState)
    # Construct the graph builder with our TypedDict state schema. The
    # schema's reducers (like `add_messages`) drive merge semantics.
    builder.add_node("supervisor", supervisor_node)
    builder.add_node("triage", triage_node)
    builder.add_node("drafter", drafter_node)
    builder.add_node("critic", critic_node)
    builder.add_node("human", human_node)
    # Register each node with a string name. Names must match the `goto`
    # arguments specialists return; typos would surface as runtime errors.

    builder.add_edge(START, "supervisor")
    # Only static edge: entry → supervisor. All other transitions happen
    # dynamically via Command(goto=...).
    # Specialists return Command(goto="supervisor"|"__end__"|...), so no static edges needed.

    _compiled = builder.compile(checkpointer=get_checkpointer(), store=get_store())
    # Compilation produces an executable graph. Passing the checkpointer
    # enables resumable execution; passing the Store makes long-term
    # memory available inside nodes via the runtime config.
    logger.info("graph: compiled email-agent supervisor graph")
    return _compiled


def get_graph() -> Any:
    return _compiled if _compiled is not None else build_graph()
    # Public accessor — most callers use this rather than `build_graph`
    # directly. Conditional expression for compact lazy init.


def make_thread_config(email_id: str) -> dict:
    return {"configurable": {"thread_id": email_id}}
    # LangGraph requires the `configurable.thread_id` key to scope
    # checkpointer state. We use the Gmail message id as the thread_id so
    # each email gets its own resumable graph state.
