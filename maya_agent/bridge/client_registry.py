"""Detect local AI clients and merge a maya-agent MCP entry into their config."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from maya_agent.bridge.protocol import mcp_server_entry, resolve_mcp_launcher

_DSH_BEGIN = "# maya-agent-mcp begin"
_DSH_END = "# maya-agent-mcp end"
_CODEX_HEADER = "[mcp_servers.maya-agent]"
_CODEX_HEADER_QUOTED = '[mcp_servers."maya-agent"]'


def _home() -> Path:
    return Path.home()


def _appdata() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", _home() / "AppData" / "Roaming"))
    return Path(os.environ.get("XDG_CONFIG_HOME", _home() / ".config"))


def _localappdata() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", _home() / "AppData" / "Local"))
    return _home() / ".local" / "share"


def client_targets(
    *,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Known client config locations. ``installed`` is filled by detect_clients."""
    home = home or _home()
    appdata = appdata or _appdata()
    localappdata = localappdata or _localappdata()
    return [
        {
            "id": "cursor",
            "label": "Cursor",
            "format": "json_mcpServers",
            "path": home / ".cursor" / "mcp.json",
            "markers": [
                home / ".cursor",
                localappdata / "Programs" / "cursor" / "Cursor.exe",
                localappdata / "Programs" / "Cursor" / "Cursor.exe",
            ],
        },
        {
            "id": "vscode",
            "label": "VS Code",
            "format": "json_vscode",
            "path": appdata / "Code" / "User" / "mcp.json",
            "markers": [
                appdata / "Code",
                localappdata / "Programs" / "Microsoft VS Code" / "Code.exe",
            ],
        },
        {
            "id": "claude",
            "label": "Claude Desktop",
            "format": "json_mcpServers",
            "path": appdata / "Claude" / "claude_desktop_config.json",
            "markers": [
                appdata / "Claude",
                localappdata / "AnthropicClaude" / "claude.exe",
            ],
        },
        {
            "id": "codex",
            "label": "Codex",
            "format": "toml_codex",
            "path": home / ".codex" / "config.toml",
            "markers": [home / ".codex"],
        },
        {
            "id": "dsh",
            "label": "DSH",
            "format": "yaml_dsh",
            "path": home / ".dsh" / "cordis.patch.yml",
            "markers": [home / ".dsh"],
        },
    ]


def detect_clients(
    *,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    for item in client_targets(home=home, appdata=appdata, localappdata=localappdata):
        installed = any(Path(marker).exists() for marker in item["markers"])
        row = dict(item)
        row["installed"] = installed
        row["path"] = str(item["path"])
        found.append(row)
    return found


def _backup(path: Path) -> None:
    if not path.is_file():
        return
    bak = path.with_name(path.name + ".mayaagent.bak")
    shutil.copy2(path, bak)


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".mayaagent.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(str(tmp), str(path))


def _load_json_object(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("JSON root must be an object")
    return data


def _json_entry(fmt: str, server: Dict[str, Any]) -> Dict[str, Any]:
    entry = dict(server)
    if fmt == "json_vscode":
        entry = {"type": "stdio", **entry}
    return entry


def _merge_json(path: Path, fmt: str, server: Dict[str, Any]) -> None:
    data = _load_json_object(path)
    if fmt == "json_vscode":
        key = "servers" if "servers" in data or "mcpServers" not in data else "mcpServers"
    else:
        key = "mcpServers"
    bucket = data.get(key)
    if bucket is None:
        bucket = {}
        data[key] = bucket
    if not isinstance(bucket, dict):
        raise ValueError("{0} must be an object".format(key))
    bucket["maya-agent"] = _json_entry(fmt, server)
    _backup(path)
    _write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _toml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _codex_block(server: Dict[str, Any]) -> str:
    lines = [_CODEX_HEADER, "command = {0}".format(_toml_quote(str(server.get("command") or "")))]
    args = server.get("args") or []
    if args:
        rendered = ", ".join(_toml_quote(str(a)) for a in args)
        lines.append("args = [{0}]".format(rendered))
    return "\n".join(lines) + "\n"


def _merge_codex(path: Path, server: Dict[str, Any]) -> None:
    block = _codex_block(server)
    if not path.is_file():
        _write_text(path, block)
        return
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    start = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped in (_CODEX_HEADER, _CODEX_HEADER_QUOTED):
            start = i
            break
    if start is None:
        _backup(path)
        prefix = text if text.endswith("\n") or not text else text + "\n"
        if prefix and not prefix.endswith("\n\n"):
            prefix += "\n"
        _write_text(path, prefix + block)
        return
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].lstrip().startswith("["):
            end = j
            break
    _backup(path)
    new_lines = lines[:start] + [block if block.endswith("\n") else block + "\n"] + lines[end:]
    _write_text(path, "".join(new_lines))


def _yaml_quote(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def dsh_snippet(server: Dict[str, Any]) -> str:
    args = server.get("args") or []
    arg_lines = ""
    if args:
        rendered = ", ".join(_yaml_quote(str(a)) for a in args)
        arg_lines = "        args: [{0}]\n".format(rendered)
    return (
        "{0}\n"
        "- insert:\n"
        "    - id: mcp-maya-agent\n"
        "      name: '@deepseek-ai/dsh-mcp-client'\n"
        "      config:\n"
        "        serverName: maya-agent\n"
        "        transport: stdio\n"
        "        command: {1}\n"
        "{2}"
        "{3}\n"
    ).format(_DSH_BEGIN, _yaml_quote(str(server.get("command") or "")), arg_lines, _DSH_END)


def _merge_dsh(path: Path, server: Dict[str, Any]) -> Optional[str]:
    """Write the marked block. Return a paste snippet when the file is unsafe to edit."""
    snippet = dsh_snippet(server)
    if not path.is_file():
        _write_text(path, snippet)
        return None
    text = path.read_text(encoding="utf-8")
    if _DSH_BEGIN in text and _DSH_END in text:
        start = text.index(_DSH_BEGIN)
        end = text.index(_DSH_END, start) + len(_DSH_END)
        if end < len(text) and text[end] == "\n":
            end += 1
        _backup(path)
        _write_text(path, text[:start] + snippet + text[end:])
        return None
    if "id: mcp-maya-agent" in text or "serverName: maya-agent" in text:
        return snippet
    _backup(path)
    prefix = text if text.endswith("\n") or not text else text + "\n"
    if prefix and not prefix.endswith("\n"):
        prefix += "\n"
    _write_text(path, prefix + snippet)
    return None


def preview_registration(
    *,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
) -> Dict[str, Any]:
    launch = resolve_mcp_launcher()
    clients = detect_clients(home=home, appdata=appdata, localappdata=localappdata)
    return {
        "ok": bool(launch.get("ok")),
        "launcher": launch,
        "clients": clients,
        "paths": [c["path"] for c in clients if c.get("installed")],
    }


def register_clients(
    *,
    home: Optional[Path] = None,
    appdata: Optional[Path] = None,
    localappdata: Optional[Path] = None,
    project_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Merge maya-agent into every detected client. Does not ask for confirmation."""
    launch = resolve_mcp_launcher(project_root)
    if not launch.get("ok"):
        return {"ok": False, "error": launch.get("error") or "launcher missing", "results": []}
    server = mcp_server_entry(project_root)
    results: List[Dict[str, Any]] = []
    for client in detect_clients(home=home, appdata=appdata, localappdata=localappdata):
        row: Dict[str, Any] = {
            "id": client["id"],
            "label": client["label"],
            "path": client["path"],
            "status": "not_installed",
        }
        if not client.get("installed"):
            results.append(row)
            continue
        path = Path(client["path"])
        try:
            fmt = client["format"]
            if fmt in ("json_mcpServers", "json_vscode"):
                _merge_json(path, fmt, server)
                row["status"] = "written"
            elif fmt == "toml_codex":
                _merge_codex(path, server)
                row["status"] = "written"
            elif fmt == "yaml_dsh":
                snippet = _merge_dsh(path, server)
                if snippet:
                    row["status"] = "paste_required"
                    row["snippet"] = snippet
                else:
                    row["status"] = "written"
            else:
                row["status"] = "parse_failed"
                row["error"] = "unknown format"
        except Exception as e:
            row["status"] = "parse_failed"
            row["error"] = str(e)
        results.append(row)
    wrote = any(r.get("status") == "written" for r in results)
    return {
        "ok": wrote or not any(r.get("status") == "parse_failed" for r in results),
        "launcher": launch,
        "results": results,
    }


def format_registration_report(payload: Dict[str, Any]) -> str:
    lines: List[str] = []
    if payload.get("error"):
        lines.append(str(payload["error"]))
    for row in payload.get("results") or []:
        status = row.get("status")
        label = row.get("label") or row.get("id")
        if status == "written":
            lines.append("{0}: 已写入 {1}".format(label, row.get("path")))
        elif status == "not_installed":
            lines.append("{0}: 未安装".format(label))
        elif status == "paste_required":
            lines.append("{0}: 需手动粘贴（配置文件未改写）".format(label))
        else:
            lines.append("{0}: 解析失败 {1}".format(label, row.get("error") or ""))
    if any(r.get("status") == "written" for r in payload.get("results") or []):
        lines.append("请在对应客户端重载 MCP 或重启一次。")
    return "\n".join(lines) if lines else "没有可登记的客户端。"
