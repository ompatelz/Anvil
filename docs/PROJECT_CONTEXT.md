# Anvil Project Context

## Pitch

**Anvil is an open-source terminal coding agent whose major design choices are justified by controlled experiments on real repository tasks, with cost per resolved issue as its headline efficiency metric.**

## Problem

Coding agents can edit files and run tests, but a successful demo does not tell a developer which design choices made it work, what each success cost, or how it behaved when a tool failed or a repository contained malicious instructions. Many agent projects reproduce the chat-and-tools surface without publishing evidence about their tradeoffs.

Anvil makes those tradeoffs inspectable. It is both a usable Python-repository coding agent and a controlled test bed for edit mechanisms, codebase context, history management, model use, and safety boundaries.

## Thesis and research questions

**Primary thesis:** Agent design should be eval-driven: each major optional component must show its effect on task resolution, cost, and failure modes.

**Headline efficiency metric:** total measured model/API cost divided by resolved issues, reported alongside resolve rate. Also report tokens per resolved issue, turns, edit failures, latency, and failures by category. A lower cost-per-resolution is not a win if quality drops beyond the predeclared tolerance.

Questions Anvil can answer:

1. Which edit format—search/replace, whole-file rewrite, or unified diff—applies most reliably and resolves more tasks?
2. Does a symbol-aware repository map improve success over ordinary file listing and grep, given its token and latency cost?
3. Which history strategy—none, truncation, or summary compaction—preserves task quality while reducing repeated context?
4. Do prompt caching, subagents, or model routing improve cost or latency without unacceptable quality loss?
5. Which permission and sandbox layers block realistic prompt-injection attempts, and what attacks still succeed?

The source brief suggests a possible target such as staying within three percentage points of a baseline resolve rate at under 60% of its cost per resolved issue. Treat that only as a **candidate hypothesis**: use a pilot and a power/MDE discussion to set a defensible threshold before the scored evaluation. It is not a result or promise.

## Users

- Developers who want a hackable CLI coding agent and need to understand its behavior and cost.
- Researchers and engineering teams comparing agent design choices.
- Hiring reviewers looking for evidence of agent systems, evaluation rigor, practical security, and clear engineering tradeoffs.

## Product goals

- Resolve bounded software issues in Python repositories using a terminal workflow.
- Require human confirmation or an explicit policy for consequential actions.
- Keep every run inspectable through an ordered trajectory, diff, cost summary, and failure label.
- Reproduce a fixed benchmark subset and compare design variants fairly.
- Make it easy to demonstrate a complete task from initial issue to final verified diff.

## Non-goals for the first release

- Beating frontier commercial coding agents on raw score.
- A polished GUI, IDE plugin, hosted multi-tenant service, or GitHub bot.
- Supporting every language or benchmark ecosystem; start with Python tasks.
- Training a model or implementing a general-purpose orchestration framework.
- Shipping every proposed feature before measuring the basic agent.

## Product shape and architecture

```mermaid
flowchart TD
  CLI[Interactive and headless CLI] --> Session[Session manager: checkpoints, resume, undo]
  Session --> Loop[Agent loop: context, model, tool calls, observations]
  Loop --> Model[Provider adapter and cost tracker]
  Loop --> Context[Prompt, repo map, history compaction]
  Loop --> Tools[Read, search, edit, test, shell tools]
  Loop --> Policy[Permission engine: allow / ask / deny]
  Policy --> Sandbox[Docker sandbox and resource limits]
  Tools --> Sandbox
  Loop --> Trace[JSONL trajectory and run summary]
  Trace --> Eval[Evaluation runner and ablation analysis]
```

The agent loop is the product path. Provider adapters, context strategies, edit formats, and planning features are replaceable experimental factors. The same task runner and evaluator should score all variants.

## Strongest portfolio framing

Position Anvil as **measured agent engineering**, not “I built an AI coding agent.” The compelling proof chain is:

1. a working, reproducible CLI agent;
2. controlled ablations with a matched baseline and explicit task subset;
3. quality and cost reported together, with failures and uncertainty;
4. a threat model plus red-team evidence, not a blanket “secure” claim;
5. inspectable traces, exact reproduction commands, and a short failure-to-fix demo.

This gives the project more substance for AI infrastructure, applied AI, agent platform, and backend interviews. The future Proving Ground project can run larger evaluations; the future Loom project can make long-running sessions durable. Those integrations are optional extensions, not dependencies for Anvil v1.

## Proposed technical defaults

The attached project brief proposes Python 3.12 and asyncio; Pydantic schemas; Typer or Click with Rich or Textual; tree-sitter and ripgrep; Docker for the initial sandbox; JSONL traces with SQLite indexing; pytest and Hypothesis; Ruff and mypy; and GitHub Actions. Confirm installed tooling and choose exact versions at build time. Keep these choices documented, but do not let stack setup delay the first mock-backed end-to-end slice.

## Framework boundary

Anvil keeps its own compact agent loop and tool dispatcher so its traces and ablations can observe each decision. The optional LangChain adapter normalizes provider chat models only. LangChain agent creation, LangGraph, and DeepAgents are not runtime dependencies today; the decision and revisit criteria are in [ADR 0001](decisions/0001-agent-framework-boundary.md).

## Risks

- Benchmark execution and API spend can exceed a student-scale budget: begin with a small fixed subset and hard per-run caps.
- Public tasks may appear in model training data: report this limitation and avoid broad generalization.
- Benchmark noise can swamp small differences: use paired tasks, repeated seeds where affordable, and uncertainty intervals.
- Scope can balloon into a copy of a commercial agent: require each feature to serve the thesis, safety, or a working demo.
- A Docker container can still have configuration and kernel escape risks: minimize privileges, default-deny network, and state the residual threat model.
- The agent may “pass” by gaming tests or making unrelated changes: inspect diffs, run hidden or independent checks where available, and report suspicious outcomes.

## Status discipline

The long-term thesis and benchmark remain proposed; the initial mock-backed core is implemented locally. Keep planned behavior, implemented behavior, verified behavior, and measured benchmark outcomes separate. Update status only from repository evidence. Do not turn a plan, sample configuration, or placeholder metric into a claim of shipped capability or measured impact.
