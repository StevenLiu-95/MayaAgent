# -*- coding: utf-8 -*-
"""Offline checks for Meshy API v2 client and tool request bodies."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_paths_and_get_route() -> None:
    from maya_agent.tools.meshy_client import KIND_PATHS, TASKS_PATH, MeshyClient

    assert TASKS_PATH == "/v2/tasks"
    assert KIND_PATHS
    for kind, path in KIND_PATHS.items():
        assert path.startswith("/v2/"), (kind, path)
        assert "/v1/" not in path
    seen = []

    def _fake_request(method, path, **kwargs):
        seen.append((method, path, kwargs.get("json_body"), kwargs.get("extra_headers")))
        return {"id": "task-1", "status": "PENDING"}, {}

    client = MeshyClient.__new__(MeshyClient)
    client.request = _fake_request  # type: ignore[method-assign]
    client.upload_retries = 0
    client.timeout = 30
    _id, _retry = None, None
    task_id = client.create(
        "image-to-3d",
        {"image_url": "https://example.com/a.png", "metadata": {"user": "ada"}},
    )
    assert task_id == "task-1"
    method, path, body, headers = seen[-1]
    assert method == "POST"
    assert path == "/v2/image-to-3d"
    assert "metadata" not in (body or {})
    assert headers and headers.get("X-Meshy-Metadata") == "user=ada"
    client.get("image-to-3d", "task-1")
    assert seen[-1][0] == "GET"
    assert seen[-1][1] == "/v2/tasks/task-1"


def test_one_call_text_and_image_bodies() -> None:
    from maya_agent.tools.meshy import meshy_image_to_3d, meshy_text_to_3d
    from maya_agent.tools import meshy as meshy_tools

    captured = {}

    def _fake_create(kind, body, **kwargs):
        captured["kind"] = kind
        captured["body"] = dict(body)
        from maya_agent.tools.registry import ToolResult

        return ToolResult(ok=True, data={"kind": kind, "task_id": "t", "status": "CREATED"})

    orig = meshy_tools._create_and_maybe_wait
    meshy_tools._create_and_maybe_wait = _fake_create  # type: ignore[assignment]
    try:
        text = meshy_text_to_3d(prompt="a crate")
        assert text.ok
        body = captured["body"]
        assert captured["kind"] == "text-to-3d"
        assert body.get("texture_model") == "meshy-7"
        assert body.get("should_texture") is True
        assert "mode" not in body
        assert "model_type" not in body

        both = meshy_text_to_3d(
            prompt="a crate",
            texture_prompt="wood",
            texture_image_url="https://example.com/wood.png",
        )
        assert not both.ok
        assert "不能同时" in (both.error or "")

        image = meshy_image_to_3d(image_url="https://example.com/a.png")
        assert image.ok
        ibody = captured["body"]
        assert "model_type" not in ibody
        assert ibody.get("texture_model") == "meshy-7"
        assert ibody.get("image_url") == "https://example.com/a.png"
    finally:
        meshy_tools._create_and_maybe_wait = orig  # type: ignore[assignment]


def test_pick_v2_output() -> None:
    from maya_agent.tools.meshy_client import pick_model_url, summarize_task

    task = {
        "id": "abc",
        "status": "SUCCEEDED",
        "output": {
            "model_urls": {"glb": "https://cdn.example/a.glb", "fbx": "https://cdn.example/a.fbx"},
            "thumbnail_url": "https://cdn.example/thumb.png",
            "low_poly": {"id": "lp1"},
        },
    }
    fmt, url = pick_model_url(task, prefer=["fbx", "glb"])
    assert fmt == "fbx"
    assert url.endswith(".fbx")
    summary = summarize_task(task)
    assert summary["model_urls"]["glb"].endswith(".glb")
    assert summary["low_poly"]["id"] == "lp1"

    rig = {
        "id": "rig",
        "status": "SUCCEEDED",
        "output": {
            "rigged_character_fbx_url": "https://cdn.example/rig.fbx",
            "rigged_character_glb_url": "https://cdn.example/rig.glb",
            "basic_animations": {
                "walking_fbx_url": "https://cdn.example/walk.fbx",
            },
        },
    }
    rfmt, rurl = pick_model_url(rig, prefer=["fbx"])
    assert rfmt == "fbx"
    assert rurl.endswith("rig.fbx")


def test_metadata_baggage() -> None:
    from maya_agent.tools.meshy_client import metadata_to_baggage, prepare_create_payload

    header = metadata_to_baggage({"team": "fab", "user": "a b"})
    assert "team=fab" in header
    assert "user=a%20b" in header
    payload, headers = prepare_create_payload(
        {"prompt": "box", "metadata": {"job": "1"}}
    )
    assert payload == {"prompt": "box"}
    assert headers["X-Meshy-Metadata"] == "job=1"


def main() -> None:
    test_paths_and_get_route()
    test_one_call_text_and_image_bodies()
    test_pick_v2_output()
    test_metadata_baggage()
    from maya_agent.tools.registry import ensure_tools_loaded, tools_by_category

    ensure_tools_loaded()
    names = {t.name for t in tools_by_category().get("meshy") or []}
    expected = {
        "meshy_model_edit",
        "meshy_rig_check",
        "meshy_text_to_motion",
        "meshy_video_to_motion",
        "meshy_text_to_image",
        "meshy_image_to_image",
        "meshy_print_analyze",
        "meshy_print_repair",
        "meshy_print_split",
        "meshy_print_multicolor",
        "meshy_relief",
        "meshy_list_tasks",
        "meshy_delete_task",
        "meshy_list_usage",
    }
    missing = expected - names
    assert not missing, missing
    assert len(names) == 30, len(names)
    print(f"ok: meshy tools={len(names)}")


if __name__ == "__main__":
    main()
