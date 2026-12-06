# Anvil

**An eval-driven terminal coding agent: every major design choice is tested for what it does to task success, cost, and safety.**

**Status: durable approval activity implemented locally.** Anvil keeps its own model/tool loop and uses an optional LangGraph layer to persist activity state while a proposed edit waits for review. Checkpoints, explicit CLI approval, stale-file checks, and undo are implemented. No live provider call, shell execution, sandbox, benchmark run, or measured result is claimed yet.

Anvil is a transparent, hackable **coding-agent harness** for Python repositories: it owns the agent loop, tool boundaries, traces, and experiment controls while letting model providers plug in behind an adapter. Its research contribution is the evidence around the agent: controlled ablations of edit formats, repository context, and history compaction, with **cost per resolved issue** as the headline efficiency measure and resolve rate as the quality guardrail.

## Run the first slice

Requires Python 3.12 or newer. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\anvil.exe --workspace . --trace .anvil/runs/demo.jsonl
```

The final command runs a scripted demonstration, lists the workspace, reads `README.md`, and writes a JSONL trace beneath `.anvil/`. The `run_finished` trace event includes aggregated reported token usage, model latency, elapsed time, and tool errors. Dollar cost remains unavailable until Anvil has a dated, versioned price table. The mock response is fixed; no hosted model or API is used. Use a disposable workspace without sensitive content: the current filename-based secret filter is a convenience, not a complete data-loss-prevention system.

The current harness is an early prototype: it uses a deterministic mock by default. For model activities, install `python -m pip install -e ".[openai,workflow]"`, set `OPENAI_API_KEY` in the environment, then run `anvil --model YOUR_MODEL_ID --task "..." --workspace .`. This makes billable API calls. Anvil can stage one complete replacement of an existing UTF-8 file or one new file in an existing directory per activity, but the tool does not modify the workspace. If the agent proposes an edit, the activity pauses and prints its activity ID and checkpoint ID.

Review and control a staged change from the workspace root:

```powershell
anvil checkpoint list
anvil checkpoint show CHECKPOINT_ID
anvil resume ACTIVITY_ID
# or reject a standalone checkpoint directly
anvil checkpoint reject CHECKPOINT_ID
# restore the original file after an applied change, if it has not changed since
anvil checkpoint undo CHECKPOINT_ID
```

`anvil resume` reloads the activity from the local LangGraph SQLite checkpointer, shows the diff, and requires an interactive `y`/`yes` before applying. A no response rejects the proposal. Applying is refused if the target file changed after it was staged. `anvil checkpoint approve CHECKPOINT_ID` remains available for standalone checkpoints, but model-run approvals should use `resume` so the activity state advances too.

The activity pauses after the model/tool loop has completed; resuming continues its approval/apply lifecycle without rerunning the model. `.anvil/activities.sqlite` stores activity state, while `.anvil/checkpoints/` stores the original and proposed file contents for review and undo. Keep both ignored local paths private and never commit them. Proposed edit contents are redacted from the new tool-call trace fields.

## Start here

- [Project context](docs/PROJECT_CONTEXT.md): problem, thesis, audience, scope, architecture, and portfolio angle.
- [Agent instructions](AGENTS.md): durable rules for contributors and coding agents.
- [Prerequisites](docs/PREREQUISITES.md): concepts to learn before implementation, in a sensible order.
- [Evaluation plan](docs/EVALUATION_PLAN.md): baseline, ablations, metrics, and benchmark safeguards.
- [Threat model](docs/THREAT_MODEL.md): untrusted repository content, tool permissions, and sandbox boundaries.
- [Portfolio plan](docs/PORTFOLIO.md): demo, evidence artifacts, and résumé wording templates.
- [Contributing](CONTRIBUTING.md): branch, test, review, and evidence workflow.
- [Framework decision](docs/decisions/0001-agent-framework-boundary.md): why Anvil keeps its own loop.

## Why this is a strong project

Most coding-agent demos show a successful run. Anvil is designed to show **which design choices caused success, what they cost, and how failures are contained**. A well-measured null result is useful; an unsupported claim that an agent is cheaper or safer is not.

## Proposed first release

Start with a small Python CLI, one model adapter, a narrow set of read/search/edit/test tools, Docker execution, explicit permissions, run traces, and a fixed task subset. Establish one honest baseline before adding ablations. Add a feature only when it strengthens the thesis or produces evidence worth presenting.

Provider matrix expansion, repo-map variants, compaction strategies, subagents, MCP, and red-team evaluation can be considered as the core agent and evaluation harness mature. Prioritize work that improves the thesis or produces reproducible evidence.

## What is not claimed yet

- Any benchmark score, cost reduction, model comparison, or security block rate.
- That the agent matches a commercial coding agent.
- That a task-subset result represents a full benchmark.
- That Docker alone makes arbitrary agent code safe.

Every future result should link to the exact run artifacts, task subset, configuration, model version, and dated pricing data used.
