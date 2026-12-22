#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build bin/maya_mcp.exe with PyInstaller (build machine only)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "maya_mcp.py"
OUT_DIR = ROOT / "bin"
WORK = ROOT / "build" / "maya_mcp"
SPEC_DIR = ROOT / "build"


def main() -> int:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print(
            "PyInstaller is required on the build machine.\n"
            "  pip install pyinstaller",
            file=sys.stderr,
        )
        return 1
    if not SCRIPT.is_file():
        print("missing {0}".format(SCRIPT), file=sys.stderr)
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--console",
        "--name",
        "maya_mcp",
        "--distpath",
        str(OUT_DIR),
        "--workpath",
        str(WORK),
        "--specpath",
        str(SPEC_DIR),
        str(SCRIPT),
    ]
    print(" ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(ROOT))
    exe = OUT_DIR / ("maya_mcp.exe" if sys.platform == "win32" else "maya_mcp")
    if proc.returncode != 0 or not exe.is_file():
        print("PyInstaller failed", file=sys.stderr)
        return proc.returncode or 1
    # Drop the spec leftover name collision; keep the exe.
    print("wrote {0}".format(exe))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
