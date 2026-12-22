"""Filesystem path helpers (no third-party imports — safe at plug-in bootstrap)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional, Union

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_PROJECT_ROOT = _PACKAGE_ROOT.parent
_AGENT_SKILLS_ROOT_OVERRIDE: Optional[Path] = None


def package_root() -> Path:
    return _PACKAGE_ROOT


def project_root() -> Path:
    return _PROJECT_ROOT


def user_config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    path = base / "MayaAgent"
    path.mkdir(parents=True, exist_ok=True)
    return path


def user_config_path() -> Path:
    return user_config_dir() / "settings.json"


def user_secrets_path() -> Path:
    return user_config_dir() / "secrets.json"


def user_rules_path() -> Path:
    """UI-managed user rules JSON under the MayaAgent config dir."""
    return user_config_dir() / "user_rules.json"


def project_rules_dir() -> Path:
    """Project-root ``rules/`` directory for file-based User Rules."""
    return project_root() / "rules"


def default_config_json() -> Path:
    return _PROJECT_ROOT / "config" / "default_config.json"


def default_config_yaml() -> Path:
    return _PROJECT_ROOT / "config" / "default_config.yaml"


def default_agent_temp_root() -> Path:
    """Sibling of the MayaAgent project: .../MayaAgentTempFile."""
    return _PROJECT_ROOT.parent / "MayaAgentTempFile"


def agent_temp_root() -> Path:
    """
    Unified temp root for chat images, file tools, Meshy downloads,
    viewport captures, and untitled scene sessions.

    Reads ``ui.temp_dir`` from config when set; otherwise
    ``default_agent_temp_root()``.
    """
    raw = ""
    try:
        from maya_agent.utils.config import get_config

        raw = str(get_config().get("ui.temp_dir") or "").strip()
    except Exception:
        raw = ""
    if raw:
        path = Path(os.path.expandvars(os.path.expanduser(raw)))
    else:
        path = default_agent_temp_root()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def agent_temp_subdir(name: str) -> Path:
    """Ensure and return a named subdirectory under ``agent_temp_root()``."""
    path = agent_temp_root() / name
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


def default_agent_skills_root() -> Path:
    """Project-root ``Skill`` folder (sibling of ``rules/``)."""
    return _PROJECT_ROOT / "Skill"


def legacy_user_skills_root() -> Path:
    """Old default user skills directory next to the project."""
    return _PROJECT_ROOT.parent / "MayaAgentSkills"


def set_agent_skills_root_override(path: Optional[Union[str, Path]]) -> None:
    """Test helper: redirect skill discovery to a temporary directory."""
    global _AGENT_SKILLS_ROOT_OVERRIDE
    if path is None or str(path).strip() == "":
        _AGENT_SKILLS_ROOT_OVERRIDE = None
        return
    _AGENT_SKILLS_ROOT_OVERRIDE = Path(path)


def agent_skills_root() -> Path:
    """
    Root directory for Agent Skills packages (``*/SKILL.md``).

    Built-in and user-added skills both live under ``<project>/Skill``.
    """
    path = _AGENT_SKILLS_ROOT_OVERRIDE or default_agent_skills_root()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path
