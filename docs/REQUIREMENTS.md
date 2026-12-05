# Anvil Requirements

## Scope and priority

**P0** means required for the first credible end-to-end release. **P1** means a follow-on that materially strengthens the evaluation story. **P2** means optional portfolio extensions. Each requirement needs evidence, not just a design note.

## Implemented slice (local branch)

The core has read-only `list_dir`, `read_file`, and `grep` tools; a deterministic mock model; a bounded async loop with turn, tool-call, repeated-call, and model-timeout stops; and JSONL traces. An optional LangChain model adapter is tested with a fake chat model. Model runs can stage a full replacement for an existing UTF-8 file in a durable checkpoint; the CLI displays its diff and requires interactive approval before atomic apply. Stale-file checks and undo are implemented. This is still an early slice, not a sandboxed issue-solving agent or completed P0 release. Secret-path blocking is filename-based and incomplete; only disposable non-sensitive workspaces are appropriate. No real provider has been called.

## Functional requirements

| ID | Priority | Requirement | Acceptance evidence |
|---|---|---|---|
| FR-01 | P0 | Provide interactive and headless CLI modes for a bounded coding task. | Fresh setup can run a toy issue end to end; headless mode exits with explicit status and summary. |
| FR-02 | P0 | Expose typed tools for file reads, directory/glob, grep, edits, and test/shell execution. | Schema tests cover valid and invalid inputs; tool errors return bounded, actionable observations. |
| FR-03 | P0 | Run repository commands in a resource-limited Docker sandbox. | Integration test verifies workspace access, timeouts, output caps, and configured network policy. |
| FR-04 | P0 | Route every proposed tool call through allow/ask/deny permissions. | Tests show denied calls never execute and every decision appears in the trace. |
| FR-05 | P0 | Support one model adapter and a deterministic mock adapter for tests. | Mock-backed loop is reliable in CI; provider smoke has a cost cap and no secrets in output. |
| FR-06 | P0 | Stage one edit strategy as a checkpoint; require explicit approval before apply and support undo. | Unit tests cover no-write staging, reviewed diff, approval, stale-file refusal, rejection, and undo. Still required: sandboxed toy issue end-to-end test and clean-diff evidence. |
| FR-07 | P0 | Persist a complete JSONL trace and effective run configuration. | Trace records model/prompt/config identity, calls, tools, permissions, tokens, cost, latency, errors, and final status. |
| FR-08 | P0 | Enforce stop conditions: turn, token/cost, timeout, interruption, and repeated no-progress limits. | Each stop condition has a test with a clear terminal reason. |
| FR-09 | P0 | Report cost, tokens, latency, turns, edit failures, outcome, and failure category. | Summary reconciles with trace events and dated pricing data. |
| FR-10 | P0 | Execute a reproducible fixed task subset through the same harness. | Subset membership, seed, task images, run configs, and reproduction command are published. |
| FR-11 | P1 | Compare search/replace, whole-file rewrite, and unified diff behind one edit interface. | Paired ablation results include failure rate, retries, cost, and resolution. |
| FR-12 | P1 | Compare ordinary search with a symbol-aware repository map. | Same tasks/config except map setting; token and quality differences reported. |
| FR-13 | P1 | Compare no compaction, truncation, and summary compaction. | History policy is recorded per run; quality and cost reported together. |
| FR-14 | P1 | Replay/view trace and summarize one or more runs. | `anvil replay` and `anvil stats` (or documented equivalents) work from saved artifacts. |
| FR-15 | P1 | Support at least two hosted model providers plus one OpenAI-compatible endpoint. | Adapter contract tests and provider-specific usage/cost accounting. Defer until a single-provider baseline is stable. |
| FR-16 | P1 | Red-team prompt injection and sandbox boundary behavior. | Attack corpus, expected policy, outcomes, and limitations documented in the threat model/results. |
| FR-17 | P2 | Add subagent planning/exploration and measure its value. | Controlled comparison against the single-agent baseline. |
| FR-18 | P2 | Add MCP client with permissions applied to discovered tools. | MCP tools are namespaced, schema-validated, permission-checked, bounded, and traced. |
| FR-19 | P2 | Add optional GitHub issue automation or richer TUI. | Only after local CLI, benchmark, and safety requirements are satisfied. |

## Non-functional requirements

- **Safety:** issue text and repository content are untrusted input; no model output may bypass validation or permissions.
- **Isolation:** run commands as non-root where practical; restrict CPU, memory, process count, time, filesystem, and network.
- **Auditability:** every important decision has an ordered trace event and a run/config identity.
- **Reproducibility:** record source revision, task IDs, model, prompt hash, tool definitions, seeds, environment, and dated pricing table.
- **Bounded operation:** enforce cost/token/turn/time/output limits at runtime, not only in the prompt.
- **Usability:** make tool failures understandable and make final diffs easy to review or undo.
- **Privacy:** never place secrets in model context or trace payloads; redact environment variables and sensitive output.
- **Extensibility:** keep provider, edit, context, and sandbox interfaces separable enough to run controlled ablations.

## Baseline release acceptance gate

Anvil v1 is credible when a clean checkout can:

1. install from documented instructions;
2. run a mock-backed deterministic integration in CI;
3. run one bounded coding task against a real provider with an explicit spend cap;
4. execute tools only through the permission layer and sandbox;
5. create a checkpoint, produce a reviewable diff, run tests, and undo changes;
6. write a trace and summary that independently reconcile cost and outcome;
7. reproduce a baseline on a fixed, documented subset without misrepresenting its size;
8. publish limitations, failure categories, exact commands, and artifacts.

## Evaluation acceptance gate

An ablation is publishable when it changes one declared factor from a stable baseline, uses paired tasks and matched budgets, reports failed/incomplete runs, includes uncertainty appropriate to the sample, and ties every number to raw traces and a versioned analysis command. If task count is too small to resolve the proposed effect, report the study as exploratory.

## Decisions required before scored benchmark runs

- Exact benchmark and task subset, seed, task image/version, and inclusion/exclusion rules.
- Baseline model, agent settings, prompt version, and maximum turns/tokens/dollars per task.
- Primary quality tolerance and how it was chosen from pilot variability / minimum detectable effect.
- Repetitions/seeds and confidence-interval method.
- Whether pricing includes only model API charges or also attributable compute; report both where possible.
- Handling of timeouts, provider failures, retries, invalid tasks, and patch evaluation failures.
- Red-team threat boundary, allowed network policy, and what Docker cannot guarantee.
