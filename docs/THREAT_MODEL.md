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

The current slice is not a security boundary: it runs in the host process, its secret-path filter relies on filenames, and it has no complete permission engine or Docker sandbox. Proposed file contents and their original versions are stored in `.anvil/checkpoints/`; activity input and output state is stored in `.anvil/activities.sqlite`. Keep both local files private and uncommitted. The proposal tool never applies a change. The CLI requires interactive approval, validates the base-file hash, and uses atomic replacement, but this does not defend against every concurrent filesystem race or a compromised local process. Use disposable workspaces without sensitive files until secret handling and isolation are implemented.
