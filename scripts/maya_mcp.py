#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Maya Agent MCP stdio server — proxies Cursor / VS Code / Claude Desktop / Codex / DSH
to the localhost HTTP service running inside Maya.

Stdlib only. Launch with bin/maya_mcp.exe, or with Maya's mayapy:

  mayapy scripts/maya_mcp.py

Prerequisites:
  1. Start MCP in Maya (menu: Maya Agent → Start MCP)
  2. Point the client at the launcher (no system Python, no pip packages)

Discovery file (written by Maya):
  Windows: %APPDATA%/MayaAgent/bridge.json
  macOS/Linux: ~/.config/MayaAgent/bridge.json
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Protocol versions this proxy implements. Echo the client's version when known.
_SUPPORTED_PROTOCOL_VERSIONS = (
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
)
_FALLBACK_PROTOCOL_VERSION = "2024-11-05"

# ---------------------------------------------------------------------------
# Discovery (stdlib only — mirrors maya_agent.bridge.discovery without importing Maya)
# ---------------------------------------------------------------------------


def _user_config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "MayaAgent"


def read_discovery() -> Optional[Dict[str, Any]]:
    path = _user_config_dir() / "bridge.json"
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, OSError):
        return None


def discovery_base_url(data: Dict[str, Any]) -> str:
    url = str(data.get("base_url") or "").strip().rstrip("/")
    if url:
        return url
    host = str(data.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    port = int(data.get("port") or 0)
    if not port:
        return ""
    return "http://{0}:{1}".format(host, port)


# ---------------------------------------------------------------------------
# HTTP client (urllib)
# ---------------------------------------------------------------------------


class BridgeClient:
    def _endpoint(self) -> Tuple[str, str]:
        data = read_discovery()
        if not data:
            raise RuntimeError(
                "Maya MCP discovery not found. "
                "In Maya: Maya Agent → Start MCP "
                "(expected {0})".format(_user_config_dir() / "bridge.json")
            )
        base = discovery_base_url(data)
        token = str(data.get("token") or "")
        if not base or not token:
            raise RuntimeError("bridge.json is incomplete (need base_url/port and token)")
        return base, token

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        auth: bool = True,
        timeout: float = 120.0,
    ) -> Dict[str, Any]:
        base, token = self._endpoint()
        url = "{0}{1}".format(base.rstrip("/"), path)
        headers = {"Accept": "application/json"}
        payload = None
        if json_body is not None:
            payload = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if auth:
            headers["Authorization"] = "Bearer {0}".format(token)
        req = urllib.request.Request(
            url,
            data=payload,
            headers=headers,
            method=method.upper(),
        )
        status = 0
        raw = b""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                raw = resp.read()
        except urllib.error.HTTPError as e:
            status = int(e.code or 0)
            try:
                raw = e.read()
            except Exception:
                raw = b""
        except urllib.error.URLError as e:
            raise RuntimeError(
                "Cannot connect to Maya MCP at {0}. "
                "Is Maya running with MCP started?".format(base)
            ) from e
        text = raw.decode("utf-8", errors="replace") if raw else ""
        try:
            data = json.loads(text) if text else {}
        except Exception:
            data = {"ok": False, "error": text[:500]}
        if status == 401:
            raise RuntimeError(
                "Unauthorized — MCP token mismatch. Restart MCP in Maya."
            )
        if status >= 400 and isinstance(data, dict) and data.get("error"):
            raise RuntimeError(str(data["error"]))
        if not isinstance(data, dict):
            return {"ok": False, "error": "invalid response", "raw": data}
        return data

    def health(self) -> Dict[str, Any]:
        return self.request("GET", "/v1/health", auth=False, timeout=10.0)

    def list_tools(self) -> List[Dict[str, Any]]:
        data = self.request("GET", "/v1/tools", timeout=30.0)
        tools = data.get("tools") or []
        return tools if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self.request(
            "POST",
            "/v1/tools/call",
            json_body={"name": name, "arguments": arguments or {}},
            timeout=300.0,
        )

    def agent_chat(
        self,
        text: str,
        images: Optional[List[Dict[str, Any]]] = None,
        mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {"text": text, "stream": False}
        if images:
            body["images"] = images
        if mode:
            body["mode"] = mode
        return self.request("POST", "/v1/agent/chat", json_body=body, timeout=1800.0)

    def agent_undo(self) -> Dict[str, Any]:
        return self.request("POST", "/v1/agent/undo", json_body={}, timeout=60.0)

    def system_prompt(self) -> Dict[str, Any]:
        return self.request("GET", "/v1/system-prompt", timeout=30.0)


CLIENT = BridgeClient()


def mcp_annotations_payload(readonly: bool) -> Dict[str, bool]:
    """MCP ToolAnnotations fragment. Omitted hints default to writable."""
    return {"readOnlyHint": bool(readonly)}


def read_only_from_bridge_tool(item: Dict[str, Any]) -> bool:
    """``GET /v1/tools`` sets ``readonly``. A missing field stays writable."""
    return bool(item.get("readonly"))


# Temporary MCP switch. False hides mayaagent_chat and rejects calls.
# Panel chat and POST /v1/agent/chat stay available. Set True to restore.
MAYAAGENT_CHAT_ENABLED = False


META_TOOLS = [
    {
        "name": "mayaagent_status",
        "description": (
            "Check whether the Maya Agent MCP service is running. "
            "Returns Maya version, tool count, and service URL."
        ),
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "readonly": True,
    },
    {
        "name": "mayaagent_system_prompt",
        "description": (
            "Return the current MayaAgent system prompt (same text as the Maya panel). "
            "Use when you need to refresh rules after MCP reconnect, or verify "
            "resources/prompts/system_zh.md content."
        ),
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "readonly": True,
    },
    {
        "name": "mayaagent_chat",
        "description": (
            "Run the full MayaAgent conversation loop inside Maya "
            "(same tools + LLM + undo as the Maya panel). "
            "Prefer this for multi-step Maya tasks; for a single tool call, "
            "invoke that Maya tool directly."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "User instruction for MayaAgent",
                },
                "images": {
                    "type": "array",
                    "description": "Optional images as {mime, data_b64, name}",
                    "items": {"type": "object"},
                },
                "mode": {
                    "type": "string",
                    "description": (
                        "Agent mode: agent (default, full tools), ask (read-only), "
                        "plan (planning), or plan_executing (after user approved a plan)"
                    ),
                    "enum": ["agent", "ask", "plan", "plan_executing"],
                },
            },
            "required": ["text"],
            "additionalProperties": False,
        },
        "readonly": False,
    },
    {
        "name": "mayaagent_undo",
        "description": "Undo the last MayaAgent turn (panel or mayaagent_chat) in Maya.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        "readonly": False,
    },
]


def _listed_meta_tools() -> List[Dict[str, Any]]:
    if MAYAAGENT_CHAT_ENABLED:
        return META_TOOLS
    return [m for m in META_TOOLS if m.get("name") != "mayaagent_chat"]


def _project_root() -> Path:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        if exe.parent.name.lower() == "bin":
            return exe.parent.parent
        return exe.parent
    return Path(__file__).resolve().parents[1]


def _local_prompt_fallback() -> str:
    """Read resources/prompts/system_zh.md when Maya bridge is offline."""
    path = _project_root() / "resources" / "prompts" / "system_zh.md"
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8")
    except OSError:
        pass
    return (
        "你是 Maya Agent，面向 Autodesk Maya 游戏管线的 AI 助手。"
        "（无法加载 system_zh.md；请先在 Maya 中启动 MCP。）"
    )


def resolve_system_prompt() -> Tuple[str, str]:
    """
    Return (prompt_text, source).
    Prefer live Maya ``build_system_prompt`` via HTTP; fall back to local md.
    """
    try:
        data = CLIENT.system_prompt()
        text = str(data.get("prompt") or "").strip()
        if text:
            return text, str(data.get("source") or "maya_bridge")
    except Exception:
        pass
    return _local_prompt_fallback(), "local_system_zh.md"


def _text_result(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def _run_meta(name: str, arguments: Dict[str, Any]) -> str:
    if name == "mayaagent_status":
        return _text_result(CLIENT.health())
    if name == "mayaagent_system_prompt":
        text, source = resolve_system_prompt()
        return _text_result({"ok": True, "prompt": text, "source": source})
    if name == "mayaagent_chat":
        text = str((arguments or {}).get("text") or "")
        images = (arguments or {}).get("images")
        if images is not None and not isinstance(images, list):
            images = None
        mode = (arguments or {}).get("mode")
        mode_s = str(mode).strip() if mode else None
        out = CLIENT.agent_chat(text, images=images, mode=mode_s or None)
        summary = {
            "ok": out.get("ok"),
            "final": out.get("final") or out.get("error") or "",
            "events": out.get("events") or [],
        }
        return _text_result(summary)
    if name == "mayaagent_undo":
        return _text_result(CLIENT.agent_undo())
    raise ValueError("unknown meta tool: {0}".format(name))


def _run_maya_tool(name: str, arguments: Dict[str, Any]) -> str:
    out = CLIENT.call_tool(name, arguments or {})
    if isinstance(out.get("result"), str) and out.get("result"):
        return out["result"]
    return _text_result(out)


def _tool_dict(
    name: str,
    description: str,
    parameters: Dict[str, Any],
    *,
    readonly: bool,
) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": parameters or {"type": "object", "properties": {}},
        "annotations": mcp_annotations_payload(readonly),
    }


def list_mcp_tools() -> List[Dict[str, Any]]:
    tools: List[Dict[str, Any]] = []
    for meta in _listed_meta_tools():
        tools.append(
            _tool_dict(
                meta["name"],
                meta["description"],
                meta["parameters"],
                readonly=bool(meta.get("readonly")),
            )
        )
    try:
        for item in CLIENT.list_tools():
            name = str(item.get("name") or "").strip()
            if not name or name.startswith("mayaagent_"):
                continue
            tools.append(
                _tool_dict(
                    name,
                    str(item.get("description") or name),
                    item.get("parameters") or {"type": "object", "properties": {}},
                    readonly=read_only_from_bridge_tool(item),
                )
            )
    except Exception as e:
        tools.append(
            _tool_dict(
                "mayaagent_bridge_error",
                "MCP unreachable: {0}".format(e),
                {
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
                readonly=True,
            )
        )
    return tools


def dispatch_tool(name: str, arguments: Optional[Dict[str, Any]]) -> str:
    args = arguments or {}
    if name == "mayaagent_chat" and not MAYAAGENT_CHAT_ENABLED:
        return _text_result(
            {
                "ok": False,
                "error": (
                    "mayaagent_chat 已临时禁用。"
                    "请直接调用具体的 Maya 工具完成任务。"
                ),
            }
        )
    if name == "mayaagent_bridge_error":
        return _text_result(CLIENT.health())
    if name in {m["name"] for m in META_TOOLS}:
        return _run_meta(name, args)
    return _run_maya_tool(name, args)


def negotiate_protocol_version(requested: Optional[str]) -> str:
    version = str(requested or "").strip()
    if version in _SUPPORTED_PROTOCOL_VERSIONS:
        return version
    return _FALLBACK_PROTOCOL_VERSION


def _server_version() -> str:
    path = _project_root() / "VERSION"
    try:
        text = path.read_text(encoding="utf-8").strip().splitlines()[0].strip()
        if text:
            return text
    except (OSError, IndexError):
        pass
    return "0.0.0"


def initialize_result(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    params = params or {}
    instructions, src = resolve_system_prompt()
    header = (
        "MayaAgent MCP — follow these rules when controlling Maya "
        "(source={0}). They match the Maya panel system prompt.\n\n"
    ).format(src)
    return {
        "protocolVersion": negotiate_protocol_version(params.get("protocolVersion")),
        "capabilities": {"tools": {}},
        "serverInfo": {"name": "maya-agent", "version": _server_version()},
        "instructions": header + instructions,
    }


# ---------------------------------------------------------------------------
# MCP stdio (newline-delimited JSON-RPC; also accept Content-Length frames)
# ---------------------------------------------------------------------------


def _log(message: str) -> None:
    try:
        sys.stderr.write(message + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _read_message() -> Optional[Dict[str, Any]]:
    """Read one JSON-RPC message. Return None on EOF."""
    stdin = sys.stdin.buffer
    while True:
        line = stdin.readline()
        if not line:
            return None
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            try:
                length = int(stripped.split(b":", 1)[1].strip())
            except ValueError:
                _log("invalid Content-Length")
                continue
            while True:
                header = stdin.readline()
                if not header or header in (b"\r\n", b"\n"):
                    break
            body = stdin.read(length) if length > 0 else b""
            if not body:
                return None
            try:
                data = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                _log("invalid JSON body: {0}".format(e))
                continue
            return data if isinstance(data, dict) else None
        try:
            data = json.loads(stripped.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            _log("invalid JSON line: {0}".format(e))
            continue
        if isinstance(data, dict):
            return data
        _log("JSON-RPC message must be an object")


def _write_message(payload: Dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    sys.stdout.buffer.write(raw + b"\n")
    sys.stdout.buffer.flush()


def _rpc_result(msg_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": code, "message": message},
    }


def handle_rpc(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return a response dict, or None for notifications."""
    method = str(message.get("method") or "")
    msg_id = message.get("id", None)
    is_notification = "id" not in message
    params = message.get("params") if isinstance(message.get("params"), dict) else {}

    if method == "notifications/initialized" or method.startswith("notifications/"):
        return None
    if is_notification:
        return None

    if method == "initialize":
        return _rpc_result(msg_id, initialize_result(params))
    if method == "ping":
        return _rpc_result(msg_id, {})
    if method == "tools/list":
        return _rpc_result(msg_id, {"tools": list_mcp_tools()})
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments")
        if not isinstance(arguments, dict):
            arguments = {}
        try:
            text = dispatch_tool(name, arguments)
        except Exception as e:
            text = json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
        return _rpc_result(
            msg_id,
            {"content": [{"type": "text", "text": text}], "isError": False},
        )
    return _rpc_error(msg_id, -32601, "Method not found: {0}".format(method))


def main() -> None:
    while True:
        message = _read_message()
        if message is None:
            return
        try:
            reply = handle_rpc(message)
        except Exception as e:
            if "id" not in message:
                _log("notification handler failed: {0}".format(e))
                continue
            reply = _rpc_error(message.get("id"), -32603, str(e))
        if reply is not None:
            _write_message(reply)


if __name__ == "__main__":
    main()
