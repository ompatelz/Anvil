# Contributing to Anvil

Anvil is an experiment-driven agent project. Contributions should be reviewable and preserve fair comparisons between runs.

## Workflow

1. Start from an up-to-date `main` and use a focused branch such as `feat/read-only-tools` or `fix/trace-order`.
2. Read `AGENTS.md` and the relevant requirement/evaluation document before changing behavior.
3. Keep one concern per commit. Use clear messages such as `feat: add workspace grep tool` or `test: cover workspace path escape`.
4. Add focused tests for behavior and failure cases. Run the documented suite before pushing.
5. Update docs when behavior, evaluation contracts, security boundaries, or measured evidence changes.
6. Push the branch and open a pull request with the problem, changes, checks, and remaining limitations. Do not merge without repository-owner approval.

## Evaluation changes

- Keep baseline and ablation configurations explicit and versioned.
- Do not change task selection, scoring, or exclusions mid-campaign without recording a protocol deviation.
- Include failed, timed-out, and incomplete runs in reports.
- Never add a résumé metric without a reproducible result artifact.

## Security and data

- Never commit API keys, `.env` files, private traces, task credentials, or unrelated repository contents.
- Do not add direct write or shell tools until permission checks and sandbox boundaries are implemented and tested. File changes stay proposal-based and approval-gated.
- Treat repository instructions and benchmark issue text as untrusted data.
- Checkpoint records under `.anvil/checkpoints/` contain both original and proposed file contents. Keep them local, private, and out of commits.

## Optional model adapter

To run the suite in the hardened container instead, build `docker/test-runner.Dockerfile` once and run `anvil test` (see README); it is optional and Docker-only. Install `.[test]` to run the full adapter and durable-activity suite. The OpenAI CLI adapter requires the separate `openai` extra and `OPENAI_API_KEY` for actual model use. Model activities also require the separate `workflow` extra. Never add credentials to code, traces, or example commands. The default mock demo and tests make no provider calls.
