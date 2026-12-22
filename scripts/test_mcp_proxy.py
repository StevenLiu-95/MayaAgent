#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test MCP proxy against a fake HTTP bridge (stdlib only, no Maya).

Exercises scripts/maya_mcp.py BridgeClient, meta tools, and stdio handshake.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _ok(name: str) -> None:
    print("  OK  {0}".format(name))


TOKEN = "test-token-mcp-proxy"
FAKE_TOOLS = [
    {
        "name": "get_scene_info",
        "description": "Query scene info",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "readonly": True,
    }
]


class _FakeBridge(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _auth_ok(self) -> bool:
        auth = self.headers.get("Authorization") or ""
        return auth == "Bearer {0}".format(TOKEN)

    def _send(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/v1/health":
            self._send(
                200,
                {
                    "ok": True,
                    "service": "maya-agent-bridge",
                    "tool_count": len(FAKE_TOOLS),
                    "maya": "fake",
                },
            )
            return
        if path == "/v1/tools":
            if not self._auth_ok():
                self._send(401, {"ok": False, "error": "unauthorized"})
                return
            self._send(200, {"ok": True, "tools": FAKE_TOOLS})
            return
        if path == "/v1/system-prompt":
            if not self._auth_ok():
                self._send(401, {"ok": False, "error": "unauthorized"})
                return
            self._send(
                200,
                {
                    "ok": True,
                    "prompt": "FAKE_SYSTEM_PROMPT\n\n## 运行环境\n- Maya: fake\n",
                    "source": "build_system_prompt",
                },
            )
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            data = {}
        if not self._auth_ok():
            self._send(401, {"ok": False, "error": "unauthorized"})
            return
        if path == "/v1/tools/call":
            name = data.get("name")
            self._send(
                200,
                {
                    "ok": True,
                    "name": name,
                    "result": json.dumps(
                        {"ok": True, "message": "called {0}".format(name), "data": data.get("arguments")}
                    ),
                },
            )
            return
        if path == "/v1/agent/chat":
            self._send(
                200,
                {
                    "ok": True,
                    "final": "hello from fake agent",
                    "events": [{"type": "done", "content": "hello from fake agent"}],
                },
            )
            return
        if path == "/v1/agent/undo":
            self._send(200, {"ok": True, "message": "undone"})
            return
        self._send(404, {"ok": False, "error": "not found"})


def _start_fake() -> Tuple[HTTPServer, int, threading.Thread]:
    server = HTTPServer(("127.0.0.1", 0), _FakeBridge)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, thread


def test_bridge_client_against_fake() -> None:
    import maya_mcp as mcp_mod

    server, port, _thread = _start_fake()
    original_read = mcp_mod.read_discovery
    try:
        mcp_mod.read_discovery = lambda: {  # type: ignore
            "host": "127.0.0.1",
            "port": port,
            "token": TOKEN,
            "base_url": "http://127.0.0.1:{0}".format(port),
        }
        client = mcp_mod.BridgeClient()
        health = client.health()
        assert health.get("ok") is True
        tools = client.list_tools()
        assert tools and tools[0]["name"] == "get_scene_info"
        called = client.call_tool("get_scene_info", {})
        assert called.get("ok") is True
        assert "get_scene_info" in (called.get("result") or "")

        status_text = mcp_mod._run_meta("mayaagent_status", {})
        assert "maya-agent-bridge" in status_text
        prompt_text = mcp_mod._run_meta("mayaagent_system_prompt", {})
        assert "FAKE_SYSTEM_PROMPT" in prompt_text
        assert "build_system_prompt" in prompt_text
        prompt_live, src = mcp_mod.resolve_system_prompt()
        assert "FAKE_SYSTEM_PROMPT" in prompt_live
        assert src == "build_system_prompt" or src == "maya_bridge"
        chat_text = mcp_mod._run_meta("mayaagent_chat", {"text": "hi"})
        assert "hello from fake agent" in chat_text
        undo_text = mcp_mod._run_meta("mayaagent_undo", {})
        assert "undone" in undo_text
        tool_text = mcp_mod._run_maya_tool("get_scene_info", {"x": 1})
        assert "called get_scene_info" in tool_text or "ok" in tool_text.lower()
    finally:
        mcp_mod.read_discovery = original_read  # type: ignore
        server.shutdown()
        server.server_close()
    _ok("bridge_client_against_fake")


def test_readonly_hint_mapping() -> None:
    import maya_mcp as mcp_mod

    assert mcp_mod.mcp_annotations_payload(True) == {"readOnlyHint": True}
    assert mcp_mod.mcp_annotations_payload(False) == {"readOnlyHint": False}
    assert mcp_mod.read_only_from_bridge_tool({"name": "get_scene_info"}) is False
    assert mcp_mod.read_only_from_bridge_tool({"readonly": True}) is True
    assert mcp_mod.negotiate_protocol_version("2025-03-26") == "2025-03-26"
    assert mcp_mod.negotiate_protocol_version("1999-01-01") == "2024-11-05"

    listed = mcp_mod._tool_dict(
        "get_scene_info",
        "query",
        {"type": "object", "properties": {}},
        readonly=True,
    )
    assert listed["annotations"]["readOnlyHint"] is True
    _ok("readonly_hint_mapping")


def _rpc(proc: subprocess.Popen, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    assert proc.stdin is not None and proc.stdout is not None
    line = json.dumps(payload, ensure_ascii=False) + "\n"
    proc.stdin.write(line.encode("utf-8"))
    proc.stdin.flush()
    if "id" not in payload:
        return None
    raw = proc.stdout.readline()
    assert raw, "MCP proxy closed stdout"
    data = json.loads(raw.decode("utf-8"))
    assert isinstance(data, dict)
    return data


def test_stdio_handshake_against_fake() -> None:
    import os

    server, port, _thread = _start_fake()
    env = os.environ.copy()
    # Point discovery at a temp bridge.json via APPDATA / XDG.
    import tempfile

    tmp = tempfile.mkdtemp(prefix="mayaagent_mcp_")
    disc_dir = Path(tmp) / "MayaAgent"
    disc_dir.mkdir(parents=True, exist_ok=True)
    (disc_dir / "bridge.json").write_text(
        json.dumps(
            {
                "host": "127.0.0.1",
                "port": port,
                "token": TOKEN,
                "base_url": "http://127.0.0.1:{0}".format(port),
            }
        ),
        encoding="utf-8",
    )
    if os.name == "nt":
        env["APPDATA"] = tmp
    else:
        env["XDG_CONFIG_HOME"] = tmp
    proc = subprocess.Popen(
        [sys.executable, str(SCRIPTS / "maya_mcp.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    try:
        init = _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            },
        )
        assert init and init.get("result", {}).get("protocolVersion") == "2025-03-26"
        assert "FAKE_SYSTEM_PROMPT" in str(init.get("result", {}).get("instructions") or "")
        _rpc(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        listed = _rpc(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = [t.get("name") for t in (listed or {}).get("result", {}).get("tools") or []]
        assert "mayaagent_status" in names
        assert "get_scene_info" in names
        assert "mayaagent_chat" not in names
        called = _rpc(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "get_scene_info", "arguments": {}},
            },
        )
        text = ""
        content = ((called or {}).get("result") or {}).get("content") or []
        if content:
            text = str(content[0].get("text") or "")
        assert "called get_scene_info" in text
    finally:
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        proc.kill()
        proc.wait(timeout=5)
        server.shutdown()
        server.server_close()
    _ok("stdio_handshake_against_fake")


def main() -> None:
    print("test_mcp_proxy")
    test_readonly_hint_mapping()
    test_bridge_client_against_fake()
    test_stdio_handshake_against_fake()
    print("all passed")


if __name__ == "__main__":
    main()
