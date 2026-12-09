# Anvil

**An eval-driven terminal coding agent: every major design choice is tested for what it does to task success, cost, and safety.**

**Status: durable approval activity and an operator-run Docker test command implemented locally.** Anvil keeps its own model/tool loop and uses an optional LangGraph layer to persist activity state while a proposed edit waits for review. Checkpoints, explicit CLI approval, stale-file checks, and undo are implemented. `anvil test` runs Anvil's own tests in a hardened Docker container. No live provider call, model-exposed shell or test tool, benchmark run, or measured result is claimed yet.

Anvil is a transparent, hackable **coding-agent harness** for Python repositories: it owns the agent loop, tool boundaries, traces, and experiment controls while letting model providers plug in behind an adapter. Its research contribution is the evidence around the agent: controlled ablations of edit formats, repository context, and history compaction, with **cost per resolved issue** as the headline efficiency measure and resolve rate as the quality guardrail.

## Run the first slice

Requires Python 3.12 or newer. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[test]"
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\anvil.exe --workspace . --trace .anvil/runs/demo.jsonl
```

The final command runs a scripted demonstration, lists the workspace, reads `README.md`, and writes a JSONL trace beneath `.anvil/`. The first trace event is a versioned `run_manifest` (source revision and dirty flag, environment versions, model adapter/ID, prompt and tool-schema hashes, and run limits; see [the evaluation plan](docs/EVALUATION_PLAN.md) for what it does not capture). The `run_finished` trace event includes aggregated reported token usage, model latency, elapsed time, and tool errors. Dollar cost remains unavailable until Anvil has a dated, versioned price table. The mock response is fixed; no hosted model or API is used. Use a disposable workspace without sensitive content: the current filename-based secret filter is a convenience, not a complete data-loss-prevention system.

The current harness is an early prototype: it uses a deterministic mock by default. For model activities, install `python -m pip install -e ".[openai,workflow]"`, set `OPENAI_API_KEY` in the environment, then run `anvil --model YOUR_MODEL_ID --task "..." --workspace .`. This makes billable API calls. For Anthropic, install `".[anthropic,workflow]"`, set `ANTHROPIC_API_KEY`, and add `--provider anthropic` (for example `--model claude-sonnet-5-5`); `--effort low|medium|high|xhigh|max` sets `output_config.effort` and defaults to `medium` (Sonnet 5.5's own API default is `high`, so medium is an explicit choice). OpenAI remains the default provider. Anvil can stage one complete replacement of an existing UTF-8 file or one new file in an existing directory per activity, but the tool does not modify the workspace. If the agent proposes an edit, the activity pauses and prints its activity ID and checkpoint ID.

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

### Edit-format variants

The model is offered exactly one edit tool, chosen with `--edit-format` (used with `--model`):

- `whole-file` (default): `propose_file_edit` stages a complete replacement of an existing file or one new file.
- `search-replace`: `propose_search_replace` takes `path`, `old` and `new`, and stages the complete resulting file as a normal checkpoint. It works on existing files only (no file creation).
- `unified-diff`: `propose_unified_diff` takes `path` and `diff` and stages the complete resulting file as a normal checkpoint (existing files only). `diff` is hunks only (`@@ -a,b +c,d @@` plus ` `/`-`/`+` lines, no `---`/`+++` headers). It is parsed as data by `src/anvil/unified_diff.py` and never passed to `git apply`, a shell, or any interpreter. Matching is exact at the stated line numbers (no fuzz or offset search); hunks must be ordered and non-overlapping with correct counts. Bounds: 20 hunks, 2000 diff lines, 64 KB; the same file/result (256 KB), path, symlink, UTF-8 and consistent-line-ending rules as search-replace apply. `\ No newline` markers are rejected. Traces record only the path plus diff byte length and SHA-256 (also for malformed calls); error messages never echo diff text. Review, approval, stale-file checks and undo are unchanged. **Not benchmarked.**

`propose_search_replace` is implemented and unit-tested but **not benchmarked**: no result says it is more or less reliable or cheaper than whole-file edits. It requires strict arguments (exactly `path`, `old`, `new`, all strings) and rejects, without staging anything: an empty `old`, `old == new`, zero matches, more than one match (overlaps included), sensitive or `.anvil`/`.git` paths, symlinks, absolute or escaping paths, non-UTF-8 files, files over 256 KB, a result over 256 KB, and files with mixed LF/CRLF endings (pure LF or pure CRLF is preserved). It never writes the workspace; review, `resume`/approve, stale-file checks and undo are the same as above. Traces record only the path plus byte length and SHA-256 of `old` and `new`, never their text. The checkpoint itself still stores the full original and proposed file in `.anvil/checkpoints/`.

### Python repository map (opt-in)

`--repo-map` (used with `--model`) adds one read-only tool, `python_repo_map`, taking an optional `path`. It parses `.py` files with `ast` (repository code is never imported or run) and returns `path`, then `class`/`def` names with line numbers, nested for methods. It never returns file bodies, signatures, literals or docstrings. Without the flag the tool list, its schema hash and the system prompt are identical to before.

Limits: 200 file reads attempted (failed parses count), 256 KB per file and 2 MB total bytes actually read (enforced on the open descriptor, not from `stat`), 5,000 directory entries visited (files, directories and others), and the normal tool output cap (6,000 characters, with a truncation marker). Entries are visited depth-first in sorted order with the exact name as a tie-break for names that differ only by case, so output is deterministic. Only regular files are read (no FIFOs or devices), and an explicit `path` inside an ignored directory such as `node_modules` or `.git` is refused, like recursive traversal. It uses the existing workspace-containment, sensitive-filename and ignored-directory rules, and refuses symlinks and Windows junctions (including in the requested path). Unparseable, non-UTF-8 or oversized files are counted in a skip note, not described. Only top-level, class-member and conditionally defined names appear; functions nested in functions, assignments and imports do not. The sensitive-file filter is filename-based and heuristic; use benign local repositories only.

It is implemented and unit-tested offline but **not benchmarked**: there is no evidence yet that it improves resolve rate or reduces cost.

### Estimate the API cost of a trace

Run `anvil cost --trace PATH --run-id ID --prices prices.json` with a dated
price table. The rates below are illustrative.

```json
{
  "schema_version": 1,
  "as_of": "2026-01-01",
  "models": {
    "openai/example-model": {
      "input_usd_per_million": "1.25",
      "output_usd_per_million": "5"
    }
  }
}
```

Use the exact model ID recorded in the trace. The result includes the price
table hash and is unavailable when a model request lacks complete token usage.
The estimate applies flat input and output rates. Provider invoices can differ
because of caching, discounts, or charges outside these two token categories.

## Run the tests in Docker (`anvil test`)

`anvil test` is an operator-invoked, fixed profile that runs this repository's Python tests inside Docker. It is not a shell runner: it accepts no command or test arguments (only `--workspace` and `--image`), and it is not exposed to the model. Docker is required and there is **no host fallback**: if the daemon or image is missing, it exits with code 2 and runs nothing.

```powershell
# One-time image build. This is the only step that uses the network.
docker build -f docker/test-runner.Dockerfile -t anvil-test-runner:py312 docker/
anvil test            # exit 0 = passed, 1 = tests failed/timed out/output limit, 2 = sandbox unavailable
```

Image and dependency strategy: the image is `python:3.12-slim` plus the packages in `docker/requirements-test.txt` (same ranges as the `test` extra). The build context is `docker/` only, so repository code, `pyproject.toml` build hooks, and setup scripts are never copied in or run. Anvil is not pip-installed; the container sets `PYTHONPATH=/workspace/src`. No package installation happens during test execution (the network is off). Reproducibility is by image ID, printed on every run; versions are ranges rather than a hash-locked set and the base tag is mutable, so two builds at different times can differ.

What each run does:

- Copies only `pyproject.toml`, `src/` and `tests/` (no symlinks; bounded size) into a fresh temp snapshot and bind-mounts it **read-only** at `/workspace`. `.git`, `.env`, `.anvil/` checkpoints and traces, and everything else in the checkout are never visible to the container.
- `--network none`, `--read-only` root, non-root user `65534`, `--cap-drop ALL`, `no-new-privileges`, `--pids-limit 256`, `--memory 1g` (swap disabled), `--cpus 2`, `nofile` ulimit, `--pull=never`, and a 256 MiB `noexec` tmpfs at `/tmp` as the only writable path.
- No environment variables or credentials are passed (only four fixed `PYTHON*`/`HOME` values); no `.env` file, Docker socket, or host path other than the snapshot is mounted.
- 300 s wall-clock timeout and a 256 KiB output cap enforced by the host. On either limit the container is force-removed. Output is shown with control characters replaced.

Limits: see the [threat model](docs/THREAT_MODEL.md). Docker is hardening, not a complete security boundary, and this has been checked only on Docker Desktop (Linux engine) on Windows.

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
