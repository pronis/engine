# External MCP Server Integration

OpenJarvis can extend agent capabilities by connecting to external [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) servers. This allows agents to use tools provided by services like Home Assistant, databases, custom APIs, or any MCP-compatible server -- without writing custom tool code.

## How It Works

When OpenJarvis starts, it reads the `[tools.mcp]` section in `config.toml`. For each configured server, it:

1. Opens a connection using the appropriate transport (Streamable HTTP or stdio).
2. Performs the MCP initialize handshake (protocol version negotiation and `initialized` notification).
3. Discovers available tools via `tools/list`.
4. Wraps each discovered tool as a standard `BaseTool` so agents can call them like any built-in tool.

If a server is unreachable or returns an error, OpenJarvis logs a warning and continues loading the remaining servers. One broken server does not prevent other tools from being available.

## Configuration

External MCP servers are configured in `config.toml` under `[tools.mcp]`. The
`servers` field accepts either inline JSON or a path to a JSON file:

```toml
[tools.mcp]
enabled = true
servers = '[{"name": "homeassistant", "url": "http://172.16.3.1:9583/private_abc123"}]'
```

For larger configurations, keep the server objects in a separate file next to
`config.toml`:

```toml
[tools.mcp]
enabled = true
servers = "mcp-servers.json"
```

```json
[
  {
    "name": "homeassistant",
    "url": "http://172.16.3.1:9583/private_abc123"
  },
  {
    "name": "database",
    "command": "db-mcp-server",
    "args": ["--db", "postgres://localhost/mydb"]
  }
]
```

Relative paths are resolved from the directory containing `config.toml` and
must remain inside that directory. Absolute paths (including paths expanded
from `~`) are also supported. A file may contain either an array of server
objects or one server object, which OpenJarvis wraps in an array.

Inline `servers` values are **JSON-encoded strings** containing an array of
server objects. Each object defines one external MCP server.

!!! note
    An inline value must be a JSON string (with single-quote TOML delimiters
    around it), not a native TOML array. A file path is a normal TOML string.

## Server Config Schema

Each server object supports the following fields:

| Field            | Type           | Required | Description                                              |
|------------------|----------------|----------|----------------------------------------------------------|
| `name`           | string         | No       | Human-readable name used in log messages. Defaults to `<unnamed>`. |
| `url`            | string         | No*      | URL for Streamable HTTP transport.                       |
| `token`          | string         | No       | Bearer token sent as `Authorization: Bearer <token>` with Streamable HTTP (e.g. a Home Assistant long-lived access token). Keep a file-based `servers` config owner-readable only (`chmod 600`) when it holds tokens. |
| `command`         | string         | No*      | Command to launch a stdio-based MCP server.              |
| `args`           | list of strings| No       | Arguments passed to the stdio command.                   |
| `include_tools`  | list of strings| No       | Whitelist of tool names to import. Only these tools are loaded. |
| `exclude_tools`  | list of strings| No       | Blacklist of tool names to skip. All other tools are loaded. |

*Either `url` or `command` must be provided. If neither is set, the server is skipped with a warning.

When both `include_tools` and `exclude_tools` are specified, the whitelist is applied first, then the blacklist filters the result.

## Examples

### Home Assistant via Streamable HTTP

Connect to the [ha-mcp](https://github.com/tevonsb/ha-mcp) Home Assistant add-on:

```toml
[tools.mcp]
enabled = true
servers = '[{"name": "homeassistant", "url": "http://172.16.3.1:9583/private_abc123"}]'
```

This discovers all HA tools (entity control, automations, history, etc.) and makes them available to agents.

### Stdio Server

Launch a local MCP server as a subprocess:

```toml
[tools.mcp]
enabled = true
servers = '[{"name": "myserver", "command": "python", "args": ["-m", "my_mcp_server"]}]'
```

OpenJarvis starts the process automatically, communicates via JSON-RPC over stdin/stdout, and terminates it on shutdown.

### Multiple Servers

```toml
[tools.mcp]
enabled = true
servers = '[{"name": "homeassistant", "url": "http://172.16.3.1:9583/private_abc123"}, {"name": "database", "command": "db-mcp-server", "args": ["--db", "postgres://localhost/mydb"]}]'
```

### Tool Filtering

When a server exposes many tools but you only need a few, use `include_tools` to whitelist:

```toml
[tools.mcp]
enabled = true
servers = '[{"name": "ha", "url": "http://172.16.3.1:9583/private_abc123", "include_tools": ["hassTurnOn", "hassTurnOff", "hassGetState"]}]'
```

To load everything except specific tools, use `exclude_tools`:

```toml
[tools.mcp]
enabled = true
servers = '[{"name": "ha", "url": "http://172.16.3.1:9583/private_abc123", "exclude_tools": ["hassCreateBackup", "hassDeleteBackup"]}]'
```

Tool names must match what the server reports. Home Assistant's built-in MCP
Server integration (`https://<host>/api/mcp`) prefixes them with their domain,
e.g. `homeassistant__GetLiveContext` or `intent__HassTurnOn`.

!!! note
    `jarvis ask`, `jarvis serve` and `jarvis chat` also apply the agent's tool
    list (`--tools`, otherwise `[tools] enabled` / `[agent] tools`) to MCP
    tools. If you set such a list, add the MCP tool names you want to it;
    leave it unset to load every tool that passes the per-server filters.
    MCP tools are only offered to agents that use tools (e.g. `native_react`,
    `orchestrator`), not to `simple`.

## Transport Types

### Streamable HTTP

Used when the `url` field is set. The transport sends JSON-RPC requests as HTTP POST to the given URL using `httpx`. It tracks the `Mcp-Session-Id` header across requests as required by the MCP Streamable HTTP specification.

**When to use:** Remote MCP servers, services running as HTTP endpoints (e.g., Home Assistant MCP add-on, cloud-hosted MCP servers).

**Connection parameters:**

- Connect timeout: 10 seconds
- Request timeout: 60 seconds

### Stdio

Used when the `command` field is set. OpenJarvis spawns the command as a subprocess and communicates via JSON-RPC lines on stdin/stdout.

**When to use:** Local MCP servers distributed as CLI tools, development/testing, servers that require filesystem access on the same machine.

!!! info "SSETransport alias"
    `SSETransport` is provided as a backward-compatible alias for `StreamableHTTPTransport`. Both refer to the same implementation.

## Keeping Credentials Out of the Config

By default a server's `token` — or a secret in a stdio server's `env` — is the
real value, written in the config file and held in memory for as long as
OpenJarvis runs. Turn on the secret proxy to keep only a placeholder there:

```toml
[security.secret_proxy]
enabled = true
# vault_path / key_path default to the `jarvis vault` store beside
# [security] vault_key_path.
```

```json
[
  {
    "name": "homeassistant",
    "url": "http://172.16.3.1:9583/mcp",
    "token": "{{oj:secret:HOME_ASSISTANT_TOKEN}}"
  }
]
```

Store the value once with `jarvis vault set HOME_ASSISTANT_TOKEN <value>`. The
placeholder is what the config file, the transport object, an agent's saved MCP
grant and any log line ever carry; the real value is read from the vault only
while the outgoing request is built, and is not cached.

For a stdio server, an `env` object is passed to the child process the same way
— and only when this flag is on, since OpenJarvis otherwise ignores that field.

If the vault cannot be read, or holds no entry for a name a server references,
startup fails with `VaultUnavailableError` naming the vault file, rather than
launching servers whose credentials will fail later inside a tool call. This is
the one MCP failure that is not "skip that server and carry on".

## Adding a Remote Server from the App

Settings has a section called **Connected services (MCP)** for remote servers (an
`http://` or `https://` address). No file editing and no restart.

1. Paste the service address and, if it asks for one, its access key.
2. Press **Check**. The app connects and lists what the service offers. Nothing is ticked.
3. Tick only what the assistant may use, give the service a short name, press **Connect**.
4. **Remove** (with a confirmation) takes the service and its saved key away.

The next chat sees the change. Only ticked tools are ever offered to the model, and the
list is checked against what the service really offers. Programs run on your own machine
(stdio servers) are not added this way; edit the file as above.

What it does behind the screen (`/v1/mcp/servers`):

- The access key goes to the encrypted vault under `MCP_<name>_TOKEN`; the settings file
  only gets the `{{oj:secret:MCP_<name>_TOKEN}}` placeholder (see the next section). If a
  key is given and `[security.secret_proxy]` is off, it is switched on, because the
  placeholder is only replaced by the key while the proxy is on.
- Only the `servers = '...'` line of `[tools.mcp]` is rewritten; comments stay. If `servers`
  names a JSON file, the app refuses (409) and you edit that file by hand.
- Writing needs a caller listed in `[security] connectors_write_principals` when that list
  is set, like the connector routes.
- Agents with a list-based tool grant (see PATCHES.md, patch 3) must be approved again
  after a change, since the server set is part of what was approved.
- `[tools] enabled`, when set, still limits what is offered; tools it excludes are
  reported as `gated_out` in the response.

## Servers You Host Yourself

By default every MCP server counts as the outside world: under
`security.taint_tracking` its results mark the lane `EXTERNAL`, and an
`EXTERNAL` lane needs an approval per call before it may reach `channel_send`,
`shell_exec`, `file_write` or `git_tool`. That is right for a hosted server and
tedious for the filesystem server running as a child of your own process.

```toml
[security]
trust_local_mcp = true
```

On, a server this machine hosts counts as local: a stdio server (a child
process of OpenJarvis) and an http/ws URL whose host is a loopback address or
`localhost`. Its arguments then skip the boundary guard and its results stop
tainting the lane. The hostname alone decides it — no DNS lookup is made, so a
name that happens to resolve to `127.0.0.1` is still treated as remote.

This buys convenience, not safety. A server on this box is free to fetch the
internet, read a shared drive, or hand back whatever a webhook posted to it, and
with the flag on those bytes drive the four sinks above with no approval. Turn
it on only for servers whose output you would trust that far, and leave it off
for a local proxy that relays a remote service.

## Error Handling

OpenJarvis handles MCP server failures gracefully:

- **Server unreachable:** A warning is logged and the server is skipped. All other servers and built-in tools continue to load normally.
- **Timeout:** HTTP requests time out after 60 seconds. The server is skipped with a warning.
- **Invalid config:** If the `servers` JSON is malformed or a server entry has neither `url` nor `command`, a warning is logged and that entry is skipped.
- **Tool discovery failure:** If `tools/list` fails on a server, the error is caught and the server is skipped.
- **Runtime tool call failure:** If a tool call to an external MCP server fails at runtime, it returns a `ToolResult` with `success=False` and the error message.

No single server failure causes OpenJarvis to crash or prevents other tools from working.

## Troubleshooting

### Server not discovered

1. Check that `[tools.mcp]` has `enabled = true`.
2. Verify the inline `servers` JSON is valid, or that the configured JSON file
   exists and is readable. A common mistake is using TOML arrays instead of a
   JSON string.
3. Check the OpenJarvis logs for warnings like `Failed to discover external MCP tools`.

### Connection refused / timeout

1. Verify the server is running and reachable from the OpenJarvis host: `curl -v http://host:port/`.
2. Check firewall rules between the OpenJarvis container and the MCP server.
3. For Docker deployments, ensure both containers are on the same network or use host IPs.

### Tools not appearing

1. Run with debug logging to see which tools were discovered.
2. Check if `include_tools` or `exclude_tools` filters are too restrictive.
3. Verify the MCP server actually exposes tools via `tools/list` (some servers only expose resources or prompts).

### Stdio server crashes immediately

1. Test the command manually: `python -m my_mcp_server` should start and wait for input on stdin.
2. Check stderr output in the OpenJarvis logs for error messages from the subprocess.
3. Ensure all dependencies for the MCP server are installed in the same environment.
