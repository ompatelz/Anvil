# ADR 0001: Keep the Anvil control loop custom

- **Status:** Accepted for the first release; revisit after a working, measured baseline.
- **Decision date:** 2026-12-05.

## Context

Anvil is itself a coding-agent harness. Its differentiator is measuring how choices around edit behavior, repository context, compaction, model use, and safety affect resolution and cost. A framework that silently supplies or changes those behaviors can make traces and ablations harder to interpret.

Current official framework documentation draws a useful boundary:

- LangChain provides model/provider interfaces and an agent constructor; its agent constructor owns a model/tool loop and middleware.
- LangGraph provides lower-level graph orchestration and checkpoint persistence for interruption, recovery, and human review.
- DeepAgents is a higher-level coding/complex-task harness with planning, filesystem context, subagents, and other capabilities built on LangChain and LangGraph.

Sources: [LangChain agents](https://docs.langchain.com/oss/python/langchain/agents), [LangChain models](https://docs.langchain.com/oss/python/langchain/models), [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence), and [Deep Agents overview](https://docs.langchain.com/oss/python/deepagents/overview).

## Decision

Keep Anvil's model/tool loop, tool dispatcher, trace format, and experiment controls custom. Use `langchain-core` for the optional normalized chat-model adapter, with provider integrations added as separate extras (the CLI starts with `langchain-openai`). Use LangGraph only as an optional outer activity lifecycle for durable run state and approval interrupts, backed locally by SQLite. This keeps Anvil's measured agent loop visible while delegating durable pause/resume mechanics to a focused framework component.

Do not use LangChain's `create_agent` or DeepAgents as Anvil's main loop in v1. The default mock demo remains offline and dependency-free; model runs and resume commands opt into the `workflow` extra.

## Why

- The model loop and context/tool choices are part of Anvil's measurement surface; a thin outer workflow can persist lifecycle state without taking ownership of those choices.
- A model adapter can reduce provider-specific glue without taking ownership of those choices. Provider packages implement the chat-model interface; Anvil stays in charge of the loop.
- LangGraph persistence is now useful for suspending a completed agent activity at approval and resuming it after process restart. It does not replace the custom model/tool loop.
- DeepAgents may be valuable as an external comparator in Proving Ground or as a product foundation if Anvil's goal changes from researchable harness to fastest feature delivery.

## Costs and tradeoffs

- Maintaining a custom loop means Anvil owns protocol normalization, stop conditions, error behavior, and compatibility tests. The outer graph adds a separate dependency and persisted-state schema to maintain.
- Optional model/provider dependencies can change APIs and increase install surface when enabled.
- This choice defers built-in planning, subagents, and filesystem backends. LangGraph's durable layer is optional and limited to the outer activity approval lifecycle.

## Revisit when

Reconsider LangGraph if the outer workflow obscures the agent trace or complicates reproducible comparisons. Reconsider DeepAgents if custom tool/context behavior is no longer the central experiment and its middleware/backends can be controlled and traced well enough for the planned ablations. Any adoption must preserve matched configuration and auditable event records.
