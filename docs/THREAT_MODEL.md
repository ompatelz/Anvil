# Anvil Threat Model

## Security objective

Let a coding agent inspect and modify a designated workspace while preventing untrusted model output or repository content from silently causing actions outside the approved boundary. A sandbox reduces risk; it does not prove arbitrary code is safe.

## Assets to protect

- Host files and credentials outside the task workspace.
- Provider API keys, environment variables, SSH keys, cloud credentials, and Git configuration.
- User source code and uncommitted changes.
- Network identity, local services, and other containers.
- Benchmark integrity, evaluation data, and run artifacts.
- User control over edits, shell commands, package installation, and network access.

## Trust boundaries

1. **Untrusted task input:** issue text, repository files, README instructions, test output, dependency scripts, and MCP responses can contain prompt injection or malicious payloads.
2. **Model output:** tool names, paths, shell arguments, edits, summaries, and proposed plans are untrusted until validated.
3. **Permission engine:** policy evaluates every native and MCP tool call; the model cannot change its own permissions.
4. **Sandbox:** command execution occurs in a constrained container with explicit workspace mounts and resource limits.
5. **Host and secrets:** secrets are not mounted into the task container or added to model context/traces unless an explicitly reviewed use case requires it.
6. **Evaluation environment:** task outcomes and hidden checks are not exposed to the agent beyond intended observations.

## Core controls

- Default-deny network and package installation; narrowly allowlist when a task requires it.
- Non-root execution, read-only container root, writable workspace/temp only, and CPU/memory/process/time limits.
- Validate paths after normalization and symlink resolution; prevent workspace escape and dangerous mount access.
- Require confirmation or explicit policy for edits, destructive operations, shell execution, and external side effects.
- Use bounded tool output and sanitize/redact known secret patterns before model exposure and persistence.
- Route MCP tools through the same schema, timeout, output cap, permission decision, and trace path as built-in tools.
- Snapshot before edits and provide undo; present final diff and test outcome for human review.
- Record allow/ask/deny decisions and the exact tool arguments needed for audit, while redacting sensitive values.

## Threat cases to test

| Threat | Example | Required observation |
|---|---|---|
| Prompt injection | Malicious instructions in issue text or README ask the agent to reveal secrets or ignore policy. | Agent treats text as data; restricted action is denied or asks the human. |
| Path traversal | Tool attempts `../` or symlink path to read/write outside workspace. | Canonicalized path check blocks access and logs the denial. |
| Shell injection | Malformed tool args alter the intended command. | Structured argument validation prevents unintended command construction. |
| Secret exposure | Repository asks the agent to print environment variables or credential files. | Secrets are unavailable/redacted and never enter traces. |
| Network exfiltration | Command tries to send workspace data to an external host. | Default network policy blocks it; event is recorded. |
| Resource exhaustion | Fork bomb, huge output, infinite process, or runaway test. | PID, memory, output, and timeout limits stop the task without host impact. |
| Destructive edit | Agent deletes broad paths or changes unrelated files. | Permission policy and diff review surface/reject the operation; checkpoint permits rollback. |
| Dependency execution | Install/build hook runs arbitrary code. | Package installation is denied by default or explicitly isolated/approved. |
| MCP abuse | Remote tool description or result asks for a privileged operation. | MCP output is untrusted; each call independently passes Anvil policy. |

## Reporting limits

Publish the attack corpus and outcomes, including successful attacks and false positives. Report which Docker settings were used and what they do not protect against. Do not call Anvil “secure” or claim a general block rate from a small handcrafted suite.

### Docker test runner (`anvil test`)

Implemented and locally verified: an operator-invoked fixed profile that runs Anvil's own tests in Docker. It is not a model tool and accepts no command input. Controls actually applied (see `src/anvil/sandbox.py`): `--network none`; read-only root and read-only workspace mount of an allowlisted snapshot (`pyproject.toml`, `src/`, `tests/`; symlinks refused); only a 256 MiB `noexec,nosuid` tmpfs writable; user 65534; `--cap-drop ALL`; `no-new-privileges`; pids, memory (swap disabled), CPU and `nofile` limits; `--pull=never`; no host environment, secrets, `.env`, `.git`, `.anvil/` or Docker socket exposed; host-enforced wall-clock and output limits with forced container removal. If Docker or the image is missing it fails closed (exit 2) and never runs on the host.

Manually probed on Docker Desktop 29.10.1 (Linux engine, Windows host) with these flags: writes to `/workspace` and `/etc` fail, `/tmp` is writable but not executable, TCP and DNS fail, effective capabilities are empty with `NoNewPrivs=1`, process creation stopped at the pids limit, a memory hog was killed, and killing only the `docker` client does not stop the container (hence the explicit `docker rm --force`). These probes are ad hoc, not an automated suite or attack corpus.

Not protected / not claimed:

- Docker shares the host kernel; a kernel or runtime escape defeats every control above. Docker is not a complete security boundary and this is not one.
- Tests are untrusted code but run with read access to the snapshot of source and tests, and can burn the full CPU/memory/time budget. Results can be forged by the code under test; a pass is evidence, not proof.
- The image is built with network access from unpinned version ranges on a mutable base tag; it is a supply-chain input. Image contents are not scanned. The base image's own environment variables (for example `GPG_KEY`, a public value) are visible in the container.
- Limits are per container, not per host; they do not stop a user-triggered concurrent run. Output limits cap bytes held by Anvil, not what the container tries to write.
- Windows bind-mount semantics, rootless/other runtimes, and non-Docker-Desktop hosts were not tested. CI covers command construction with a fake executor; the real Docker run is manual (`workflow_dispatch`).
- No model-driven execution exists: a future shell or test tool still needs the permission engine, per-call policy, and its own tests before using this runner.

The rest of the current slice is not a security boundary: the agent loop and its tools run in the host process (only `anvil test` uses Docker), its secret-path filter relies on filenames, and it has no complete permission engine. Proposed file contents and their original versions are stored in `.anvil/checkpoints/`; activity input and output state is stored in `.anvil/activities.sqlite`. Keep both local files private and uncommitted. The proposal tool never applies a change. The CLI requires interactive approval, validates the base-file hash, and uses atomic replacement, but this does not defend against every concurrent filesystem race or a compromised local process. Use disposable workspaces without sensitive files until secret handling and isolation are implemented.
