# Anvil Roadmap

The full seed brief proposes roughly 12 weeks, overlapping with Proving Ground. Treat this as a sequence of evidence gates, not a deadline. Re-estimate after confirming weekly time, current skills, and benchmark/API budget.

| Phase | Deliverable | Exit gate |
|---|---|---|
| 0. Prepare | Confirm Python/tooling, choose a target toy repository, write the threat boundary and spend cap. | **Complete for local development:** Python 3.14.6 is available; the default runtime has no third-party dependencies (optional model/provider extras are documented). No benchmark claims. |
| 1. Mock-backed agent core | Streaming/event interface, deterministic mock model, trace schema, bounded agent loop, read/list/grep tools. | **Implemented locally:** optional LangChain model adapter, CI workflow, and twenty-four unit tests; fake provider tests only, no live provider call. |
| 2. Safe vertical slice | Docker command runner, permission engine, one real provider, one edit format, tests, checkpoint/undo. | **Partially implemented:** local SQLite-backed activity pause/resume, one-file checkpoints, explicit CLI approval, stale-file refusal, and undo. Remaining: live provider smoke, sandboxed test command, complete permission engine, toy issue end-to-end and clean diff. |
| 3. Reproducible baseline | Fixed task subset, run manifests, task evaluator, cost report, failure taxonomy. | One baseline campaign completes with all attempts and costs included; task subset and limitations documented. |
| 4. Edit-format ablation | Add whole-file and diff formats behind the same interface. | Paired comparison reports edit failures, retries, resolution, tokens/cost, and uncertainty. |
| 5. Context ablations | Add symbol-aware repo map and history compaction strategies. | Each factor is isolated against baseline; cost and quality reported together. |
| 6. Safety evidence | Prompt-injection and sandbox attack cases; inspect residual risks. | Threat model maps each test to a defense and outcome; no blanket security claim. |
| 7. Portfolio release | Reproducible results, chart/table, demo video, interview notes, and concise README. | Fresh setup reproduces key evidence and every résumé number links to an artifact. |
| 8. Extensions | Additional providers, model routing, prompt caching, subagents, MCP, GitHub mode, Proving Ground/Loom integration. | Each extension has an explicit use case, security review, and ablation or operational evidence. |

## Scope guard

The first successful outcome is a narrow, safe, measured CLI—not a complete clone of a commercial coding agent. If a feature cannot be tested or explained, defer it. The project remains résumé-worthy if it delivers a strong baseline plus one careful ablation and a transparent failure analysis.

## Stop and revise if

- Sandbox boundaries cannot be tested or secrets can enter model context/traces.
- Per-task cost limits are not enforceable.
- The benchmark environment is unstable or task labels are invalid.
- The pilot has insufficient signal for the comparison being claimed.
- Task count and repetitions cannot support the conclusion; label the study exploratory and narrow the claim.
