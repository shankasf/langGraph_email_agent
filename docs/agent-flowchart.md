# Email Agent — LangGraph Flowchart

Visual reference for the multi-agent graph compiled in
[`backend/app/agents/graph.py`](../backend/app/agents/graph.py).

## Pattern

**Supervisor multi-agent** with a **deterministic (rule-based) supervisor**, a
**critic-reflection loop**, and a **human-in-the-loop** approval gate. State is
persisted per Gmail message id via a LangGraph checkpointer, so interrupts and
crashes resume cleanly.

- Specialists never call each other — they always return `Command(goto="supervisor")`
  (or `"__end__"`). The supervisor is the only hub.
- The supervisor is not LLM-routed; it inspects fields on the shared
  `EmailAgentState` and picks the next node by rule.
- The critic can reject a draft up to `_MAX_CRITIC_ATTEMPTS = 2` times; on
  rejection the supervisor clears `draft` and routes back to the drafter.

## Graph

```mermaid
flowchart TD
    START([START]) --> SUP{{supervisor<br/>rule-based router}}

    SUP -- "no triage yet" --> TRI[triage<br/>classify + needs_reply?]
    TRI --> SUP

    SUP -- "needs_reply = false" --> END_SKIP([END • skipped])

    SUP -- "needs reply, no draft" --> DRAFT[drafter<br/>generate reply]
    DRAFT --> SUP

    SUP -- "draft, no critic" --> CRIT[critic<br/>score &amp; approve]
    CRIT --> SUP

    SUP -- "critic rejected<br/>attempts &lt; 2<br/>(clears draft)" --> DRAFT

    SUP -- "approved &amp; not sent" --> HUM[human<br/>HITL approval / edit / send]
    HUM --> SUP

    SUP -- "sent or attempts exhausted" --> END([END])

    classDef sup fill:#fde68a,stroke:#b45309,color:#111;
    classDef spec fill:#bfdbfe,stroke:#1d4ed8,color:#111;
    classDef hum fill:#fbcfe8,stroke:#9d174d,color:#111;
    classDef term fill:#e5e7eb,stroke:#374151,color:#111;
    class SUP sup;
    class TRI,DRAFT,CRIT spec;
    class HUM hum;
    class START,END,END_SKIP term;
```

## Routing rules

The supervisor (`backend/app/agents/supervisor.py`) decides the next hop from
state fields in this order:

| Condition                                                   | Next node           |
| ----------------------------------------------------------- | ------------------- |
| `triage` missing                                            | `triage`            |
| `triage.needs_reply == False`                               | `__end__` (skipped) |
| `draft` missing                                             | `drafter`           |
| `critic` missing                                            | `critic`            |
| `critic.approved_by_critic` and not yet sent                | `human`             |
| critic rejected and `critic_attempts < 2` (clears `draft`)  | `drafter`           |
| otherwise                                                   | `__end__`           |

## Persistence

`build_graph()` compiles with both a checkpointer and a store, and
`make_thread_config(email_id)` uses the Gmail message id as the LangGraph
`thread_id`. Each email therefore has its own durable conversation that can
suspend at the `human` node and resume after approval — across restarts.
