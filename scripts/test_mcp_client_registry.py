#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Merge-only MCP client registration against a temporary home."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ok(name: str) -> None:
    print("  OK  {0}".format(name))


def test_merge_preserves_other_servers() -> None:
    from maya_agent.bridge.client_registry import register_clients
    from maya_agent.bridge.protocol import resolve_mcp_launcher

    launch = resolve_mcp_launcher(str(ROOT))
    assert launch.get("ok"), launch.get("error")

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        appdata = Path(tmp) / "appdata"
        local = Path(tmp) / "local"
        cursor_dir = home / ".cursor"
        cursor_dir.mkdir(parents=True)
        cursor_cfg = cursor_dir / "mcp.json"
        cursor_cfg.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "other": {"command": "other-server", "args": ["--keep"]},
                    }
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        vscode_dir = appdata / "Code" / "User"
        vscode_dir.mkdir(parents=True)
        (vscode_dir / "mcp.json").write_text(
            json.dumps({"servers": {"keep-me": {"type": "stdio", "command": "keep"}}}),
            encoding="utf-8",
        )
        claude_dir = appdata / "Claude"
        claude_dir.mkdir(parents=True)
        (claude_dir / "claude_desktop_config.json").write_text(
            json.dumps({"mcpServers": {"claude-other": {"command": "x"}}}),
            encoding="utf-8",
        )
        codex_dir = home / ".codex"
        codex_dir.mkdir(parents=True)
        (codex_dir / "config.toml").write_text(
            'model = "gpt"\n\n[mcp_servers.keep]\ncommand = "keep"\n',
            encoding="utf-8",
        )
        dsh_dir = home / ".dsh"
        dsh_dir.mkdir(parents=True)
        (dsh_dir / "cordis.patch.yml").write_text(
            "- insert:\n    - id: mcp-github\n      name: github\n",
            encoding="utf-8",
        )

        first = register_clients(
            home=home,
            appdata=appdata,
            localappdata=local,
            project_root=str(ROOT),
        )
        assert first.get("ok"), first
        second = register_clients(
            home=home,
            appdata=appdata,
            localappdata=local,
            project_root=str(ROOT),
        )
        assert second.get("ok"), second

        cursor = json.loads(cursor_cfg.read_text(encoding="utf-8"))
        assert "other" in cursor["mcpServers"]
        assert cursor["mcpServers"]["other"]["command"] == "other-server"
        assert "maya-agent" in cursor["mcpServers"]
        assert list(cursor["mcpServers"]).count("maya-agent") == 1

        vscode = json.loads((vscode_dir / "mcp.json").read_text(encoding="utf-8"))
        assert "keep-me" in vscode["servers"]
        assert vscode["servers"]["maya-agent"]["type"] == "stdio"

        claude = json.loads((claude_dir / "claude_desktop_config.json").read_text(encoding="utf-8"))
        assert "claude-other" in claude["mcpServers"]
        assert "maya-agent" in claude["mcpServers"]

        toml = (codex_dir / "config.toml").read_text(encoding="utf-8")
        assert 'model = "gpt"' in toml
        assert "[mcp_servers.keep]" in toml
        assert toml.count("[mcp_servers.maya-agent]") == 1

        yml = (dsh_dir / "cordis.patch.yml").read_text(encoding="utf-8")
        assert "id: mcp-github" in yml
        assert yml.count("id: mcp-maya-agent") == 1
        assert (cursor_cfg.with_name(cursor_cfg.name + ".mayaagent.bak")).is_file()

        statuses = {r["id"]: r["status"] for r in first["results"]}
        assert statuses["cursor"] == "written"
        assert statuses["vscode"] == "written"
        assert statuses["claude"] == "written"
        assert statuses["codex"] == "written"
        assert statuses["dsh"] == "written"
    _ok("merge_preserves_other_servers")


def test_bad_json_is_not_overwritten() -> None:
    from maya_agent.bridge.client_registry import register_clients

    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / "home"
        appdata = Path(tmp) / "appdata"
        local = Path(tmp) / "local"
        cursor_dir = home / ".cursor"
        cursor_dir.mkdir(parents=True)
        cursor_cfg = cursor_dir / "mcp.json"
        cursor_cfg.write_text("{not json", encoding="utf-8")
        out = register_clients(
            home=home,
            appdata=appdata,
            localappdata=local,
            project_root=str(ROOT),
        )
        row = next(r for r in out["results"] if r["id"] == "cursor")
        assert row["status"] == "parse_failed"
        assert cursor_cfg.read_text(encoding="utf-8") == "{not json"
    _ok("bad_json_is_not_overwritten")


def main() -> None:
    print("test_mcp_client_registry")
    test_merge_preserves_other_servers()
    test_bad_json_is_not_overwritten()
    print("all passed")


if __name__ == "__main__":
    main()
