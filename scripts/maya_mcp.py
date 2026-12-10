#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Maya Agent MCP stdio server — proxies Cursor / VS Code / Claude Desktop
to the localhost MCP HTTP service running inside Maya.

Prerequisites:
  1. Start MCP in Maya (menu: Maya Agent → Start MCP)
  2. pip install -r requirements-mcp.txt   (system Python, not mayapy)
  3. Point mcp.json at this script

Discovery file (written by Maya):
  Windows: %APPDATA%/MayaAgent/bridge.json
  macOS/Linux: ~/.config/MayaAgent/bridge.json
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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
    return f"http://{host}:{port}"


# ---------------------------------------------------------------------------
# HTTP client
# ---------------------------------------------------------------------------


class BridgeClient:
    def __init__(self) -> None:
        self._http = None

    def _ensure_httpx(self):
        if self._http is not None:
            return self._http
        try:
            import httpx
        except ImportError as e:
            raise RuntimeError(
                "httpx is required. Run: pip install -r requirements-mcp.txt"
            ) from e
        self._http = httpx
        return httpx

    def _endpoint(self) -> Tuple[str, str]:
        data = read_discovery()
        if not data:
            raise RuntimeError(
                "Maya MCP discovery not found. "
                "In Maya: Maya Agent → Start MCP "
                f"(expected {_user_config_dir() / 'bridge.json'})"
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
        httpx = self._ensure_httpx()
        base, token = self._endpoint()
        url = f"{base.rstrip('/')}{path}"
        headers = {"Accept": "application/json"}
        if auth:
            headers["Authorization"] = f"Bearer {token}"
        try:
            resp = httpx.request(
                method.upper(),
                url,
                headers=headers,
                json=json_body,
                timeout=timeout,
            )
        except httpx.ConnectError as e:
            raise RuntimeError(
                f"Cannot connect to Maya MCP at {base}. "
                "Is Maya running with MCP started?"
            ) from e
        try:
            data = resp.json()
        except Exception:
            data = {"ok": False, "error": resp.text[:500]}
        if resp.status_code == 401:
            raise RuntimeError(
                "Unauthorized — MCP token mismatch. Restart MCP in Maya."
            )
        if resp.status_code >= 400 and isinstance(data, dict) and data.get("error"):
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
        # Long-running multi-round agent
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
        # Compact summary for the IDE model
        summary = {
            "ok": out.get("ok"),
            "final": out.get("final") or out.get("error") or "",
            "events": out.get("events") or [],
        }
        return _text_result(summary)
    if name == "mayaagent_undo":
        return _text_result(CLIENT.agent_undo())
    raise ValueError(f"unknown meta tool: {name}")


def _run_maya_tool(name: str, arguments: Dict[str, Any]) -> str:
    out = CLIENT.call_tool(name, arguments or {})
    # Prefer the ToolResult JSON string if present
    if isinstance(out.get("result"), str) and out.get("result"):
        return out["result"]
    return _text_result(out)


# ---------------------------------------------------------------------------
# MCP server
# ---------------------------------------------------------------------------


def main() -> None:
    try:
        from mcp.server import Server
        from mcp.server.stdio import stdio_server
        from mcp.types import TextContent, Tool, ToolAnnotations
    except ImportError:
        print(
            "ERROR: mcp package not installed.\n"
            "  pip install -r requirements-mcp.txt",
            file=sys.stderr,
        )
        sys.exit(1)

    import anyio

    server = Server("maya-agent")

    def _as_mcp_tool(
        name: str,
        description: str,
        parameters: Dict[str, Any],
        *,
        readonly: bool,
    ) -> Tool:
        return Tool(
            name=name,
            description=description,
            inputSchema=parameters or {"type": "object", "properties": {}},
            annotations=ToolAnnotations(**mcp_annotations_payload(readonly)),
        )

    @server.list_tools()
    async def list_tools() -> List[Tool]:
        tools: List[Tool] = []
        for meta in _listed_meta_tools():
            tools.append(
                _as_mcp_tool(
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
                    _as_mcp_tool(
                        name,
                        str(item.get("description") or name),
                        item.get("parameters") or {"type": "object", "properties": {}},
                        readonly=read_only_from_bridge_tool(item),
                    )
                )
        except Exception as e:
            # Still expose meta tools so the user can call mayaagent_status
            tools.append(
                _as_mcp_tool(
                    "mayaagent_bridge_error",
                    f"MCP unreachable: {e}",
                    {
                        "type": "object",
                        "properties": {},
                        "additionalProperties": False,
                    },
                    readonly=True,
                )
            )
        return tools

    @server.call_tool()
    async def call_tool(name: str, arguments: dict) -> List[TextContent]:
        args = arguments or {}

        def _dispatch() -> str:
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

        try:
            text = await anyio.to_thread.run_sync(_dispatch)
        except Exception as e:
            text = json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
        return [TextContent(type="text", text=text)]

    async def _amain() -> None:
        # Same rules as Maya panel: live build_system_prompt, else local md.
        instructions, src = resolve_system_prompt()
        header = (
            "MayaAgent MCP — follow these rules when controlling Maya "
            f"(source={src}). They match the Maya panel system prompt.\n\n"
        )
        init = server.create_initialization_options()
        init = init.model_copy(update={"instructions": header + instructions})
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, init)

    anyio.run(_amain)


if __name__ == "__main__":
    main()
