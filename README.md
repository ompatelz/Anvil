# Anvil

**An eval-driven terminal coding agent: every major design choice is tested for what it does to task success, cost, and safety.**

**Status: first mock-backed core implemented.** The deterministic loop, timeout/turn bounds, read-only workspace tools, and optional LangChain model adapter are implemented and locally tested. No live provider call, code editing, shell execution, sandbox, benchmark run, or measured result is claimed yet.

Anvil is a transparent, hackable **coding-agent harness** for Python repositories: it owns the agent loop, tool boundaries, traces, and experiment controls while letting model providers plug in behind an adapter. Its research contribution is the evidence around the agent: controlled ablations of edit formats, repository context, and history compaction, with **cost per resolved issue** as the headline efficiency measure and resolve rate as the quality guardrail.

## Run the first slice

Requires Python 3.12 or newer. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test,openai]"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\anvil.exe --workspace . --trace .anvil/runs/demo.jsonl
```

The final command runs a scripted demonstration, lists the workspace, reads `README.md`, and writes a JSONL trace beneath `.anvil/`. The mock response is fixed; no hosted model or API is used. Use a disposable workspace without sensitive content: the current filename-based secret filter is a convenience, not a complete data-loss-prevention system.

The current harness is an early prototype: it uses a deterministic mock by default and supports read-only workspace tools. To opt into the initial OpenAI provider, install `python -m pip install -e ".[test,openai]"`, set `OPENAI_API_KEY` in the environment, then run `anvil --model YOUR_MODEL_ID --task "..."`. This makes billable API calls. The custom Anvil loop and read-only tools remain in control; the default demo and tests make no provider calls.

## Start here

- [Project context](docs/PROJECT_CONTEXT.md): problem, thesis, audience, scope, architecture, and portfolio angle.
- [Requirements](docs/REQUIREMENTS.md): capabilities and evidence required to call a milestone complete.
- [Agent instructions](AGENTS.md): durable rules for contributors and coding agents.
- [Prerequisites](docs/PREREQUISITES.md): concepts to learn before implementation, in a sensible order.
- [Roadmap](docs/ROADMAP.md): staged plan with stop/go gates.
- [Evaluation plan](docs/EVALUATION_PLAN.md): baseline, ablations, metrics, and benchmark safeguards.
- [Threat model](docs/THREAT_MODEL.md): untrusted repository content, tool permissions, and sandbox boundaries.
- [Portfolio plan](docs/PORTFOLIO.md): demo, evidence artifacts, and résumé wording templates.
- [Contributing](CONTRIBUTING.md): branch, test, review, and evidence workflow.
- [Framework decision](docs/decisions/0001-agent-framework-boundary.md): why Anvil keeps its own loop.

## Why this is a strong project

Most coding-agent demos show a successful run. Anvil is designed to show **which design choices caused success, what they cost, and how failures are contained**. A well-measured null result is useful; an unsupported claim that an agent is cheaper or safer is not.

## Proposed first release

Start with a small Python CLI, one model adapter, a narrow set of read/search/edit/test tools, Docker execution, explicit permissions, run traces, and a fixed task subset. Establish one honest baseline before adding ablations. Add a feature only when it strengthens the thesis or produces evidence worth presenting.

The broader provider matrix, repo-map variants, compaction strategies, subagents, MCP, and red-team suite are staged follow-ups, not prerequisites for the first end-to-end result. See the roadmap for gates.

## What is not claimed yet

- Any benchmark score, cost reduction, model comparison, or security block rate.
- That the agent matches a commercial coding agent.
- That a task-subset result represents a full benchmark.
- That Docker alone makes arbitrary agent code safe.

Every future result should link to the exact run artifacts, task subset, configuration, model version, and dated pricing data used.
