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

Keep Anvil's core loop, tool dispatch, trace format, and experiment controls custom. Use `langchain-core` for the optional normalized chat-model adapter, with provider integrations added as separate extras (the CLI starts with `langchain-openai`). Do not install the LangChain agent-framework meta-package as an Anvil runtime dependency. Keep the default mock path dependency-free and offline.

Do not use LangChain's `create_agent` or DeepAgents as Anvil's main loop in v1. Do not add LangGraph just for the current short, in-process run; a run ID and JSONL trace are sufficient for this stage.

## Why

- The control loop and context/tool choices are part of Anvil's measurement surface.
- A model adapter can reduce provider-specific glue without taking ownership of those choices. Provider packages implement the chat-model interface; Anvil stays in charge of the loop.
- LangGraph persistence becomes useful when Anvil needs durable suspend/resume of the model conversation and execution state, or explicit graph workflows. The current custom checkpoint stores only a proposed file change and its approval lifecycle; it does not resume a paused model run.
- DeepAgents may be valuable as an external comparator in Proving Ground or as a product foundation if Anvil's goal changes from researchable harness to fastest feature delivery.

## Costs and tradeoffs

- Maintaining a custom loop means Anvil owns protocol normalization, stop conditions, error behavior, and compatibility tests.
- Optional model/provider dependencies can change APIs and increase install surface when enabled.
- This choice defers built-in planning, subagents, filesystem backends, durable checkpointing, and human-in-the-loop runtime support.

## Revisit when

Reconsider LangGraph if crash-resumable agent runs, rather than just durable patch review, become a P0 capability. Reconsider DeepAgents if custom tool/context behavior is no longer the central experiment and its middleware/backends can be controlled and traced well enough for the planned ablations. Any adoption must preserve matched configuration and auditable event records.
