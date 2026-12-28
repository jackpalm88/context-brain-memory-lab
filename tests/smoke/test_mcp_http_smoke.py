"""MCP-HTTP-1 smoke tests — import and ASGI app build smoke.

Gate: MCP-HTTP-1
Scope: tests/smoke/test_mcp_http_smoke.py

What is tested (pure import/build smoke, no live DB, no live server):
  S1 — memory_lab.mcp.http_config imports cleanly
  S2 — memory_lab.mcp.http_auth imports cleanly; key classes/functions present
  S3 — memory_lab.mcp.http_server imports cleanly in dev/none-auth mode
  S4 — build_asgi_app() returns a wrapping MCPBearerAuthMiddleware instance
  S5 — HTTP lists exactly the tools in the capability manifest
  S6 — stdio exposes the same tools and remains independent of HTTP

No live HTTP. No ephemeral DB. No external network.
pytest.mark.smoke.
"""
from __future__ import annotations

import asyncio
import importlib
import os
from unittest.mock import patch

import pytest

pytestmark = [pytest.mark.smoke]

_DEV_ENV = {
    "MEMORY_LAB_ENV": "development",
    "MEMORY_LAB_HTTP_MCP_AUTH": "none",
    "MEMORY_LAB_MCP_HTTP_HOST": "127.0.0.1",
    "MEMORY_LAB_MCP_HTTP_PORT": "8765",
}


# ─── S1: http_config imports cleanly ─────────────────────────────────────────


def test_s1_http_config_imports():
    import memory_lab.mcp.http_config as cfg  # noqa: F401

    assert hasattr(cfg, "get_mcp_http_host")
    assert hasattr(cfg, "get_mcp_http_port")
    assert hasattr(cfg, "get_mcp_http_auth_mode")
    assert hasattr(cfg, "get_mcp_http_default_workspace_id")


# ─── S2: http_auth imports cleanly ───────────────────────────────────────────


def test_s2_http_auth_imports():
    import memory_lab.mcp.http_auth as ha  # noqa: F401

    assert hasattr(ha, "MCPBearerAuthMiddleware")
    assert hasattr(ha, "_parse_bearer")
    assert hasattr(ha, "_inject_workspace")
    assert hasattr(ha, "_resolve_workspace_api_key")


# ─── S3: http_server imports cleanly in dev mode ────────────────────────────


def test_s3_http_server_imports_dev_mode():
    with patch.dict(os.environ, _DEV_ENV, clear=False):
        import memory_lab.mcp.http_server as hs
        importlib.reload(hs)
        assert hasattr(hs, "_server")
        assert hasattr(hs, "app")
        assert hasattr(hs, "build_asgi_app")


# ─── S4: build_asgi_app returns MCPBearerAuthMiddleware ──────────────────────


def test_s4_build_asgi_app_returns_middleware():
    from memory_lab.mcp.http_auth import MCPBearerAuthMiddleware

    with patch.dict(os.environ, _DEV_ENV, clear=False):
        import memory_lab.mcp.http_server as hs
        importlib.reload(hs)
        built = hs.build_asgi_app()
        assert isinstance(built, MCPBearerAuthMiddleware)
        assert built.auth_mode == "none"


def test_s5_http_server_tools(manifest_tool_names):
    with patch.dict(os.environ, _DEV_ENV, clear=False):
        import memory_lab.mcp.http_server as hs
        importlib.reload(hs)
        tools = asyncio.run(hs._server.list_tools())
        assert sorted(t.name for t in tools) == sorted(manifest_tool_names)


def test_s6_stdio_server_unchanged(manifest_tool_names):
    import memory_lab.mcp.server as stdio_server
    importlib.reload(stdio_server)

    tools = asyncio.run(stdio_server.server.list_tools())
    assert sorted(t.name for t in tools) == sorted(manifest_tool_names)
    # server.py must not import http_server — transport isolation
    import inspect
    src = inspect.getsource(stdio_server)
    assert "http_server" not in src
    assert "streamable_http_app" not in src


def test_stdio_and_http_publish_identical_tool_contracts():
    from memory_lab.mcp.server import server

    with patch.dict(os.environ, _DEV_ENV, clear=False):
        import memory_lab.mcp.http_server as hs

        http = asyncio.run(hs._server.list_tools())
        stdio = asyncio.run(server.list_tools())
        assert {t.name: t.model_dump() for t in http} == {
            t.name: t.model_dump() for t in stdio
        }
