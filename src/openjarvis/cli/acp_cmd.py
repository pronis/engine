"""``jarvis acp`` — drive an external Agent Client Protocol agent.

An entry in ``[acp.agents]`` names a process that speaks ACP over stdio
(``omp acp``, for one). Its permission requests go through the approval
store like any other gated call; ``[acp.permissions]`` decides which class
of request is answered without asking.
"""

from __future__ import annotations

import os
import shutil
from typing import Any, Dict, List, Optional

import click


def _agent_spec(config: Any, name: str) -> Dict[str, Any]:
    agents = dict(getattr(getattr(config, "acp", None), "agents", {}) or {})
    if not agents:
        raise click.ClickException(
            "No ACP agents configured — add one under [acp.agents] "
            '(e.g. omp = { command = "omp", args = ["acp"] }).'
        )
    if not name:
        name = sorted(agents)[0]
    spec = agents.get(name)
    if not isinstance(spec, dict) or not spec.get("command"):
        raise click.ClickException(
            f"Unknown ACP agent {name!r} (configured: {', '.join(sorted(agents))})"
        )
    return {**spec, "name": name}


def _command(spec: Dict[str, Any]) -> List[str]:
    command = str(spec["command"])
    resolved = shutil.which(command) or command
    return [resolved, *(str(a) for a in spec.get("args") or [])]


def _mcp_servers(config: Any) -> List[Dict[str, Any]]:
    """The MCP servers the core would load, handed on to the agent."""
    from openjarvis.core.config import resolve_mcp_servers

    mcp = config.tools.mcp
    if not (mcp.enabled and mcp.servers):
        return []
    try:
        return list(resolve_mcp_servers(mcp.servers, config._config_dir))
    except Exception as exc:  # a bad server list must not block the agent
        click.echo(f"Ignoring [tools.mcp] servers: {exc}", err=True)
        return []


@click.group()
def acp() -> None:
    """Run external agents over the Agent Client Protocol."""


@acp.command("agents")
def agents_cmd() -> None:
    """List the configured ACP agents."""
    from openjarvis.core.config import load_config

    agents = dict(getattr(load_config().acp, "agents", {}) or {})
    if not agents:
        click.echo("No ACP agents configured ([acp.agents]).")
        return
    for name in sorted(agents):
        spec = agents[name] if isinstance(agents[name], dict) else {}
        line = " ".join([str(spec.get("command", "?")),
                         *(str(a) for a in spec.get("args") or [])])
        found = "" if shutil.which(str(spec.get("command", ""))) else "  (not on PATH)"
        click.echo(f"{name}: {line}{found}")


@acp.command("run")
@click.argument("prompt", nargs=-1, required=True)
@click.option("--agent", "agent_name", default="",
              help="Agent from [acp.agents] (default: the first by name).")
@click.option("--cwd", default=None, help="Working directory for the session.")
@click.option("--timeout", type=float, default=600.0,
              help="Seconds to wait for the agent's turn.")
def run_cmd(prompt: tuple, agent_name: str, cwd: Optional[str],
            timeout: float) -> None:
    """Send one prompt to an ACP agent and print its answer."""
    from openjarvis.acp import ACPClient, resolve_policy
    from openjarvis.core.config import load_config

    config = load_config()
    spec = _agent_spec(config, agent_name)
    workdir = cwd or spec.get("cwd") or os.getcwd()
    env = {**os.environ, **{str(k): str(v) for k, v in (spec.get("env") or {}).items()}}

    with ACPClient(
        _command(spec),
        cwd=str(workdir),
        env=env,
        permission_policy=resolve_policy(config),
        permission_timeout=getattr(config.acp, "permission_timeout_seconds", 600.0),
        request_timeout=timeout,
    ) as client:
        client.initialize()
        session_id = client.new_session(str(workdir), _mcp_servers(config))
        result = client.prompt(session_id, " ".join(prompt))
    if result.text:
        click.echo(result.text)
    if result.stop_reason != "end_turn":
        raise click.ClickException(f"Agent stopped: {result.stop_reason}")


__all__ = ["acp"]
