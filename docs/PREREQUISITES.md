# Anvil Prerequisites

Learn these in order before building the corresponding feature. You do not need to master the whole list before a tiny prototype; each item names the capability needed and a short proof of understanding. Keep study blocks around 40 minutes and use a teach-back at the end.

| Stage | Topic | What you should be able to explain or do | Enables |
|---|---|---|---|
| 1 | Python foundations | Write functions/modules, use exceptions and types, read/write files safely, and install packages into a virtual environment. | CLI and tools. |
| 2 | Git and process basics | Explain working tree/index/commit, inspect a diff, launch a process, capture output, and handle exit codes/timeouts. | Checkpoints, undo, shell tool. |
| 3 | Async programming | Explain coroutine, await, task, timeout, cancellation, and why blocking I/O stalls an async loop. | Streaming provider adapter and agent loop. |
| 4 | HTTP and model APIs | Explain request/response, rate limits, retries, streaming events, token usage, and API secrets. | Model layer and cost tracking. |
| 5 | LLM tool calling | Treat model tool calls as proposed structured data; validate fields, handle malformed output, and continue from tool results. | Agent loop. |
| 6 | Token/cost accounting | Distinguish input/output/cache tokens, sum per-call cost using a versioned price table, and enforce a hard cap. | Cost thesis and stop conditions. |
| 7 | CLI and schemas | Define typed arguments, user-visible errors, config files, and JSON Schema/Pydantic validation. | Safe tool interface. |
| 8 | Paths and subprocess safety | Prevent path traversal, shell injection, symlink escapes, unbounded output, and runaway subprocesses. | File and bash tools. |
| 9 | Docker fundamentals | Explain image/container, bind mount, UID, capabilities, network, read-only root, resource limits, and residual container risk. | Sandbox. |
| 10 | Agent context | Understand repo instructions, grep, symbol indexes/ASTs, context windows, truncation, and summarization failure modes. | Context manager and repo-map ablations. |
| 11 | Testing and evaluation | Distinguish unit/integration/end-to-end tests, benchmark task success from test-suite pass, and identify flaky or invalid tasks. | Task runner and score validity. |
| 12 | Experimental design | Explain baseline, ablation, paired tasks, random seeds, confounders, confidence intervals, and minimum detectable effects. | Credible results. |
| 13 | Prompt injection and threat modeling | Treat repo content as untrusted, map assets/attacks/trust boundaries, and design allow/ask/deny behavior. | Permission engine and red team. |
| 14 | Persistence and telemetry | Use append-only JSONL, stable run IDs, SQLite indexing, schema versions, redaction, and replay/debugging. | Trace and analysis. |

## A first learning sequence

1. **What is an agent loop?** Sketch prompt → model → proposed tool call → validation/permission → tool result → next model call. Explain why a tool call is not automatically trusted.
2. **How does a CLI run a command?** Use a toy process to trace args, cwd, stdout, stderr, exit code, timeout, and cancellation.
3. **How do edits stay reviewable?** Make and undo a small Git diff; compare search/replace, full-file rewrite, and patch.
4. **What does a model call cost?** Work through a made-up token-count example, apply a dated price table, and stop before a budget cap.
5. **What belongs in a trace?** Design a small JSONL sequence for one tool call including permission decision, result, latency, and error handling.
6. **What makes an ablation fair?** Change one factor, keep tasks/model/budget fixed, and explain why multiple paired tasks are more informative than one demo.
7. **What can go wrong in a repo?** Analyze a README containing malicious instructions and draw the boundary between model context, permissions, sandbox, and secrets.

## Before the first real benchmark

Be able to explain stages 1–9 well enough to implement a safe toy run, and stages 11–13 well enough to avoid invalid conclusions. Then build and test the smallest vertical slice. Learn tree-sitter, prompt compaction, subagents, MCP, and advanced statistics when a concrete milestone needs them; they are not entry prerequisites.
