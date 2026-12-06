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

The current run trace aggregates provider-reported input, output, and total tokens, model-call latency, elapsed time, and tool errors. Dollar cost is explicitly unavailable until a versioned price table is added; token usage alone is not a cost result.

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
