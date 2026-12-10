# Anvil hosted edit-format pilot

Recorded on 2026-12-10 with Claude Sonnet 5.5 through Claude Code 2.1.337. Both edit formats resolved all six fixed synthetic Python tasks within the four-turn limit. The campaign completed 12 planned attempts and 48 Claude Code calls.

| Edit format | Resolved | Calls | CLI list estimate | Estimate per resolved task |
|---|---:|---:|---:|---:|
| Whole-file replacement | 6/6 | 24 | $0.25795 | $0.04299 |
| Search and replace | 6/6 | 24 | $0.25440 | $0.04240 |
| Total | 12/12 attempts | 48 | $0.51235 | |

The signed-in Claude Code CLI reported these estimates with `costBasis=list`. The dollar amounts are estimated at list prices. They do not represent charges on a subscription invoice.

## Method

- Anvil ran from clean tracked files at [`28989770`](https://github.com/ompatelz/Anvil/commit/28989770fa89ee0919ad290b624cdc9503508048). Both arms used the same model, low effort, alternating arm order, and one attempt per fixture per arm.
- The CLI carried Anvil's conversation and available tool schemas as structured JSON. Claude Code's built-in tools and MCP servers were disabled. Anvil handled tool execution and staged proposals. The scorer compared the proposed file's Python AST with a fixed reference. It did not execute generated code.
- The CLI reported `claude-sonnet-5-5` on every call. Each attempt reached a final answer at turn four. Each CLI invocation had a 65-second timeout. The Anvil trace shows a separate 120-second wrapper timeout.
- The runner passes a $0.06 CLI budget per invocation and stops before the next call if the recorded list cost plus that allowance would exceed $1.00. Costs missing from the CLI response are unavailable.
- The six tasks use simple one-file fixtures and the scorer requires exact AST equivalence. This run establishes feasibility on those fixtures. A larger sample with repeated runs is needed to compare the formats reliably.

## Reproduce

Save `run_hosted_pilot.py` outside the Anvil checkout. Use a clean checkout of the recorded revision, Python 3.14.6, Git, and a signed-in Claude Code CLI with access to the named model. On Windows the runner expects a native `claude.exe` on PATH. Running the pilot again uses hosted requests and consumes the account's usage allowance.

The current runner halts the campaign when a request fails or returns unusable output, cost, or model metadata. An incomplete campaign retains its ledger and leaves an `incomplete.json` marker in place of a cost summary. The [exact runner from the recorded pilot](https://github.com/ompatelz/Anvil/blob/5fb71b472072b661b0ed41f06756be5f105b8f78/docs/evidence/hosted-edit-format/run_hosted_pilot.py) is pinned separately so its hash still matches the published protocol.

```powershell
git switch --detach 28989770fa89ee0919ad290b624cdc9503508048
uv venv --python 3.14.6 .venv-portfolio
uv pip install --python .venv-portfolio/Scripts/python.exe -e '.[test]'
.venv-portfolio/Scripts/python.exe '<path-to-run_hosted_pilot.py>' '<new-output-directory>'
```

The [protocol](hosted-run-01/protocol.json) gives the exact invocation and runner hash. The [paired report](hosted-run-01/paired/report.json) links each attempt to its trace. The [usage ledger](hosted-run-01/provider-usage.jsonl) supports the [cost summary](hosted-run-01/summary.json). All 12 traces and 48 usage rows were checked against the run plan, model identity, and per-arm cost totals.
