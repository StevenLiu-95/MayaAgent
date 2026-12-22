"""HTTP protocol helpers for the Maya MCP service."""

from __future__ import annotations

import json
import secrets
from typing import Any, Dict, List, Optional, Tuple

API_PREFIX = "/v1"


def new_token() -> str:
    return secrets.token_urlsafe(32)


def parse_bearer(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2:
        return None
    scheme, value = parts[0].lower(), parts[1].strip()
    if scheme != "bearer" or not value:
        return None
    return value


def authorize(headers: Dict[str, str], expected_token: str) -> Tuple[bool, str]:
    """Return (ok, error_message). health may skip auth; others require token."""
    if not expected_token:
        return False, "bridge token not configured"
    # Header keys may be mixed-case depending on client
    auth = ""
    for key, val in headers.items():
        if key.lower() == "authorization":
            auth = val
            break
    token = parse_bearer(auth)
    if not token:
        return False, "missing or invalid Authorization Bearer token"
    if not secrets.compare_digest(token, expected_token):
        return False, "invalid token"
    return True, ""


def json_bytes(payload: Any, *, status: int = 200) -> Tuple[int, bytes, str]:
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    return status, body, "application/json; charset=utf-8"


def error_body(message: str, *, status: int = 400, code: str = "") -> Tuple[int, bytes, str]:
    payload: Dict[str, Any] = {"ok": False, "error": message}
    if code:
        payload["code"] = code
    return json_bytes(payload, status=status)


def normalize_path(path: str) -> str:
    raw = (path or "/").split("?", 1)[0]
    if not raw.startswith("/"):
        raw = "/" + raw
    # Collapse trailing slash except root
    if len(raw) > 1 and raw.endswith("/"):
        raw = raw.rstrip("/")
    return raw


def match_route(method: str, path: str) -> Optional[str]:
    """
    Map method+path to a route id, or None if unknown.
    Route ids: health, tools, tools_call, agent_chat, agent_undo, mcp_config,
    system_prompt
    """
    m = (method or "GET").upper()
    p = normalize_path(path)
    if p == f"{API_PREFIX}/health" and m == "GET":
        return "health"
    if p == f"{API_PREFIX}/tools" and m == "GET":
        return "tools"
    if p == f"{API_PREFIX}/tools/call" and m == "POST":
        return "tools_call"
    if p == f"{API_PREFIX}/agent/chat" and m == "POST":
        return "agent_chat"
    if p == f"{API_PREFIX}/agent/undo" and m == "POST":
        return "agent_undo"
    if p == f"{API_PREFIX}/mcp-config" and m == "GET":
        return "mcp_config"
    if p == f"{API_PREFIX}/system-prompt" and m == "GET":
        return "system_prompt"
    return None


def tool_spec_to_bridge_dict(spec: Any) -> Dict[str, Any]:
    """One tool for ``GET /v1/tools``. ``readonly`` maps to MCP ``readOnlyHint``."""
    params = getattr(spec, "parameters", None) or {"type": "object", "properties": {}}
    return {
        "name": getattr(spec, "name", "") or "",
        "description": getattr(spec, "description", "") or "",
        "parameters": params,
        "readonly": bool(getattr(spec, "readonly", False)),
    }


def tool_specs_to_openai_dicts(specs: List[Any]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for spec in specs:
        if hasattr(spec, "to_openai"):
            out.append(spec.to_openai())
        elif isinstance(spec, dict):
            out.append(spec)
    return out


def _load_maya_discover():
    import importlib.util

    from maya_agent.utils.paths import project_root

    path = project_root() / "scripts" / "maya_discover.py"
    spec = importlib.util.spec_from_file_location("maya_agent_maya_discover", path)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def find_mayapy_for_mcp() -> Optional[str]:
    """Absolute mayapy path. Prefer the Maya that is running this process."""
    import sys
    from pathlib import Path

    exe = Path(sys.executable)
    for name in ("mayapy.exe", "mayapy"):
        cand = exe.parent / name
        if cand.is_file():
            return str(cand.resolve())
    try:
        disc = _load_maya_discover()
    except Exception:
        disc = None
    if disc is None:
        return None
    try:
        beside = disc.find_mayapy_beside_executable()
        if beside is not None and Path(beside).is_file():
            return str(Path(beside).resolve())
    except Exception:
        pass
    found = None
    try:
        for ver in disc.discover_maya_versions(require_mayapy=True):
            path = disc.find_mayapy(ver)
            if path is not None and Path(path).is_file():
                found = str(Path(path).resolve())
    except Exception:
        return found
    return found


def resolve_mcp_launcher(project_root: Optional[str] = None) -> Dict[str, Any]:
    """
    Launcher the IDE should spawn.

    Prefer ``bin/maya_mcp.exe``. Otherwise Maya's mayapy plus the stdlib proxy.
    Never falls back to a bare ``python`` on PATH.
    """
    from pathlib import Path

    from maya_agent.utils.paths import project_root as _project_root

    root = Path(project_root) if project_root else _project_root()
    exe = root / "bin" / "maya_mcp.exe"
    if exe.is_file():
        return {
            "ok": True,
            "kind": "exe",
            "command": str(exe.resolve()),
            "args": [],
        }
    script = root / "scripts" / "maya_mcp.py"
    mayapy = find_mayapy_for_mcp()
    if mayapy and script.is_file():
        return {
            "ok": True,
            "kind": "mayapy",
            "command": mayapy,
            "args": [str(script.resolve())],
        }
    missing = []
    if not exe.is_file():
        missing.append(str(exe))
    if not mayapy:
        missing.append("mayapy")
    if not script.is_file():
        missing.append(str(script))
    return {
        "ok": False,
        "kind": "",
        "command": "",
        "args": [],
        "error": "找不到 MCP 启动器（需要 bin/maya_mcp.exe 或 mayapy + scripts/maya_mcp.py）："
        + ", ".join(missing),
    }


def mcp_server_entry(project_root: Optional[str] = None) -> Dict[str, Any]:
    """stdio server entry: command plus args when the launcher needs the script."""
    launch = resolve_mcp_launcher(project_root)
    if not launch.get("ok"):
        raise RuntimeError(str(launch.get("error") or "MCP launcher not found"))
    entry: Dict[str, Any] = {"command": launch["command"]}
    args = list(launch.get("args") or [])
    if args:
        entry["args"] = args
    return entry


def mcp_config_snippet(
    *,
    project_root: str,
    python_exe: str = "",
) -> Dict[str, Any]:
    """Cursor / Claude style mcp.json fragment. ``python_exe`` is ignored."""
    del python_exe
    return {"mcpServers": {"maya-agent": mcp_server_entry(project_root)}}


def Path_join(*parts: str) -> str:
    from pathlib import Path

    return str(Path(parts[0]).joinpath(*parts[1:]))


def parse_json_body(raw: bytes) -> Tuple[Optional[Dict[str, Any]], str]:
    if not raw:
        return {}, ""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, f"invalid JSON body: {e}"
    if data is None:
        return {}, ""
    if not isinstance(data, dict):
        return None, "JSON body must be an object"
    return data, ""


def is_loopback_host(host: str) -> bool:
    h = (host or "").strip().lower()
    return h in ("127.0.0.1", "localhost", "::1")
