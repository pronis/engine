# System Access

How to give an agent access to the machine it runs on, and where the real
limits are.

!!! warning
    `shell_exec` runs arbitrary commands as your user. There is no command
    allowlist, no denylist, and no sandbox unless you turn one on. An agent
    holding this tool can do anything you can do from a terminal.

---

## Start here: you probably have no tools enabled

If the agent tells you it can't run commands or read files, that's usually not
a permissions problem. It means no tools were enabled in the first place.

Tools come from `tools.enabled`, falling back to `agent.tools`. Both default to
empty, and an empty value builds the agent with **zero tools**. Nothing is
enabled by default.

First check whether you have a config file at all:

```bash
cat ~/.openjarvis/config.toml
```

If it isn't there, that's your answer. Create it:

```toml
[engine]
default = "ollama"

[intelligence]
default_model = "qwen3.5:9b"

[agent]
default_agent = "orchestrator"

[tools]
enabled = ["shell_exec", "file_read", "file_write", "think"]
```

There's a fuller version at
`configs/openjarvis/examples/full-system-access.toml`.

Then confirm the list actually resolved:

```bash
python -c "from openjarvis.core.config import load_config; print(load_config().tools.enabled)"
```

---

## What the tools reach

| Tool | Scope |
|------|-------|
| `shell_exec` | Any command, as your user. 30s default timeout, 300s max, output capped at 100 KB per stream. |
| `file_read` | Any readable path. 1 MB cap. |
| `file_write` | Any writable path. 10 MB cap, can create parent directories. |
| `apply_patch` | Applies unified diffs to any path. |
| `code_interpreter` | Python in a subprocess, behind a coarse pattern blocklist. |

`file_read` and `file_write` take an `allowed_dirs` argument that limits them to
a set of directories. When the argument is not passed they use
`[security] allowed_dirs` from `config.toml`:

```toml
[security]
allowed_dirs = ["/home/user/workspace"]
```

When the list is empty (the default) every path is allowed. This restricts only
these two tools; `shell_exec`, `apply_patch` and `code_interpreter` are not
affected, so use the container sandbox if you need a real filesystem jail.
Relative file names resolve inside the first allowed directory. Paths using
`..` or symlinks must still resolve within an allowed directory. Use an array
of non-empty directory paths; invalid or unreadable configuration prevents the
file tools from loading instead of removing their restrictions. Explicit
configuration supplied to the CLI, SDK, or system builder uses the same policy,
including managed-agent streaming, scheduled ticks, and ephemeral turns.

### Sensitive filenames

`file_read` and `file_write` refuse names matching a short glob list: `.env`,
`*.pem`, `id_rsa`, `credentials.*` and a dozen or so others. It matches on the
filename only, not the path or the contents, and only those two tools consult
it. `shell_exec`, `apply_patch` and `code_interpreter` skip it entirely, so
`cat ~/.ssh/id_rsa` through `shell_exec` works fine. Treat it as protection
against fat fingers, not as a security boundary.

---

## Confirmation behaviour

`shell_exec`, `git_commit` and `agent_kill` are marked `requires_confirmation`.
With `security.enforce_tool_confirmation` off, what that translates to depends
on how you launched the agent (on, the default, see the note below):

| Entry point | Behaviour |
|-------------|-----------|
| `jarvis chat` | Prompts before each call. |
| `jarvis ask` | Prompts on a terminal, refuses without one. Pass `--yes` to auto-approve. |
| `jarvis agent ask` | Auto-approves. Pass `--no-yes` if you want prompts. |
| HTTP server, desktop app | Auto-approves. Tools you added to an agent's toolkit count as pre-approved. |
| Embedded via `SystemBuilder` | No callback is wired, so these tools fail closed. |

That last row catches people out. If `shell_exec` returns "requires
confirmation but no confirmation callback is available", you're constructing the
agent yourself and need to pass a `confirm_callback`.

!!! note "`enforce_tool_confirmation` (EvolveJarvis patch #2)"
    With `security.enforce_tool_confirmation = true` (the default), every entry
    point that used to auto-approve — `jarvis ask`, `jarvis agents ask --yes`,
    the server's managed-agent streams and channel bridges, and scheduled ticks —
    parks each confirmation-gated call in the approval queue and waits for
    `POST /v1/approvals/{id}/approve` (or `/deny`). No answer within
    `security.approval_timeout_seconds` (600) is a denial the agent sees as a
    tool error. A `permission_memory` rule for `tool_call:<name>` answers
    without asking. Set the flag to `false` to restore the behaviour in the table.

---

## External ACP agents

`jarvis acp run` drives an agent that speaks the [Agent Client
Protocol](https://agentclientprotocol.com) over stdio. It is a hand, not a
peer: every `session/request_permission` the agent sends parks in the same
approval queue as a local tool call, and the agent is only ever answered
"allow once" or "reject once" — a rule it should be allowed to remember is
recorded in `permission_memory`, never inside the agent.

```toml
[acp.agents.omp]
command = "omp"
args = ["acp"]

[acp.agents.claude]
command = "claude-code-acp"
# Claude Code refuses to start inside another Claude Code session.
env = { CLAUDECODE = "" }

[acp.permissions]
# Off: every request parks at tier `high`.
enabled = true
# Which row of [security.approval_policy] names the auto-approve bar.
context = "interactive"
# Optional: override the ACP tool kind → command class map.
kinds = { fetch = "network" }
```

The agent's tool kind — and, for `execute`, the command it proposes — is
classified read / write / network / install / destructive, exactly as
`shell_exec` is. Anything at or under the context's bar is answered without
asking; anything above it parks at the tier its class carries, so a `read`
may be remembered after one approval while a `delete` asks every time.
`install` always asks.

Tools named in `approval_policy.ALWAYS_ASK` (today `research_private`) ask like
`install` in every context, with or without the policy: no bar and no remembered
"always allow" answers them, and with confirmation off they are denied.

These are also the only gated tools the plain chat route (`/v1/chat/completions`,
which the cockpit's chat uses) can ask about. There, an always-ask tool parks a
card and the turn waits for the answer; every other `requires_confirmation` tool
is refused with "no confirmation callback is available", as it was before chat
had any callback, so no bar or remembered rule can run `shell_exec` from chat.

Only a principal named in `[security] always_ask_approvers` may approve such a
card (`POST /v1/approvals/{id}/approve` answers 403 to anyone else); any caller
may still deny it. The list is empty by default, so nobody can approve one until
the owner names the principal their own interface uses: the asking agent's token
must never be on it, or it could approve its own request.

| ACP kind | Class | Tier |
|----------|-------|------|
| `read`, `search`, `think`, `switch_mode` | read | low |
| `edit`, `move`, `other` | write | medium |
| `fetch` | network | medium |
| `execute` | from the command (`ls` reads, `rm -rf` destroys) | that class's tier |
| `delete` | destructive | high |

An agent that sends a command under some other kind — or under no kind at all
— is classified by whichever of the two is stricter, so a `rm` never arrives
as a plain write.

### Dialects

Both agents speak protocol 1 and the same client drives them, but what they put
on the wire differs. Verified 2026-09-02 by handshaking each one.

| | `omp acp` (oh-my-pi 17.3.5) | `claude-code-acp` (0.16.2) |
|---|---|---|
| `agentInfo.name` | `oh-my-pi` | `@zed-industries/claude-code-acp` |
| `authMethods` | `agent` — the provider keys already under `~/.omp` | `claude-login` — "Run `claude /login`" |
| MCP transports | http and sse | http and sse |
| `sessionCapabilities` | list, fork, resume, close | list, fork, resume |
| `session/new` result | `sessionId` (needs a configured provider to open one) | `sessionId`, the model list, and the permission modes `default` / `acceptEdits` / `plan` / `dontAsk` / `bypassPermissions` |
| Extra `session/update` kinds | not observed (no session opened here) | `available_commands_update`, `current_mode_update`, `agent_thought_chunk`, `plan` |

Two `claude-code-acp` habits contradict what the schema suggests, and the
client is built for both:

- **A permission request carries no `kind`.** Its `toolCall` is only
  `toolCallId`, `title` and `rawInput`, so the kind table above sees `other`
  and the command in `rawInput` is the one thing that separates an `rm` from
  an `ls`. That is why a command found under a non-`execute` kind raises the
  class rather than being ignored.
- **`allow_always` is offered first.** The client picks the `allow_once`
  option whatever the order, and never `allow_always`: the remembered rule
  belongs to the store.

`session/prompt` comes back with a `stopReason` and nothing else — no `usage`
— so a turn's token cost is not visible to the client.

`claude-code-acp` also settles most calls itself — its own permission layer
reads the user `settings.json` and the session mode — so only what it cannot
settle ever reaches ACP. Its environment needs `CLAUDECODE` empty or unset
(the Claude Code CLI refuses to start inside another session), and its
`CLAUDE_CONFIG_DIR` — `~/.claude` unless set — must be writable: the Agent SDK
appends to `<config>/debug/`, and an `ENOENT` there kills the adapter
mid-session.

**DeepSeek Harness (`dsh`) has no dialect entry above — checked
2026-09-02, blocked before a handshake.** `dsh`'s own `acp` profile composes
(`dsh plugin --profile acp add @deepseek-ai/dsh-acp`) but never answers
`initialize`: `@deepseek-ai/dsh-acp`'s package.json carries no `dsh.bundle`,
so the plugin installer adds it as a plain dependency rather than a profile
layer, and nothing in the composed tree ever starts it — a JSON-RPC
`initialize` line on stdin gets no reply and no stderr. The package meant to
run it as a bin, `@deepseek-ai/dsh-acp-demo`, cannot be installed at all: its
published `0.0.1-rc.1` manifest depends on `@deepseek-ai/dsh-workspace-context`
and, once that name is aliased to the package it likely meant
(`@deepseek-ai/dsh-workspace`), on `@deepseek-ai/dsh-paths` — both a bare
`404` from `registry.npmjs.org` directly, not a sandbox artifact. See
`tests/acp/test_dsh_harness.py`, which stays skipped until a working `dsh`
ACP command exists to record the real dialect against.

---

## macOS: Full Disk Access

On macOS the operating system is the real boundary, not the config. Shell
access and ordinary file access start working as soon as you enable the tools.
TCC-protected data does not: Messages, Mail, Photos, Safari history, Contacts
and Calendar all stay locked, and no config key will change that.

Grant Full Disk Access to whichever process hosts the backend. Child processes
inherit it:

| How you run OpenJarvis | Grant access to |
|------------------------|-----------------|
| CLI (`jarvis ask`, `jarvis chat`) | Your terminal (Terminal, iTerm, Warp) |
| Desktop app | `OpenJarvis.app`, which spawns `jarvis serve` beneath it |
| launchd (`deploy/launchd/com.openjarvis.plist`) | The `jarvis` binary, as its own entry |

System Settings, then Privacy & Security, then Full Disk Access, then **+**.

A launchd daemon gets its own TCC context, so granting access to Terminal does
nothing for it. Add `/usr/local/bin/jarvis` separately.

To check whether the grant took:

```bash
head -c 16 ~/Library/Messages/chat.db >/dev/null 2>&1 \
  && echo "granted" || echo "denied"
```

Restart the host process after you change the setting.

### Driving Mac apps

AppleScript works through `shell_exec`:

```
osascript -e 'tell application "Music" to play'
```

macOS asks for Automation permission once per target app, the first time you
touch it.

---

## What you can't do

There's no computer use. OpenJarvis can't see your screen, move the pointer or
send keystrokes. No tool for it is registered and no input automation library
appears anywhere in the codebase, so granting Accessibility or Screen Recording
buys you nothing on its own.

The `click` and `type` actions you'll find are Playwright, scoped to a browser
page rather than the desktop.

Some of this is reachable through `shell_exec` if you bring the tooling
yourself. `screencapture` will take screenshots once you've granted Screen
Recording, and something like `cliclick` will move the pointer. That gets you
scripted actions. It doesn't get you an agent that looks at the screen and
works out where to click.

---

## Narrowing access

Access widens and narrows through `tools.enabled`. Drop entries to take
capabilities away. That list is the whole grant.

Two stronger isolation options exist. Both are off by default:

```toml
[sandbox]
enabled = true          # run tools inside a container
runtime = "docker"

[security.capabilities]
enabled = true          # RBAC over declared tool capabilities
policy_path = "~/.openjarvis/policy.yaml"
```

!!! note "Capabilities are open by default even once enabled"
    `CapabilityPolicy` is built with `default_deny=False` and no config key
    exposes that flag, so an agent with no explicit policy entry gets every
    capability. Write entries for every agent you mean to restrict.

For anything untrusted, reach for `docker_shell_exec` and
`code_interpreter_docker` rather than the host-side versions.

---

## See also

- [Security](security.md) for scanners, the audit log and guardrails
- [Tools](tools.md) for the full registry
- [Code Assistant](code-assistant.md) for a narrower shell-enabled setup
- [External MCP Servers](mcp-external-servers.md) for capabilities OpenJarvis doesn't ship
