"""Unit tests for Ask/Plan agent modes (no Maya required)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_normalize_and_ui_mode():
    from maya_agent.core.agent_mode import (
        MODE_AGENT,
        MODE_ASK,
        MODE_PLAN,
        MODE_PLAN_EXECUTING,
        MODE_PLAN_PLANNING,
        normalize_mode,
        ui_mode_from_internal,
    )

    assert normalize_mode("plan") == MODE_PLAN_PLANNING
    assert normalize_mode("ASK") == MODE_ASK
    assert normalize_mode(None) == MODE_AGENT
    assert normalize_mode("nope") == MODE_AGENT
    assert ui_mode_from_internal(MODE_PLAN_EXECUTING) == MODE_PLAN
    assert ui_mode_from_internal(MODE_PLAN_PLANNING) == MODE_PLAN
    assert ui_mode_from_internal(MODE_ASK) == MODE_ASK


def test_ask_allows_readonly_denies_destructive():
    from maya_agent.core.agent_mode import is_tool_allowed
    from maya_agent.tools.registry import RegisteredTool, ToolResult

    def _h(**kw):
        return ToolResult(ok=True)

    get_info = RegisteredTool(
        name="get_scene_info",
        description="x",
        parameters={},
        handler=_h,
        category="scene",
        destructive=False,
        readonly=True,
    )
    delete = RegisteredTool(
        name="delete_objects",
        description="x",
        parameters={},
        handler=_h,
        category="scene",
        destructive=True,
    )
    create = RegisteredTool(
        name="create_primitive",
        description="x",
        parameters={},
        handler=_h,
        category="modeling",
        destructive=False,
    )
    assert is_tool_allowed(get_info, "ask")
    assert not is_tool_allowed(delete, "ask")
    assert not is_tool_allowed(create, "ask")
    assert is_tool_allowed(create, "agent")
    assert not is_tool_allowed(
        RegisteredTool(
            name="create_plan",
            description="x",
            parameters={},
            handler=_h,
            category="plan",
        ),
        "agent",
    )
    assert is_tool_allowed(
        RegisteredTool(
            name="create_plan",
            description="x",
            parameters={},
            handler=_h,
            category="plan",
        ),
        "plan",
    )
    assert is_tool_allowed(
        RegisteredTool(
            name="update_plan_step",
            description="x",
            parameters={},
            handler=_h,
            category="plan",
        ),
        "plan_executing",
    )
    assert not is_tool_allowed(
        RegisteredTool(
            name="update_plan_step",
            description="x",
            parameters={},
            handler=_h,
            category="plan",
        ),
        "plan",
    )


def test_tool_specs_mode_and_executor_gate():
    from maya_agent.core.executor import ToolExecutor
    from maya_agent.tools.registry import ensure_tools_loaded, get_tool, tool_specs

    ensure_tools_loaded()
    ask_names = {s.name for s in tool_specs(vision=True, mode="ask")}
    agent_names = {s.name for s in tool_specs(vision=True, mode="agent")}
    plan_names = {s.name for s in tool_specs(vision=True, mode="plan")}
    exec_names = {s.name for s in tool_specs(vision=True, mode="plan_executing")}

    assert "get_scene_info" in ask_names
    assert "delete_objects" not in ask_names
    assert "create_primitive" not in ask_names
    assert "create_plan" not in ask_names
    assert "create_plan" not in agent_names
    assert "create_plan" in plan_names
    assert "get_scene_info" in plan_names
    assert "create_primitive" not in plan_names
    assert "update_plan_step" in exec_names
    assert "create_plan" not in exec_names
    assert "create_primitive" in exec_names
    assert "create_primitive" in agent_names

    mode_box = {"mode": "ask"}
    ex = ToolExecutor(mode_provider=lambda: mode_box["mode"])
    denied = ex.execute("delete_objects", "{}")
    assert not denied.ok
    assert "Ask" in (denied.error or "") or "只读" in (denied.error or "")

    # create_plan allowed only in planning
    mode_box["mode"] = "plan_planning"
    assert get_tool("create_plan") is not None
    ok = ex.execute(
        "create_plan",
        json.dumps(
            {
                "title": "T",
                "steps": ["a", "b"],
            },
            ensure_ascii=False,
        ),
    )
    # Plan store may be unbound outside agent — still should pass mode gate
    # (failure would be store bind, not mode deny)
    if not ok.ok:
        assert "不允许" not in (ok.error or "")
        assert "Ask" not in (ok.error or "")


READONLY_TOOLS = frozenset(
    {
        "activate_tool_pack",
        "activate_tools",
        "adv_list_fit_templates",
        "adv_rig_status",
        "analyze_skin_weights",
        "capture_uv_layout",
        "capture_viewport",
        "capture_viewport_views",
        "check_meshes",
        "check_uv_overlaps",
        "check_uv_quality",
        "describe_material_attrs",
        "fetch_image",
        "fetch_images",
        "fetch_webpage",
        "generate_chart",
        "generate_python_snippet",
        "get_maya_dev_env",
        "get_mesh_stats",
        "get_scene_info",
        "get_skin_weights",
        "get_uv_info",
        "get_workspace_info",
        "hunyuan_get_job",
        "hunyuan_list_motions",
        "hunyuan_list_profile_templates",
        "hunyuan_test_connection",
        "hunyuan_wait_job",
        "inspect_node",
        "list_chat_files",
        "list_chat_images",
        "list_directory",
        "list_materials",
        "list_node_types",
        "list_plugins",
        "list_script_files",
        "list_selection",
        "list_shelves",
        "list_skeleton_templates",
        "list_skills",
        "list_skinned_meshes",
        "list_tool_categories",
        "lookup_api_help",
        "lookup_cmds_help",
        "meshy_balance",
        "meshy_get_task",
        "meshy_list_animations",
        "meshy_list_tasks",
        "meshy_list_usage",
        "meshy_wait_task",
        "path_info",
        "preflight_uv",
        "read_script_file",
        "read_skill",
        "read_skill_resource",
        "read_text_file",
        "search_cmds",
        "search_images",
        "search_tools",
        "tripo_balance",
        "tripo_get_task",
        "tripo_list_animations",
        "tripo_list_tasks",
        "tripo_usage",
        "tripo_wait_task",
        "validate_python",
        "web_search",
    }
)


def test_readonly_snapshot_matches_registry():
    from maya_agent.tools.registry import all_tools, ensure_tools_loaded, tool

    ensure_tools_loaded()
    actual = {t.name for t in all_tools() if t.readonly}
    assert actual == set(READONLY_TOOLS), sorted(actual.symmetric_difference(READONLY_TOOLS))
    for reg in all_tools():
        if reg.destructive:
            assert not reg.readonly, reg.name

    try:
        tool(
            name="_readonly_destructive_conflict",
            description="x",
            parameters={},
            readonly=True,
            destructive=True,
        )
        raise AssertionError("expected ValueError")
    except ValueError as exc:
        assert "readonly" in str(exc)


def test_plan_store_roundtrip():
    from maya_agent.core.plan_store import PlanStore

    store = PlanStore()
    plan = store.create_from_args(
        title="绑骨",
        overview="UE5",
        steps=["对齐", {"id": "s2", "title": "蒙皮", "detail": "maxInf=4"}],
    )
    assert plan.id
    assert len(plan.steps) == 2
    data = store.export()
    store2 = PlanStore()
    store2.load(data)
    assert store2.plan is not None
    assert store2.plan.title == "绑骨"
    store2.mark_approved()
    step = store2.update_step("s2", status="done")
    assert step.status == "done"
    assert "已批准计划" in store2.plan.summary_for_prompt()


def main():
    test_normalize_and_ui_mode()
    test_ask_allows_readonly_denies_destructive()
    test_readonly_snapshot_matches_registry()
    test_tool_specs_mode_and_executor_gate()
    test_plan_store_roundtrip()
    print("test_agent_mode: OK")


if __name__ == "__main__":
    main()
