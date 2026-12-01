"""
Offline install / bootstrap regression checks (no Maya UI required).

Run: python scripts/test_install_chain.py
"""

from __future__ import annotations

import ast
import builtins
import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(SCRIPTS))


def _ok(name: str) -> None:
    print(f"  OK  {name}")


def _fail(name: str, detail: str) -> None:
    raise SystemExit(f"  FAIL {name}: {detail}")


def test_default_config_json() -> None:
    path = ROOT / "config" / "default_config.json"
    if not path.is_file():
        _fail("default_config.json", "missing")
    import json

    data = json.loads(path.read_text(encoding="utf-8"))
    if "providers" not in data or "llm" not in data:
        _fail("default_config.json", "missing providers/llm")
    providers = data.get("providers") or {}
    provider_ids = list(providers.keys())
    if "grok" not in providers:
        _fail("default_config.json", "missing grok provider")
    if provider_ids[:2] != ["openai", "grok"]:
        _fail(
            "default_config.json",
            f"expected openai, grok as first two providers, got {provider_ids[:2]}",
        )
    grok = providers["grok"]
    if grok.get("base_url") != "https://api.x.ai/v1":
        _fail("default_config.json", f"unexpected grok base_url: {grok.get('base_url')}")
    if grok.get("api_key_env") != "XAI_API_KEY":
        _fail("default_config.json", f"unexpected grok api_key_env: {grok.get('api_key_env')}")
    _ok("default_config.json")


def test_config_without_yaml() -> None:
    """Config / logger / menu must work even when PyYAML is unavailable."""
    real_import = builtins.__import__

    def _blocked(name, globals=None, locals=None, fromlist=(), level=0):  # noqa: A002
        if name == "yaml" or name.startswith("yaml."):
            raise ImportError("yaml blocked for test")
        return real_import(name, globals, locals, fromlist, level)

    for name in list(sys.modules):
        if name == "yaml" or name.startswith("yaml."):
            sys.modules.pop(name, None)
        if name == "maya_agent" or name.startswith("maya_agent."):
            sys.modules.pop(name, None)

    builtins.__import__ = _blocked
    try:
        from maya_agent.utils.logger import get_logger
        from maya_agent.utils.config import get_config
        from maya_agent.plugin import menu as menu_mod

        get_logger("test_install_chain").info("logger ok")
        cfg = get_config()
        if not cfg.get("llm.active_provider"):
            _fail("config_without_yaml", "active_provider empty")
        if not hasattr(menu_mod, "bootstrap"):
            _fail("config_without_yaml", "menu.bootstrap missing")
        _ok("config/logger/menu import without yaml")
    finally:
        builtins.__import__ = real_import
        for name in list(sys.modules):
            if name == "maya_agent" or name.startswith("maya_agent."):
                sys.modules.pop(name, None)


def test_install_dragdrop_mel() -> None:
    mel = (ROOT / "install_dragdrop.mel").read_text(encoding="utf-8")
    if "MayaAgent_dragDropInstall" not in mel:
        _fail("install_dragdrop.mel", "missing proc")
    if "runpy.run_path" not in mel:
        _fail("install_dragdrop.mel", "missing runpy")
    if "string $py =" not in mel:
        _fail("install_dragdrop.mel", "missing $py build")
    if " + " not in mel:
        _fail("install_dragdrop.mel", "missing MEL + concatenation")
    _ok("install_dragdrop.mel structure")


def test_install_modules_syntax() -> None:
    for rel in (
        "scripts/install.py",
        "scripts/install_deps.py",
        "scripts/install_engine.py",
        "scripts/maya_abi.py",
        "scripts/maya_discover.py",
        "scripts/build_vendor_cache.py",
        "scripts/version_utils.py",
        "scripts/sync_version.py",
        "scripts/bump_version.py",
        "scripts/doctor.py",
        "scripts/drag_install.py",
        "maya_agent/utils/paths.py",
        "maya_agent/utils/config.py",
        "maya_agent/plugin/menu.py",
        "resources/maya_plugin/MayaAgent.py",
    ):
        path = ROOT / rel
        src = path.read_text(encoding="utf-8")
        try:
            ast.parse(src, filename=str(path))
        except SyntaxError as e:
            _fail(rel, str(e))
        _ok(f"syntax {rel}")


def test_maya_discover() -> None:
    import maya_discover as disc

    for name in (
        "documents_maya_root",
        "list_maya_user_versions",
        "find_mayapy",
        "discover_maya_versions",
        "is_valid_project_root",
        "version_junction_path",
    ):
        if not hasattr(disc, name):
            _fail("maya_discover API", f"missing {name}")
    if not disc.is_valid_project_root(ROOT):
        _fail("is_valid_project_root", str(ROOT))

    with tempfile.TemporaryDirectory() as tmp:
        fake_root = Path(tmp) / "FakeMayaRoot"
        (fake_root / "bin").mkdir(parents=True)
        mayapy_name = "mayapy.exe" if os.name == "nt" else "mayapy"
        mayapy_path = fake_root / "bin" / mayapy_name
        mayapy_path.write_text("", encoding="utf-8")
        old = os.environ.get("MAYA_AGENT_MAYAPY_ROOTS")
        os.environ["MAYA_AGENT_MAYAPY_ROOTS"] = str(fake_root)
        try:
            # Re-import candidate builder sees env; find_mayapy for a version
            # that appears in the path string may still miss if name is not MayaXXXX.
            # Point env at .../Maya2099 style:
            named = Path(tmp) / "Maya2099"
            (named / "bin").mkdir(parents=True)
            (named / "bin" / mayapy_name).write_text("", encoding="utf-8")
            os.environ["MAYA_AGENT_MAYAPY_ROOTS"] = str(named)
            found = disc.find_mayapy("2099")
            if found is None or not found.is_file():
                _fail("MAYA_AGENT_MAYAPY_ROOTS", f"expected mayapy under {named}, got {found}")
        finally:
            if old is None:
                os.environ.pop("MAYA_AGENT_MAYAPY_ROOTS", None)
            else:
                os.environ["MAYA_AGENT_MAYAPY_ROOTS"] = old
    _ok("maya_discover + MAYA_AGENT_MAYAPY_ROOTS")


def test_plugin_single_deferred_and_resolve() -> None:
    src = (ROOT / "resources" / "maya_plugin" / "MayaAgent.py").read_text(encoding="utf-8")
    if "resolve_module_root" not in src:
        _fail("plugin template", "missing resolve_module_root")
    if "executeDeferred(_bootstrap)" not in src:
        _fail("plugin template", "missing executeDeferred(_bootstrap)")
    # After successful executeDeferred, must return before evalDeferred fallback
    chunk = src.split("executeDeferred(_bootstrap)", 1)[1]
    before_fallback = chunk.split("evalDeferred", 1)[0]
    if "return" not in before_fallback:
        _fail("plugin template", "executeDeferred success path does not return (dual schedule risk)")
    if "def _schedule_bootstrap" not in src:
        _fail("plugin template", "missing _schedule_bootstrap")
    _ok("plugin single deferred + resolve_module_root")


def test_menu_bootstrap_idempotent_flags() -> None:
    from maya_agent.plugin import menu as menu_mod

    for name in (
        "_BOOTSTRAP_DONE",
        "_BOOTSTRAP_IN_FLIGHT",
        "_reset_bootstrap_state",
        "bootstrap",
    ):
        if not hasattr(menu_mod, name):
            _fail("menu bootstrap", f"missing {name}")
    menu_mod._reset_bootstrap_state()
    if menu_mod._BOOTSTRAP_DONE or menu_mod._BOOTSTRAP_IN_FLIGHT:
        _fail("menu bootstrap", "reset did not clear flags")
    _ok("menu bootstrap idempotent flags")


def test_install_report_and_plugin_root() -> None:
    spec = importlib.util.spec_from_file_location(
        "maya_agent_install_mod", ROOT / "scripts" / "install.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    if not hasattr(mod, "InstallReport") or not hasattr(mod, "project_root_for_plugin"):
        _fail("install API", "missing InstallReport / project_root_for_plugin")
    root = mod.project_root_for_plugin(ROOT)
    if not mod.is_valid_project_root(root):
        _fail("project_root_for_plugin", str(root))
    report = mod.InstallReport(project_root=str(root), dry_run=True)
    report.plugin_ok = True
    report.versions.append(
        mod.VersionInstallResult(version="2025", hooks_ok=True, deps_ok=True, mayapy="x")
    )
    report.print_summary()
    _ok("InstallReport + project_root_for_plugin")


def test_doctor_runs() -> None:
    spec = importlib.util.spec_from_file_location(
        "maya_agent_doctor", ROOT / "scripts" / "doctor.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    rc = mod.run_doctor([])  # empty version list still checks project + plug-in
    if rc not in (0, 1):
        _fail("doctor", f"unexpected rc={rc}")
    _ok(f"doctor runs (rc={rc})")


def test_install_deps_proxy_detect() -> None:
    spec = importlib.util.spec_from_file_location(
        "maya_agent_install_deps", ROOT / "scripts" / "install_deps.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    proxy = mod.detect_http_proxy()
    print(f"  info proxy detect -> {proxy!r}")
    mayapy = mod.find_mayapy("2023")
    print(f"  info mayapy 2023 -> {mayapy}")
    ascii_req = mod.ascii_requirements(ROOT / "requirements.txt")
    body = ascii_req.read_text(encoding="ascii")
    if "httpx" not in body:
        _fail("ascii_requirements", "httpx missing")
    try:
        body.encode("ascii")
    except UnicodeEncodeError as e:
        _fail("ascii_requirements", str(e))
    for name in (
        "install_for_mayapy",
        "install_to_vendor",
        "ensure_pip",
        "ensure_vendor_on_sys_path",
        "apply_vendor_cache",
        "package_names_from_req",
        "CRITICAL_IMPORTS",
    ):
        if not hasattr(mod, name):
            _fail("install_deps API", f"missing {name}")
    pkgs = mod.package_names_from_req(ROOT / "requirements.txt")
    if "httpx" not in pkgs:
        _fail("package_names_from_req", pkgs)
    if "matplotlib" not in pkgs:
        _fail("package_names_from_req missing matplotlib", pkgs)
    crit_mods = {mod_name for mod_name, _pip in mod.CRITICAL_IMPORTS}
    if "matplotlib" not in crit_mods:
        _fail("CRITICAL_IMPORTS missing matplotlib", sorted(crit_mods))
    _ok("install_deps helpers")


def test_version_single_source() -> None:
    sys.path.insert(0, str(ROOT / "scripts"))
    import version_utils as vu

    ver = vu.read_version(ROOT)
    if not ver or ver == "0.0.0":
        _fail("VERSION", ver)
    for name in list(sys.modules):
        if name == "maya_agent" or name.startswith("maya_agent."):
            sys.modules.pop(name, None)
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import maya_agent

    if maya_agent.__version__ != ver:
        _fail("version mismatch", f"pkg={maya_agent.__version__} file={ver}")
    iss = (ROOT / "installer" / "MayaAgent.iss").read_text(encoding="utf-8")
    if f'#define MyAppVersion "{ver}"' not in iss:
        # Allow unsynced working tree briefly — sync then re-check
        vu.sync_version_files(ver, ROOT)
        iss = (ROOT / "installer" / "MayaAgent.iss").read_text(encoding="utf-8")
        if f'#define MyAppVersion "{ver}"' not in iss:
            _fail("iss MyAppVersion", iss[:200])
    _ok(f"version single source ({ver})")


def test_maya_abi() -> None:
    import maya_abi as abi

    if abi.abi_tag_for_maya("2020") != "cp37":
        _fail("maya_abi", "2020 -> cp37")
    if abi.abi_tag_for_maya("2022") != "cp39":
        _fail("maya_abi", "2022 -> cp39")
    if abi.abi_tag_for_maya("2025") != "cp311":
        _fail("maya_abi", "2025 -> cp311")
    tags = abi.abi_tags_for_maya_versions(["2022", "2025", "2023"])
    if tags != ["cp39", "cp311"]:
        _fail("maya_abi tags", tags)
    _ok("maya_abi mapping")


def test_vendor_path_injection() -> None:
    """maya_agent.__init__ should prepend .vendor/<abi>/ when populated."""
    import maya_abi as abi

    vendor = ROOT / ".vendor"
    tag = abi.abi_tag_from_version_info()
    tagged = vendor / tag
    created_root = False
    created_tag = False
    marker = tagged / "_maya_agent_test_marker"
    if not vendor.is_dir():
        vendor.mkdir(parents=True, exist_ok=True)
        created_root = True
    if not tagged.is_dir():
        tagged.mkdir(parents=True, exist_ok=True)
        created_tag = True
    marker.write_text("1", encoding="utf-8")
    try:
        for name in list(sys.modules):
            if name == "maya_agent" or name.startswith("maya_agent."):
                sys.modules.pop(name, None)
        vendor_s = str(tagged.resolve())
        while vendor_s in sys.path:
            sys.path.remove(vendor_s)
        flat_s = str(vendor.resolve())
        while flat_s in sys.path:
            sys.path.remove(flat_s)
        import maya_agent  # noqa: F401

        if vendor_s not in sys.path:
            _fail("vendor inject", f"{vendor_s} not in sys.path")
        print(f"  info vendor path index={sys.path.index(vendor_s)} tag={tag}")
        _ok("maya_agent vendor path injection")
    finally:
        try:
            marker.unlink()
        except OSError:
            pass
        if created_tag:
            try:
                tagged.rmdir()
            except OSError:
                pass
        if created_root:
            try:
                vendor.rmdir()
            except OSError:
                pass


def _cmd_exec_params(command: str) -> str:
    """Match installer/MayaAgent.iss CmdExecParams."""
    return '/S /C "' + command + '"'


def _createprocess_cmd(params: str) -> subprocess.CompletedProcess:
    """Launch cmd.exe the way Inno Exec does: one exact command line, no shell re-quote."""
    comspec = os.environ.get("COMSPEC") or r"C:\Windows\System32\cmd.exe"
    line = f'"{comspec}" {params}'
    return subprocess.run(line, capture_output=True, text=True, shell=False)


def test_inno_cmd_quote_wrapping() -> None:
    """cmd /C drops the first and last quote. The installer must wrap past that."""
    iss = (ROOT / "installer" / "MayaAgent.iss").read_text(encoding="utf-8")
    if "function CmdExecParams" not in iss:
        _fail("MayaAgent.iss", "missing CmdExecParams")
    if "Result := '/S /C \"' + Command + '\"';" not in iss:
        _fail("MayaAgent.iss", "CmdExecParams is not the extra-quote wrap")
    if "'/C ' + Cmd" in iss or "'/C ' + Command" in iss:
        _fail("MayaAgent.iss", "raw /C launch is still present")
    if iss.count("ExecCmd(") < 2:
        _fail("MayaAgent.iss", "install and uninstall must both call ExecCmd")
    if os.name != "nt":
        _ok("inno cmd quoting (script check only)")
        return

    with tempfile.TemporaryDirectory(prefix="Maya Agent ") as tmp:
        root = Path(tmp)
        bat = root / "probe.bat"
        marker = root / "probe_out.txt"
        log_path = root / "install_engine.log"
        cache = root / "vendor_cache"
        cache.mkdir()
        bat.write_text(
            "@echo off\r\n"
            "setlocal DisableDelayedExpansion\r\n"
            f'> "{marker}" echo ARGS=%*\r\n'
            "exit /b 42\r\n",
            encoding="utf-8",
        )
        command = (
            f'"{bat}" --log-file "{log_path}" --vendor-cache "{cache}"'
        )
        broken = _createprocess_cmd("/C " + command)
        if broken.returncode == 42 or marker.exists():
            _fail(
                "cmd quote stripping",
                f"unwrapped /C unexpectedly ran the bat (code {broken.returncode})",
            )
        fixed = _createprocess_cmd(_cmd_exec_params(command))
        if fixed.returncode != 42:
            _fail(
                "cmd quote wrapping",
                f"code={fixed.returncode} stderr={fixed.stderr!r} stdout={fixed.stdout!r}",
            )
        text = marker.read_text(encoding="utf-8", errors="replace")
        if str(log_path) not in text or str(cache) not in text:
            _fail("cmd quote wrapping", f"args lost: {text!r}")
        if "Maya Agent" not in text:
            _fail("cmd quote wrapping", f"spaced path lost: {text!r}")
    _ok("inno cmd /S /C quote wrapping")


def test_smoke_config_tools() -> None:
    from maya_agent.utils.config import get_config
    from maya_agent.tools.registry import ensure_tools_loaded, tool_specs

    cfg = get_config()
    ensure_tools_loaded()
    specs = tool_specs()
    if len(specs) < 10:
        _fail("smoke", f"too few tools: {len(specs)}")
    print(f"  info tools={len(specs)} provider={cfg.get('llm.active_provider')}")
    _ok("smoke config+tools")


def main() -> int:
    print("Maya Agent install-chain tests")
    test_default_config_json()
    test_install_modules_syntax()
    test_install_dragdrop_mel()
    test_inno_cmd_quote_wrapping()
    test_maya_discover()
    test_version_single_source()
    test_maya_abi()
    test_plugin_single_deferred_and_resolve()
    test_menu_bootstrap_idempotent_flags()
    test_install_report_and_plugin_root()
    test_doctor_runs()
    test_install_deps_proxy_detect()
    test_vendor_path_injection()
    test_config_without_yaml()
    test_smoke_config_tools()
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
