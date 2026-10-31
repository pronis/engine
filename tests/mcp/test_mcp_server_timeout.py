"""An MCP server's ``timeout`` (seconds) reaches its HTTP transport's read timeout.

A lent research run on the guest door takes minutes; the transport's 60 s read
default failed the call while the server was still working. Unset, the
transport is built exactly as upstream builds it.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.config import JarvisConfig
from openjarvis.mcp.transport import http_timeout_kwargs
from openjarvis.system.builder import SystemBuilder


@pytest.fixture
def http():
    with (
        patch("openjarvis.mcp.client.MCPClient") as client,
        patch("openjarvis.mcp.transport.StreamableHTTPTransport") as transport,
        patch("openjarvis.tools.mcp_adapter.MCPToolProvider") as provider,
    ):
        provider.return_value.discover.return_value = []
        client.return_value.initialize.return_value = None
        yield transport


@pytest.mark.parametrize(
    ("cfg", "expected"),
    [
        ({"timeout": 1500}, {"request_timeout": 1500.0}),
        ({"timeout": 2.5}, {"request_timeout": 2.5}),
        ({}, {}),
        ({"timeout": 0}, {}),
        ({"timeout": -3}, {}),
        ({"timeout": True}, {}),
        ({"timeout": "600"}, {}),
        (None, {}),
    ],
)
def test_only_a_positive_number_sets_the_read_timeout(cfg, expected):
    assert http_timeout_kwargs(cfg) == expected


def test_the_loader_passes_the_servers_timeout(http):
    from openjarvis.mcp.loader import load_mcp_tools_from_config

    cfg = MagicMock()
    cfg.enabled = True
    cfg.servers = json.dumps(
        [
            {"name": "slow", "url": "http://door/mcp", "timeout": 1500},
            {"name": "plain", "url": "http://other/mcp"},
        ]
    )
    load_mcp_tools_from_config(cfg)
    slow, plain = (call.kwargs for call in http.call_args_list)
    assert slow["request_timeout"] == 1500.0
    assert "request_timeout" not in plain


def test_the_builder_passes_the_servers_timeout(http):
    builder = SystemBuilder(config=JarvisConfig())
    builder._discover_external_mcp(
        {"name": "slow", "url": "http://door/mcp", "timeout": 1500}
    )
    assert http.call_args.kwargs["request_timeout"] == 1500.0
