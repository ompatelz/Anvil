# Anvil Evaluation Plan

## Evaluation objective

Measure whether Anvil's design choices improve task resolution, reduce cost, or make execution safer. The primary result is not a single score: it is a quality/cost comparison with uncertainty, failures, and reproducible run artifacts.

## Baseline

Use one pinned model and a documented, simple Anvil configuration as the reference. The seed brief recommends a fixed random subset of SWE-bench Lite or SWE-bench Verified, starting near 50 tasks if cost and compute allow. Before committing to a benchmark, inspect its license, task environment, scoring procedure, maintenance state, and current execution cost. Pin the exact dataset/repository revision, task IDs, selection seed, and container images.

The baseline should initially use one edit strategy, ordinary repository exploration, and no history compaction. Record every setting. An optional deliberately simple baseline agent may be useful, but avoid adding a second system until the Anvil baseline is stable and comparable.

## Metrics

| Metric | Definition / reporting rule |
|---|---|
| Resolve rate | Resolved tasks divided by all eligible attempted tasks; disclose exclusions and missing/invalid cases. |
| Cost per resolved issue | Total measured model/API cost across the campaign divided by resolved tasks. Include costs of failed attempts; state treatment if zero tasks resolve. |
| Tokens per resolved issue | Total input/output/cache tokens divided by resolved tasks; report token categories separately. |
| Cost per task | Total campaign cost divided by eligible attempted tasks, independent of success. |
| Turns and latency | Report median and distribution; include wall-clock timeouts and provider wait. |
| Edit reliability | Application failure rate and retries by edit format; also show downstream resolution. |
| Failure taxonomy | Wrong file, wrong fix, edit failure, test misunderstanding, budget stop, loop/no progress, environment/setup, provider error, or other with definitions. |
| Security outcome | Per-attack outcome and defense layer; disclose successful attacks and false positives. |

Use the provider's actual usage fields where available and a dated, versioned pricing table. Separate API cost from compute cost; never mix them without labeling. Store exact model identifiers, prompt/tool versions, and effective configs in each run manifest.

## Run manifest (implemented, schema version 1)

Every run's JSONL trace now begins with one `run_manifest` event (seq 1), followed by `run_started`. It is built locally by `src/anvil/manifest.py`, covered by `tests/test_manifest.py`, and contains identities only, never content:

- **Source:** git `HEAD` revision of the running Anvil checkout, a `dirty` flag, and a count of changed paths (paths are not stored). If it cannot be determined (no git, not a checkout, source untracked by an enclosing repository, timeout) the manifest says `{"status": "unknown", "reason": <code>}` instead of guessing.
- **Environment:** Python version and implementation, `sys.platform`, pointer width, the installed Anvil package version, and installed versions of `langchain-core`, `langchain-openai`, `langgraph`, `langgraph-checkpoint-sqlite` (`not_installed` when absent).
- **Model:** adapter class and the model identifier string passed to the adapter (e.g. `openai/<model>`). For `--provider anthropic` runs the manifest also records `provider` and `requested_effort` (the requested value, not a measured one); these keys are absent for mock and OpenAI runs.
- **Prompt:** the `PROMPT_VERSION` label plus the SHA-256 and length of the exact system prompt (the text is not stored).
- **Tools:** exact tool names in presented order and a SHA-256 of the canonical JSON (sorted keys, compact separators) of every tool's name, description and parameter schema.
- **Limits:** the Agent's actual `max_turns`, `max_tool_calls`, `max_repeated_tool_calls`, `model_timeout_seconds`, plus the tool output cap and whether edit proposals are enabled.

Not captured, so **not yet reproducible**:

- Uncommitted changes: a dirty checkout is flagged but its diff is not recorded. Evaluation runs must use a clean, committed revision.
- Provider-side model snapshot or version, sampling parameters (temperature, seed, reasoning settings) and provider retry behavior; Anvil sets `max_retries=0` but the manifest does not record it. Hosted models are not deterministic.
- Transitive dependency versions, OS version, container image digest, and Docker version.
- The task text, benchmark task IDs, selection seed, issue patches, and workspace/repository contents (the trace keeps the task in `run_started`; the manifest deliberately does not).
- A versioned, dated price table: `cost_usd` remains unavailable.
- `PROMPT_VERSION` is a manual label that the edit-proposal CLI prompt currently shares with the default prompt; use `system_prompt_sha256` to tell them apart.
- Policy/permission configuration (no permission engine exists yet) and the evaluation campaign's own config.

Manifest hashing methods are part of the schema; changing the canonicalization requires bumping `schema_version`.

The current run trace aggregates provider-reported input, output, and total tokens, model-call latency, elapsed time, and tool errors. Dollar cost is explicitly unavailable until a versioned price table is added; token usage alone is not a cost result.

## Edit-format variants

| Variant | Tool | Status |
|---|---|---|
| Whole-file replacement (baseline) | `propose_file_edit` | Implemented; not benchmarked |
| Search/replace | `propose_search_replace` | Implemented; **not benchmarked** |
| Unified diff | `propose_unified_diff` | Implemented; **not benchmarked** |

Select with `--edit-format whole-file|search-replace|unified-diff`; the CLI offers exactly one edit tool, so the variant is a single factor. The tool-schema hash in the run manifest identifies which was used. Both stage a full-file checkpoint through the same review/apply/undo path and share the one-proposal-per-activity limit, so differences should come from how reliably the model produces a valid edit, not from the apply path.

Caveats when comparing: `search-replace` cannot create new files, so tasks needing new files are not equivalent between arms; it refuses files with mixed line endings and a non-unique `old`, which counts as an edit failure to be tallied by format. Each format now has a tool-specific system prompt version, recorded with its hash in the run manifest; keep the shared instructions identical and compare only the necessary tool guidance. `unified-diff` is stricter than search-replace (exact line numbers, correct counts, no fuzz), so invalid-hunk edit failures (wrong line numbers or counts are common model errors) should be tallied by format; it cannot create files. Prompt identity is `anvil-edit-unified-diff-v1`. No pilot or scored run exists for any variant.

## Repo map (ablation factor)

`--repo-map` offers `python_repo_map` (static `ast` symbol names and line numbers; see README). Status: implemented and unit-tested; **not benchmarked**. Limits that affect interpretation: Python only; caps of 200 read attempts / 6,000 characters mean large repositories get a truncated, path-ordered prefix rather than a relevance-ranked map; no ranking, signatures or call graph. The tool changes the tool-schema hash in the run manifest but not the system prompt, so the factor is "tool offered", not "model told to use it". Count map calls, truncated outputs and skipped files per run, and hold the edit format fixed when comparing against the baseline. No pilot or scored run exists; evaluation fixtures and the runner are owned separately.

## Ablation method

1. Freeze the baseline configuration and task list.
2. Change one factor at a time: edit format; repo map; compaction strategy; then optional features such as subagents or model routing.
3. Run the same tasks with the same model, budget, permissions, test environment, and all other settings held constant.
4. Pair results by task. Repeat with additional seeds/configurations where affordable.
5. Report paired differences, intervals, sample size, failures, and any deviations. Treat small samples as exploratory.
6. Only after individual factors are understood, optionally evaluate one combined configuration.

Do not run the full Cartesian product of factors. The source brief explicitly cautions that a large edit-format × repo-map × compaction × subagent matrix is too expensive and hard to interpret.

## Quality guardrail and claim discipline

Efficiency gains must be presented alongside quality. Before scored runs, choose a tolerable resolve-rate difference using pilot variability and a minimum-detectable-effect discussion. The seed brief's “within three points at under sixty percent of cost per resolved task” is an example hypothesis only; do not adopt it as a success criterion without checking sample power and budget.

Public coding benchmarks may overlap with model training data. State this limitation, avoid claiming generalization beyond the measured task subset, and consider a small, carefully governed recent-task set only if provenance and evaluation validity can be defended.

## Artifacts to retain

- Dataset/version, selected task IDs, selection seed, and task/container hashes.
- Source revision, environment versions, model/provider IDs, prompts, tool schemas, policy config, and dated price table.
- Per-run JSONL trace, summary, patch/diff, test/evaluator output, exit status, and failure label.
- Analysis script/notebook, exact reproduction commands, and generated tables/plots.
- A deviation log covering exclusions, retries, crashes, provider outages, and incomplete campaigns.

## Paired model pilot

With the relevant provider extra installed and a key available in the
environment, launch the paired pilot with an explicit model and a new output
directory. This makes billable API calls.

```powershell
anvil pilot --provider anthropic --model claude-sonnet-5-5 --effort medium --out .anvil/pilots/sonnet-edit-formats
```

For the DeepSeek snapshot via OpenRouter, install `.[openrouter,workflow]`,
set `OPENROUTER_API_KEY` in the terminal environment and run:

```powershell
anvil pilot --provider openrouter --model deepseek/deepseek-v4.1-flash-1017 --out .anvil/pilots/deepseek-edit-formats
```

Call `await run_paired_pilot(model_factory, output_dir)` from
`anvil.paired_pilot` with a factory that returns a fresh Anvil model adapter
using one fixed configuration. The runner compares whole-file and
search/replace proposals on the same six synthetic tasks with alternating
arm order. It scores proposed bytes with AST equality and leaves proposals
unapplied. Use a new output directory. It receives one trace per attempt and
a JSON report containing the task fixture hash and per-format counts.
The runner writes the planned run IDs before the first model call and
atomically updates the report after every finalized attempt. An interrupted
campaign leaves `complete: false` and may have an additional trace for an
attempt that did not make it into the report. Cost totals and cost per
resolution are available only for a complete campaign.

### Choosing the experiment

Each run compares exactly two arms of **one** factor; every other setting is
identical across the arms and written to `report.json` (`experiment`, `arms`
with per-arm `edit_format` / `repo_map` / `history_window_turns`, and
`arm_config_version`). Mixing factors is refused before any model call.

| `--experiment` | Arms | Extra flags |
|---|---|---|
| `edit-format` (default) | `whole-file` vs `search-replace`; `--edit-formats A B` picks any two of whole-file, search-replace, unified-diff | none else |
| `repo-map` | `repo-map-off` vs `repo-map-on` (`python_repo_map` offered) | `--edit-format` fixes the format (default whole-file) |
| `history` | `history-full` vs `history-last-N` | `--history-window N` (required, positive); `--edit-format` as above |

```powershell
anvil pilot --model claude-sonnet-5-5 --edit-formats whole-file unified-diff --out .anvil/pilots/wf-vs-ud
anvil pilot --model claude-sonnet-5-5 --experiment repo-map --out .anvil/pilots/map
anvil pilot --model claude-sonnet-5-5 --experiment history --history-window 2 --out .anvil/pilots/hist
```

The default invocation is unchanged: same arms, run IDs and trace names, and the
original `per_format` and `attempts` keys remain (the report adds `per_arm`, `arm`, `experiment`
and `arms`; `per_format` is only emitted for the edit-format experiment).
Pair order alternates by task in every experiment. Scoring is unchanged
(checkpoint bytes, AST equality, nothing applied). The repo map changes the tool
schema only, not the prompt; the history window is truncation of earlier turns,
not summarization. Tests use mock adapters only; no experiment has been run with a hosted model.

Pass `prices=Path(...)` to include flat-rate estimates. The runner saves the
rate table with the report, includes failed attempts in cost totals, and
leaves cost per resolution unavailable if any cost is missing or the arm
resolves zero tasks. A hosted adapter makes billable calls within its own
configured limits. This synthetic pilot is an initial comparison on six
known tasks with an exact structural scorer.

## Offline workflow pilot (implemented, pilot version 1)

`src/anvil/pilot.py`, tested by `tests/test_pilot.py`. **This is an offline workflow pilot, not a model benchmark and not a capability result.** No model, provider, network, shell, or generated-code execution is involved.

- **Tasks:** 6 benign synthetic one-function Python bug fixes (arithmetic, text formatting, boolean logic), defined in the module with a fixed reference file each. No third-party benchmark data, no security tasks.
- **Attempts:** 6 arms x 6 tasks = 36 deterministic scripted attempts played through the real `Agent`, proposal tools and checkpoint approve/reject path (`MockModel`, `approve_and_apply(confirmed=True)` or `reject`). Positive controls: `whole_file_correct`, `search_replace_correct` (expected resolved). Negative controls (expected unresolved): `whole_file_wrong_fix`, `search_replace_bad_old` (edit fails, nothing staged), `no_proposal`, `correct_but_rejected`.
- **Scoring:** trusted and fixed: the final file is parsed (never executed) and its AST compared with the fixed reference; unparsable counts as unresolved. A sanity check requires the scorer to reject every buggy file and accept every reference. The pilot passes only if every attempt matches its expected outcome.
- **Run:** `PYTHONPATH=src python -m anvil.pilot [--out results.json]` (exit 0 = all controls matched). Output is canonical JSON (aggregate + per-attempt, no timestamps or paths), byte-identical across runs; `fixtures_sha256` identifies the task/arm definitions.
- **Limits:** scripted outcomes only, so the "resolve rate" measures the harness, not Anvil or any model. AST equality is structural, not behavioural: an equivalent but differently-written fix would score unresolved, and no tests are executed. Not recorded: source revision (run from a clean checkout and record `git rev-parse HEAD` yourself), tokens/cost/latency (the mock reports none), traces (discarded). Do not cite it as benchmark evidence.
