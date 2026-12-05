# Anvil Portfolio Plan

## The 60–90 second demo

1. Give Anvil a small, real failing-test issue in a disposable Python repository.
2. Show a concise plan and the first repository searches.
3. Show a permission prompt before a meaningful edit or command.
4. Run the edit and tests inside the sandbox; show the trace and cost summary.
5. Show the final diff, an intentional failed attempt or denied action, then undo or explain the recovery.
6. End on a result chart/table from the fixed benchmark subset, with the subset size and limits visible.

The demo should show a complete story, not just a fast successful response.

## Evidence package

- README with pitch, current status, one result graphic, benchmark subset description, setup, reproduction command, and limitations.
- `docs/PROJECT_CONTEXT.md` and `docs/REQUIREMENTS.md` for scope and acceptance criteria.
- `docs/EVALUATION_PLAN.md` plus a results report with task-level aggregates, intervals, failure categories, costs, and ablations.
- A sample JSONL trace and run manifest that can be inspected without credentials.
- Threat model and red-team outcomes, including attacks that were not blocked.
- Short demo recording and a short write-up explaining one surprising or null result.

## Résumé wording templates

Use only after the bracketed values have been measured and the run artifacts are available.

- Built **Anvil**, a sandboxed terminal coding agent in Python with permission-gated tools, provider adapters, and replayable traces; resolved **[X/Y tasks]** on **[named benchmark subset]** at **[$Z per resolved task]**.
- Ran paired ablations of **[edit format / repo map / compaction]** across **[N tasks and R repetitions]**; found **[measured effect]** on resolve rate and **[measured effect]** on tokens or cost per resolved task, with **[interval/uncertainty]**.
- Implemented **[specific isolation and policy controls]** and evaluated them against **[N]** documented prompt-injection or sandbox cases; **[measured outcome]**, with **[limitations]**.

Do not use all bullets by default. Select two or three that match the role and are supported by the strongest artifacts. If results are null, describe the measured tradeoff or the limitation the experiment exposed rather than forcing a win.

## Interview story

Be ready to explain:

- Why cost per resolved issue is paired with a quality guardrail.
- How you chose the baseline, task subset, controls, and repetition count.
- What each trace records and how a reviewer reproduces the result.
- Which ablation changed your design decision and what evidence supports it.
- How untrusted repository text is kept from overriding tool policy.
- What your sandbox does not protect against.
- One failed trajectory, what went wrong, and what you changed afterward.

## Role fit

Anvil can signal agent engineering and tool use, Python systems work, evaluation design, cost/latency awareness, sandboxing and threat modeling, and technical communication. The strongest application story will combine the measured Anvil artifact with Proving Ground's evaluation tooling and Loom's durable execution only after those projects have verified, linked evidence.
