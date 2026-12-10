"""Meshy AI tools — text/image to 3D, remesh, rig, download & import into Maya."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from maya_agent.tools.meshy_client import (
    KIND_PATHS,
    MeshyClient,
    MeshyError,
    drop_none,
    download_dir,
    ensure_model_has_textures_for_meshy,
    inspect_glb,
    meshy_cfg,
    multi_material_rig_warning,
    pick_model_url,
    resolve_image_input,
    resolve_model_input,
    resolve_video_input,
    summarize_task,
)
from maya_agent.core.tool_progress import report_tool_progress
from maya_agent.tools.registry import ToolResult, obj_schema, tool
from maya_agent.utils.logger import get_logger
from maya_agent.utils.maya_compat import ensure_plugin, in_maya, run_on_main_thread

log = get_logger("maya_agent.meshy_tools")

_KIND_ENUM = sorted(KIND_PATHS.keys())


def _client() -> MeshyClient:
    return MeshyClient()


def _err(exc: Exception) -> ToolResult:
    if isinstance(exc, MeshyError):
        data = summarize_task(exc.payload) if isinstance(exc.payload, dict) else exc.payload
        return ToolResult(ok=False, error=str(exc), data=data)
    log.exception("meshy tool failed")
    return ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")


def _wait_progress(kind: str, task_id: str):
    def _on(info: Dict[str, Any]) -> None:
        status = str(info.get("status") or "")
        progress = info.get("progress")
        pct = ""
        if progress is not None:
            try:
                pct = f" {int(progress)}%"
            except (TypeError, ValueError):
                pct = f" {progress}"
        report_tool_progress(
            kind=kind,
            task_id=task_id,
            status=status,
            progress=progress,
            message=f"Meshy {kind} {status}{pct}".strip(),
        )

    return _on


def _create_and_maybe_wait(
    kind: str,
    body: Dict[str, Any],
    *,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    client = _client()
    task_id = client.create(kind, drop_none(body))
    if not wait:
        return ToolResult(
            ok=True,
            data={"kind": kind, "task_id": task_id, "status": "CREATED"},
            message=(
                f"已创建 Meshy 任务 {kind}：{task_id}。"
                f"请调用 meshy_wait_task(kind={kind!r}, task_id=...) 等待完成，"
                "再用 meshy_import_to_maya 导入 Maya。"
            ),
        )
    report_tool_progress(
        kind=kind,
        task_id=task_id,
        status="PENDING",
        progress=0,
        message=f"Meshy {kind} 已创建，等待中…",
    )
    task = client.wait(
        kind, task_id, timeout=wait_timeout, on_progress=_wait_progress(kind, task_id)
    )
    return ToolResult(
        ok=True,
        data={"kind": kind, "task_id": task_id, "task": summarize_task(task)},
        message=f"Meshy 任务已完成：{task_id}",
    )


def _formats_or_default(target_formats: Optional[List[str]]) -> List[str]:
    if target_formats:
        return list(target_formats)
    return list(meshy_cfg().get("default_formats") or ["fbx", "glb"])


_META_SCHEMA = {
    "metadata": {
        "type": "object",
        "description": "可选任务标签，写入请求头 X-Meshy-Metadata",
        "additionalProperties": {"type": "string"},
    }
}
_WAIT_SCHEMA = {
    "wait": {"type": "boolean", "default": False},
    "wait_timeout": {"type": "number"},
}


def _stamp_metadata(body: Dict[str, Any], metadata: Optional[Dict[str, Any]]) -> None:
    if metadata:
        body["metadata"] = metadata


def _one_call_texture(
    body: Dict[str, Any],
    *,
    should_texture: Optional[bool],
    texture_model: str,
    legacy_mode: str,
) -> None:
    """v2 one-call tasks need texture_model whenever the mesh is textured."""
    if legacy_mode:
        if should_texture is not None:
            body["should_texture"] = bool(should_texture)
        if (texture_model or "").strip():
            body["texture_model"] = texture_model.strip()
        return
    textured = True if should_texture is None else bool(should_texture)
    body["should_texture"] = textured
    if textured:
        body["texture_model"] = (texture_model or "").strip() or "meshy-7"


def _reject_texture_guides(texture_prompt: str, texture_image: str) -> Optional[str]:
    if (texture_prompt or "").strip() and (texture_image or "").strip():
        return "texture_prompt 与贴图参考图不能同时传"
    return None


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


@tool(
    name="meshy_text_to_3d",
    description=(
        "Meshy 文生 3D（API v2 一次生成）。默认带贴图，自动使用 texture_model=meshy-7。"
        "should_texture=false 只出网格。mode=preview|refine 是即将停用的旧两步流程，"
        "新任务不要传 mode。默认只返回 task_id；wait=true 则轮询至完成。"
    ),
    parameters=obj_schema(
        {
            "prompt": {"type": "string", "description": "一次生成或 preview 必填，最多 800 字"},
            "should_texture": {
                "type": "boolean",
                "description": "默认 true。false 时只生成网格",
            },
            "texture_model": {
                "type": "string",
                "description": "meshy-7 / meshy-n1 / meshy-6-lite；带贴图的一次调用默认 meshy-7",
            },
            "texture_prompt": {"type": "string"},
            "texture_image_url": {"type": "string"},
            "texture_image_path": {"type": "string", "description": "本地贴图引导图路径"},
            "texture_resolution": {
                "type": "string",
                "enum": ["2k", "4k", "8k"],
            },
            "ai_model": {
                "type": "string",
                "description": "如 latest / meshy-7.5 / meshy-7.1 / meshy-6 / meshy-t2.5",
            },
            "topology": {"type": "string", "enum": ["quad", "triangle"]},
            "target_polycount": {"type": "integer"},
            "decimation_mode": {"type": "integer", "enum": [1, 2, 3, 4]},
            "should_remesh": {"type": "boolean"},
            "enable_pbr": {"type": "boolean"},
            "pose_mode": {"type": "string", "enum": ["a-pose", "t-pose"]},
            "geometry_resolution": {
                "type": "string",
                "enum": ["standard", "2k", "4k"],
            },
            "add_low_poly": {"type": "boolean"},
            "low_poly_detail": {"type": "string", "enum": ["high", "low"]},
            "auto_size": {"type": "boolean"},
            "origin_at": {"type": "string", "enum": ["bottom", "center"]},
            "moderation": {"type": "boolean"},
            "target_formats": {
                "type": "array",
                "items": {"type": "string"},
                "description": "如 [\"fbx\",\"glb\"]；省略用配置默认",
            },
            "mode": {
                "type": "string",
                "enum": ["preview", "refine"],
                "description": "已废弃。仅兼容旧两步流程，2027-03-15 后停用",
            },
            "preview_task_id": {
                "type": "string",
                "description": "仅 mode=refine 时必填",
            },
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_text_to_3d(
    prompt: str = "",
    should_texture: Optional[bool] = None,
    texture_model: str = "",
    texture_prompt: str = "",
    texture_image_url: str = "",
    texture_image_path: str = "",
    texture_resolution: str = "",
    ai_model: str = "",
    topology: str = "",
    target_polycount: Optional[int] = None,
    decimation_mode: Optional[int] = None,
    should_remesh: Optional[bool] = None,
    enable_pbr: Optional[bool] = None,
    pose_mode: str = "",
    geometry_resolution: str = "",
    add_low_poly: Optional[bool] = None,
    low_poly_detail: str = "",
    auto_size: Optional[bool] = None,
    origin_at: str = "",
    moderation: Optional[bool] = None,
    target_formats: Optional[List[str]] = None,
    mode: str = "",
    preview_task_id: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        legacy = (mode or "").strip().lower()
        if legacy and legacy not in ("preview", "refine"):
            return ToolResult(ok=False, error="mode 只能是 preview 或 refine，或留空做一次生成")
        image_ref = texture_image_url or texture_image_path
        guide_err = _reject_texture_guides(texture_prompt, image_ref)
        if guide_err:
            return ToolResult(ok=False, error=guide_err)
        body: Dict[str, Any] = {}
        if legacy:
            body["mode"] = legacy
        if legacy == "refine":
            if not (preview_task_id or "").strip():
                return ToolResult(ok=False, error="refine 模式需要 preview_task_id")
            body["preview_task_id"] = preview_task_id.strip()
        else:
            if not (prompt or "").strip():
                return ToolResult(ok=False, error="需要 prompt")
            body["prompt"] = prompt.strip()
        _one_call_texture(
            body,
            should_texture=should_texture,
            texture_model=texture_model,
            legacy_mode=legacy,
        )
        if texture_prompt:
            body["texture_prompt"] = texture_prompt
        if image_ref:
            body["texture_image_url"] = resolve_image_input(
                image_url=texture_image_url, image_path=texture_image_path
            )
        if ai_model:
            body["ai_model"] = ai_model
        if topology:
            body["topology"] = topology
        if target_polycount is not None:
            body["target_polycount"] = int(target_polycount)
        if decimation_mode is not None:
            body["decimation_mode"] = int(decimation_mode)
        if should_remesh is not None:
            body["should_remesh"] = bool(should_remesh)
        if enable_pbr is not None:
            body["enable_pbr"] = bool(enable_pbr)
        if pose_mode:
            body["pose_mode"] = pose_mode
        if geometry_resolution:
            body["geometry_resolution"] = geometry_resolution
        if texture_resolution:
            body["texture_resolution"] = texture_resolution
        if add_low_poly is not None:
            body["add_low_poly"] = bool(add_low_poly)
        if low_poly_detail:
            body["low_poly_detail"] = low_poly_detail
        if auto_size is not None:
            body["auto_size"] = bool(auto_size)
        if origin_at:
            body["origin_at"] = origin_at
        if moderation is not None:
            body["moderation"] = bool(moderation)
        body["target_formats"] = _formats_or_default(target_formats)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "text-to-3d", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_image_to_3d",
    description=(
        "Meshy 图生 3D。提供公网 image_url，或本地 image_path（转 data URI）。"
        "也可 use_latest_chat_image=true 使用对话中刚附带并已落盘的图片；"
        "或传 input_task_id。默认返回 task_id；wait=true 则等到完成。"
    ),
    parameters=obj_schema(
        {
            "image_url": {"type": "string"},
            "image_path": {"type": "string"},
            "use_latest_chat_image": {
                "type": "boolean",
                "default": False,
                "description": "为 true 时自动使用最近一张对话附图的本地路径",
            },
            "input_task_id": {"type": "string"},
            "ai_model": {"type": "string"},
            "should_texture": {"type": "boolean"},
            "texture_model": {
                "type": "string",
                "description": "带贴图时默认 meshy-7",
            },
            "texture_prompt": {"type": "string"},
            "texture_image_url": {"type": "string"},
            "texture_image_path": {"type": "string"},
            "texture_resolution": {"type": "string", "enum": ["2k", "4k", "8k"]},
            "topology": {"type": "string", "enum": ["quad", "triangle"]},
            "target_polycount": {"type": "integer"},
            "decimation_mode": {"type": "integer", "enum": [1, 2, 3, 4]},
            "should_remesh": {"type": "boolean"},
            "enable_pbr": {"type": "boolean"},
            "pose_mode": {"type": "string", "enum": ["a-pose", "t-pose"]},
            "geometry_resolution": {
                "type": "string",
                "enum": ["standard", "2k", "4k"],
            },
            "add_low_poly": {"type": "boolean"},
            "low_poly_detail": {"type": "string", "enum": ["high", "low"]},
            "target_formats": {
                "type": "array",
                "items": {"type": "string"},
            },
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_image_to_3d(
    image_url: str = "",
    image_path: str = "",
    use_latest_chat_image: bool = False,
    input_task_id: str = "",
    ai_model: str = "",
    should_texture: Optional[bool] = None,
    texture_model: str = "",
    texture_prompt: str = "",
    texture_image_url: str = "",
    texture_image_path: str = "",
    texture_resolution: str = "",
    topology: str = "",
    target_polycount: Optional[int] = None,
    decimation_mode: Optional[int] = None,
    should_remesh: Optional[bool] = None,
    enable_pbr: Optional[bool] = None,
    pose_mode: str = "",
    geometry_resolution: str = "",
    add_low_poly: Optional[bool] = None,
    low_poly_detail: str = "",
    target_formats: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        if use_latest_chat_image and not image_path and not image_url and not input_task_id:
            from maya_agent.tools.fsutil import latest_chat_image_paths

            paths = latest_chat_image_paths(limit=1)
            if not paths:
                return ToolResult(
                    ok=False,
                    error=(
                        "没有可用的对话附图。请用户在输入框附带图片后发送，"
                        "或改用 image_path / image_url，也可先 list_chat_images。"
                    ),
                )
            image_path = paths[0]
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif image_url or image_path:
            body["image_url"] = resolve_image_input(
                image_url=image_url, image_path=image_path
            )
        else:
            return ToolResult(
                ok=False,
                error="需要 image_url、image_path、use_latest_chat_image 或 input_task_id 之一",
            )
        guide_err = _reject_texture_guides(
            texture_prompt, texture_image_url or texture_image_path
        )
        if guide_err:
            return ToolResult(ok=False, error=guide_err)
        if ai_model:
            body["ai_model"] = ai_model
        _one_call_texture(
            body,
            should_texture=should_texture,
            texture_model=texture_model,
            legacy_mode="",
        )
        if topology:
            body["topology"] = topology
        if target_polycount is not None:
            body["target_polycount"] = int(target_polycount)
        if decimation_mode is not None:
            body["decimation_mode"] = int(decimation_mode)
        if should_remesh is not None:
            body["should_remesh"] = bool(should_remesh)
        if enable_pbr is not None:
            body["enable_pbr"] = bool(enable_pbr)
        if texture_prompt:
            body["texture_prompt"] = texture_prompt
        if texture_image_url or texture_image_path:
            body["texture_image_url"] = resolve_image_input(
                image_url=texture_image_url, image_path=texture_image_path
            )
        if texture_resolution:
            body["texture_resolution"] = texture_resolution
        if pose_mode:
            body["pose_mode"] = pose_mode
        if geometry_resolution:
            body["geometry_resolution"] = geometry_resolution
        if add_low_poly is not None:
            body["add_low_poly"] = bool(add_low_poly)
        if low_poly_detail:
            body["low_poly_detail"] = low_poly_detail
        body["target_formats"] = _formats_or_default(target_formats)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "image-to-3d", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_multi_image_to_3d",
    description=(
        "Meshy 多视图图生 3D（最多 4 张）。image_urls 为公网 URL 列表，"
        "或 image_paths 为本地路径列表；也可 use_latest_chat_images=true "
        "使用最近对话附图。默认返回 task_id。"
    ),
    parameters=obj_schema(
        {
            "image_urls": {"type": "array", "items": {"type": "string"}},
            "image_paths": {"type": "array", "items": {"type": "string"}},
            "use_latest_chat_images": {
                "type": "boolean",
                "default": False,
                "description": "为 true 时使用最近最多 4 张对话附图",
            },
            "ai_model": {"type": "string"},
            "should_texture": {"type": "boolean"},
            "texture_model": {"type": "string", "description": "带贴图时默认 meshy-7"},
            "texture_prompt": {"type": "string"},
            "texture_image_url": {"type": "string"},
            "texture_image_path": {"type": "string"},
            "topology": {"type": "string", "enum": ["quad", "triangle"]},
            "target_polycount": {"type": "integer"},
            "should_remesh": {"type": "boolean"},
            "enable_pbr": {"type": "boolean"},
            "add_low_poly": {"type": "boolean"},
            "pose_mode": {"type": "string", "enum": ["a-pose", "t-pose"]},
            "target_formats": {
                "type": "array",
                "items": {"type": "string"},
            },
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_multi_image_to_3d(
    image_urls: Optional[List[str]] = None,
    image_paths: Optional[List[str]] = None,
    use_latest_chat_images: bool = False,
    ai_model: str = "",
    should_texture: Optional[bool] = None,
    texture_model: str = "",
    texture_prompt: str = "",
    texture_image_url: str = "",
    texture_image_path: str = "",
    topology: str = "",
    target_polycount: Optional[int] = None,
    should_remesh: Optional[bool] = None,
    enable_pbr: Optional[bool] = None,
    add_low_poly: Optional[bool] = None,
    pose_mode: str = "",
    target_formats: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        urls: List[str] = []
        paths = list(image_paths or [])
        if use_latest_chat_images and not paths and not image_urls:
            from maya_agent.tools.fsutil import latest_chat_image_paths

            paths = latest_chat_image_paths(limit=4)
            if not paths:
                return ToolResult(
                    ok=False,
                    error="没有可用的对话附图。请先附带图片发送，或提供 image_paths/image_urls。",
                )
        for u in image_urls or []:
            if u:
                urls.append(resolve_image_input(image_url=str(u)))
        for p in paths:
            if p:
                urls.append(resolve_image_input(image_path=str(p)))
        if not urls:
            return ToolResult(ok=False, error="需要至少一张 image_urls / image_paths / 对话附图")
        if len(urls) > 4:
            return ToolResult(ok=False, error="最多 4 张参考图")
        body: Dict[str, Any] = {"image_urls": urls}
        guide_err = _reject_texture_guides(
            texture_prompt, texture_image_url or texture_image_path
        )
        if guide_err:
            return ToolResult(ok=False, error=guide_err)
        if ai_model:
            body["ai_model"] = ai_model
        _one_call_texture(
            body,
            should_texture=should_texture,
            texture_model=texture_model,
            legacy_mode="",
        )
        if texture_prompt:
            body["texture_prompt"] = texture_prompt
        if texture_image_url or texture_image_path:
            body["texture_image_url"] = resolve_image_input(
                image_url=texture_image_url, image_path=texture_image_path
            )
        if topology:
            body["topology"] = topology
        if target_polycount is not None:
            body["target_polycount"] = int(target_polycount)
        if should_remesh is not None:
            body["should_remesh"] = bool(should_remesh)
        if enable_pbr is not None:
            body["enable_pbr"] = bool(enable_pbr)
        if add_low_poly is not None:
            body["add_low_poly"] = bool(add_low_poly)
        if pose_mode:
            body["pose_mode"] = pose_mode
        body["target_formats"] = _formats_or_default(target_formats)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "multi-image-to-3d", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------------------
# Post-process
# ---------------------------------------------------------------------------


@tool(
    name="meshy_retexture",
    description=(
        "Meshy 重贴图。用 input_task_id（已成功的 3D 任务）或 model_url/model_path，"
        "加 text_style_prompt 或 image_style_url/path。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "text_style_prompt": {"type": "string"},
            "image_style_url": {"type": "string"},
            "image_style_path": {"type": "string"},
            "enable_pbr": {"type": "boolean"},
            "ai_model": {"type": "string"},
            "target_formats": {
                "type": "array",
                "items": {"type": "string"},
            },
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_retexture(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    text_style_prompt: str = "",
    image_style_url: str = "",
    image_style_path: str = "",
    enable_pbr: Optional[bool] = None,
    ai_model: str = "",
    target_formats: Optional[List[str]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif model_url or model_path:
            body["model_url"] = resolve_model_input(
                model_url=model_url, model_path=model_path
            )
        else:
            return ToolResult(
                ok=False, error="需要 input_task_id 或 model_url/model_path"
            )
        if text_style_prompt:
            body["text_style_prompt"] = text_style_prompt
        if image_style_url or image_style_path:
            body["image_style_url"] = resolve_image_input(
                image_url=image_style_url, image_path=image_style_path
            )
        if not body.get("text_style_prompt") and not body.get("image_style_url"):
            return ToolResult(
                ok=False, error="需要 text_style_prompt 或 image_style_url/path"
            )
        if enable_pbr is not None:
            body["enable_pbr"] = bool(enable_pbr)
        if ai_model:
            body["ai_model"] = ai_model
        body["target_formats"] = _formats_or_default(target_formats)
        return _create_and_maybe_wait(
            "retexture", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_remesh",
    description=(
        "Meshy Remesh：重拓扑/降面并导出格式。input_task_id 或 model_url/path。"
        "游戏资产常用 topology=quad + target_polycount。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "topology": {"type": "string", "enum": ["quad", "triangle"]},
            "target_polycount": {"type": "integer"},
            "decimation_mode": {
                "type": "integer",
                "enum": [1, 2, 3, 4],
                "description": "自适应减面档位；设置后忽略 target_polycount",
            },
            "target_formats": {
                "type": "array",
                "items": {"type": "string"},
            },
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_remesh(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    topology: str = "quad",
    target_polycount: Optional[int] = None,
    decimation_mode: Optional[int] = None,
    target_formats: Optional[List[str]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif model_url or model_path:
            body["model_url"] = resolve_model_input(
                model_url=model_url, model_path=model_path
            )
        else:
            return ToolResult(
                ok=False, error="需要 input_task_id 或 model_url/model_path"
            )
        if topology:
            body["topology"] = topology
        if target_polycount is not None:
            body["target_polycount"] = int(target_polycount)
        if decimation_mode is not None:
            body["decimation_mode"] = int(decimation_mode)
        body["target_formats"] = _formats_or_default(target_formats)
        return _create_and_maybe_wait(
            "remesh", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_convert",
    description=(
        "Meshy 格式转换。input_task_id 或 model_url/path + target_formats（必填）。"
        "本地 FBX→GLB（供绑骨）时，FBX 必须用 export_fbx(embed_textures=true) 嵌入贴图；"
        "仅外部贴图路径的 FBX 上传后会丢贴图，后续绑骨导入必为白模。"
        "大文件会自动加长上传写超时并重试；若仍超时可缩小嵌入贴图后再导出。"
    ),
    parameters=obj_schema(
        {
            "target_formats": {
                "type": "array",
                "items": {"type": "string"},
                "description": "如 [\"fbx\",\"obj\",\"glb\"]",
            },
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
            "skip_texture_check": {
                "type": "boolean",
                "default": False,
                "description": "为 true 时跳过本地 FBX 外部贴图检测（不推荐）",
            },
        },
        required=["target_formats"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_convert(
    target_formats: List[str],
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    wait: bool = False,
    wait_timeout: Optional[float] = None,
    skip_texture_check: bool = False,
) -> ToolResult:
    try:
        if not target_formats:
            return ToolResult(ok=False, error="target_formats 不能为空")
        body: Dict[str, Any] = {"target_formats": list(target_formats)}
        local_path = (model_path or "").strip()
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif model_url or local_path:
            if local_path and not skip_texture_check:
                tex_err = ensure_model_has_textures_for_meshy(local_path)
                if tex_err:
                    return ToolResult(ok=False, error=tex_err, data={"path": local_path})
            body["model_url"] = resolve_model_input(
                model_url=model_url, model_path=model_path
            )
        else:
            return ToolResult(
                ok=False, error="需要 input_task_id 或 model_url/model_path"
            )
        result = _create_and_maybe_wait(
            "convert", body, wait=wait, wait_timeout=wait_timeout
        )
        # When wait=true and GLB is produced, verify textures survived convert.
        if (
            result.ok
            and wait
            and not skip_texture_check
            and isinstance(result.data, dict)
        ):
            task = (result.data.get("task") or {}) if isinstance(result.data.get("task"), dict) else {}
            urls = task.get("model_urls") if isinstance(task.get("model_urls"), dict) else {}
            glb_url = urls.get("glb")
            if glb_url:
                try:
                    dest = download_dir() / f"meshy_convert_check_{result.data.get('task_id') or 'tmp'}.glb"
                    MeshyClient().download(str(glb_url), dest)
                    info = inspect_glb(str(dest))
                    result.data = dict(result.data)
                    result.data["glb_texture_check"] = info
                    if not info.get("has_images"):
                        result.message = (
                            (result.message or "")
                            + " ⚠ 转换后的 GLB 没有嵌入贴图，后续 meshy_rig 会得到白模。"
                            "请用 embed_textures=true 重新导出 FBX 后再 convert。"
                        ).strip()
                except Exception as e:
                    log.warning("post-convert GLB texture check failed: %s", e)
        return result
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_resize",
    description=(
        "Meshy 缩放模型到真实尺寸（米）。resize_height / resize_longest_side / auto_size 三选一。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "resize_height": {"type": "number"},
            "resize_longest_side": {"type": "number"},
            "auto_size": {"type": "boolean"},
            "origin_at": {"type": "string", "enum": ["bottom", "center"]},
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_resize(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    resize_height: Optional[float] = None,
    resize_longest_side: Optional[float] = None,
    auto_size: Optional[bool] = None,
    origin_at: str = "",
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif model_url or model_path:
            body["model_url"] = resolve_model_input(
                model_url=model_url, model_path=model_path
            )
        else:
            return ToolResult(
                ok=False, error="需要 input_task_id 或 model_url/model_path"
            )
        if resize_height is not None:
            body["resize_height"] = float(resize_height)
        if resize_longest_side is not None:
            body["resize_longest_side"] = float(resize_longest_side)
        if auto_size is not None:
            body["auto_size"] = bool(auto_size)
        if origin_at:
            body["origin_at"] = origin_at
        if not any(k in body for k in ("resize_height", "resize_longest_side", "auto_size")):
            return ToolResult(
                ok=False,
                error="需要 resize_height、resize_longest_side 或 auto_size 之一",
            )
        return _create_and_maybe_wait(
            "resize", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_uv_unwrap",
    description="Meshy UV 展开。input_task_id 或 model_url/path。",
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_uv_unwrap(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif model_url or model_path:
            body["model_url"] = resolve_model_input(
                model_url=model_url, model_path=model_path
            )
        else:
            return ToolResult(
                ok=False, error="需要 input_task_id 或 model_url/model_path"
            )
        return _create_and_maybe_wait(
            "uv-unwrap", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_rig",
    description=(
        "Meshy 自动绑骨（清晰人形/四足，需有贴图）。input_task_id 或 GLB model_url/path。"
        "本地 GLB 若无嵌入贴图会直接拒绝，避免导入白模。"
        "多材质 GLB（头/身/发分贴图）绑骨后常被压成单材质+单张贴图，头发出错花屏："
        "更稳妥是绑完把权重拷回原始分件网格，或先烘焙单 atlas。"
        "推荐流程：export_fbx(embed_textures=true) → meshy_convert→glb → meshy_rig → "
        "meshy_import_to_maya。面数>30万需先 remesh。animation_type: biped|quadruped。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "height_meters": {
                "type": "number",
                "description": "省略则保持模型原始尺寸；不要默认缩放到 1.7",
            },
            "animation_type": {
                "type": "string",
                "enum": ["biped", "quadruped"],
            },
            "skeleton_template": {
                "type": "string",
                "description": "省略为 mixamo。可选 maya_human_ik / ue5_mannequin / unity_humanoid 等",
            },
            "include_fingers": {"type": "boolean"},
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
            "skip_texture_check": {
                "type": "boolean",
                "default": False,
                "description": "为 true 时允许无贴图 GLB（结果多为白模，不推荐）",
            },
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_rig(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    height_meters: Optional[float] = None,
    animation_type: str = "",
    skeleton_template: str = "",
    include_fingers: Optional[bool] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
    skip_texture_check: bool = False,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        if height_meters is not None:
            body["height_meters"] = float(height_meters)
        local_path = (model_path or "").strip()
        multi_warn: Optional[str] = None
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        elif model_url or local_path:
            if local_path and not skip_texture_check:
                tex_err = ensure_model_has_textures_for_meshy(local_path)
                if tex_err:
                    return ToolResult(ok=False, error=tex_err, data={"path": local_path})
            if local_path:
                multi_warn = multi_material_rig_warning(local_path)
            body["model_url"] = resolve_model_input(
                model_url=model_url, model_path=model_path
            )
        else:
            return ToolResult(
                ok=False, error="需要 input_task_id 或 model_url/model_path"
            )
        if animation_type:
            body["animation_type"] = animation_type
        if skeleton_template:
            body["skeleton_template"] = skeleton_template
        if include_fingers is not None:
            body["include_fingers"] = bool(include_fingers)
        result = _create_and_maybe_wait(
            "rigging", body, wait=wait, wait_timeout=wait_timeout
        )
        if multi_warn and result.ok:
            if isinstance(result.data, dict):
                result.data = dict(result.data)
                result.data["multi_material_warning"] = multi_warn
            result.message = ((result.message or "") + " " + multi_warn).strip()
        return result
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_animate",
    description=(
        "Meshy 给已绑骨角色套动画库动作。需 rig_task_id，以及 action_id 或 action_ids。"
        "可用 meshy_list_animations 查看动作库。"
    ),
    parameters=obj_schema(
        {
            "rig_task_id": {"type": "string"},
            "action_id": {"type": "integer"},
            "action_ids": {"type": "array", "items": {"type": "integer"}},
            "wait": {"type": "boolean", "default": False},
            "wait_timeout": {"type": "number"},
        },
        required=["rig_task_id"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_animate(
    rig_task_id: str,
    action_id: Optional[int] = None,
    action_ids: Optional[List[int]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {"rig_task_id": (rig_task_id or "").strip()}
        if not body["rig_task_id"]:
            return ToolResult(ok=False, error="rig_task_id 不能为空")
        if action_ids:
            body["action_ids"] = [int(x) for x in action_ids]
        elif action_id is not None:
            body["action_id"] = int(action_id)
        else:
            return ToolResult(ok=False, error="需要 action_id 或 action_ids")
        return _create_and_maybe_wait(
            "animations", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_list_animations",
    readonly=True,
    description="列出 Meshy 动画库（供 meshy_animate 的 action_id 使用）。",
    parameters=obj_schema({}),
    category="meshy",
    main_thread=False,
)
def meshy_list_animations() -> ToolResult:
    try:
        data = _client().list_animations()
        return ToolResult(ok=True, data=data, message="已获取 Meshy 动画库")
    except Exception as e:
        return _err(e)


def _bind_model_source(
    body: Dict[str, Any],
    *,
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
) -> Optional[str]:
    if (input_task_id or "").strip():
        body["input_task_id"] = input_task_id.strip()
        return None
    if model_url or model_path:
        body["model_url"] = resolve_model_input(model_url=model_url, model_path=model_path)
        return None
    return "需要 input_task_id 或 model_url/model_path"


@tool(
    name="meshy_model_edit",
    description=(
        "Meshy 按一句话改网格外形（无贴图模型，结果是新的未贴图 GLB）。"
        "input_task_id 或 model_url/path，prompt 必填。可选 selection_face_indices 限定三角面。"
        "约 20 credits。执行前向用户说明消耗。"
    ),
    parameters=obj_schema(
        {
            "prompt": {"type": "string", "description": "改形描述，最多 600 字"},
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "selection_face_indices": {
                "type": "array",
                "items": {"type": "integer"},
                "description": "要改动的三角面下标，最多 50 万",
            },
            "reference_image_urls": {
                "type": "array",
                "items": {"type": "string"},
                "description": "最多 5 张参考图 URL",
            },
            "reference_image_paths": {
                "type": "array",
                "items": {"type": "string"},
            },
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
        required=["prompt"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_model_edit(
    prompt: str,
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    selection_face_indices: Optional[List[int]] = None,
    reference_image_urls: Optional[List[str]] = None,
    reference_image_paths: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        text = (prompt or "").strip()
        if not text:
            return ToolResult(ok=False, error="prompt 不能为空")
        body: Dict[str, Any] = {"prompt": text}
        err = _bind_model_source(
            body,
            input_task_id=input_task_id,
            model_url=model_url,
            model_path=model_path,
        )
        if err:
            return ToolResult(ok=False, error=err)
        if selection_face_indices:
            body["selection_face_indices"] = [int(i) for i in selection_face_indices]
        refs: List[str] = []
        for url in reference_image_urls or []:
            if url:
                refs.append(resolve_image_input(image_url=str(url)))
        for path in reference_image_paths or []:
            if path:
                refs.append(resolve_image_input(image_path=str(path)))
        if len(refs) > 5:
            return ToolResult(ok=False, error="参考图最多 5 张")
        if refs:
            body["reference_image_urls"] = refs
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "model-edit", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_rig_check",
    description=(
        "绑骨前预检：模型是否可绑、适合 biped 还是 quadruped。只收已成功且有预览图的 input_task_id。"
        "约 1 credit。不能代替 meshy_rig。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
        required=["input_task_id"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_rig_check(
    input_task_id: str,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        tid = (input_task_id or "").strip()
        if not tid:
            return ToolResult(ok=False, error="input_task_id 不能为空")
        body: Dict[str, Any] = {"input_task_id": tid}
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "rigging-check", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_text_to_motion",
    description=(
        "用文字生成动作片段（不是动画库）。duration 为 2–10 秒、步长 0.5。"
        "mode=prime 出 FBX，mode=swift 出 BVH。可再套到已绑骨角色。"
    ),
    parameters=obj_schema(
        {
            "prompt": {"type": "string", "description": "动作描述，最多 400 字"},
            "duration": {"type": "number", "description": "2 到 10，步长 0.5"},
            "mode": {
                "type": "string",
                "enum": ["prime", "swift"],
                "description": "prime=FBX，swift=BVH，默认 prime",
            },
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
        required=["prompt", "duration"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_text_to_motion(
    prompt: str,
    duration: float,
    mode: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        text = (prompt or "").strip()
        if not text:
            return ToolResult(ok=False, error="prompt 不能为空")
        seconds = float(duration)
        if seconds < 2 or seconds > 10 or abs(seconds * 2 - round(seconds * 2)) > 1e-6:
            return ToolResult(ok=False, error="duration 须在 2–10 之间，且步长为 0.5")
        body: Dict[str, Any] = {"prompt": text, "duration": seconds}
        motion_mode = (mode or "").strip().lower()
        if motion_mode:
            if motion_mode not in ("prime", "swift"):
                return ToolResult(ok=False, error="mode 只能是 prime 或 swift")
            body["mode"] = motion_mode
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "text-to-motion", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_video_to_motion",
    description=(
        "从人物视频提取动作（mp4/mov/avi，2–60 秒，最大约 200MB）。"
        "提供 video_url 或本地 video_path。按视频秒数计费，执行前说明消耗。"
    ),
    parameters=obj_schema(
        {
            "video_url": {"type": "string"},
            "video_path": {"type": "string"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_video_to_motion(
    video_url: str = "",
    video_path: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {
            "video_url": resolve_video_input(video_url=video_url, video_path=video_path)
        }
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "video-to-motion", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


_IMAGE_MODELS = (
    "nano-banana",
    "nano-banana-2",
    "nano-banana-2-lite",
    "nano-banana-2-1",
    "nano-banana-pro",
    "gpt-image-2",
    "gpt-image-2-5-flare",
    "gpt-image-2-5-sunburst",
    "gpt-image-2-6-flare",
    "gpt-image-2-6-sunburst",
)


@tool(
    name="meshy_text_to_image",
    description=(
        "Meshy 文生图。ai_model 与 prompt 必填。结果可供 meshy_image_to_3d 的 input_task_id。"
        "generate_multi_view=true 时出正/侧/背三视图，且不能同时设 aspect_ratio。"
    ),
    parameters=obj_schema(
        {
            "prompt": {"type": "string"},
            "ai_model": {"type": "string", "enum": list(_IMAGE_MODELS)},
            "aspect_ratio": {
                "type": "string",
                "enum": ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"],
            },
            "background": {"type": "string", "enum": ["transparent", "opaque"]},
            "generate_multi_view": {"type": "boolean"},
            "pose_mode": {"type": "string", "enum": ["a-pose", "t-pose"]},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
        required=["prompt", "ai_model"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_text_to_image(
    prompt: str,
    ai_model: str,
    aspect_ratio: str = "",
    background: str = "",
    generate_multi_view: Optional[bool] = None,
    pose_mode: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        text = (prompt or "").strip()
        model = (ai_model or "").strip()
        if not text or not model:
            return ToolResult(ok=False, error="需要 prompt 和 ai_model")
        if generate_multi_view and (aspect_ratio or "").strip():
            return ToolResult(ok=False, error="generate_multi_view 时不能同时传 aspect_ratio")
        body: Dict[str, Any] = {"prompt": text, "ai_model": model}
        if aspect_ratio:
            body["aspect_ratio"] = aspect_ratio
        if background:
            body["background"] = background
        if generate_multi_view is not None:
            body["generate_multi_view"] = bool(generate_multi_view)
        if pose_mode:
            body["pose_mode"] = pose_mode
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "text-to-image", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_image_to_image",
    description=(
        "Meshy 图生图。ai_model、prompt，以及 reference 图（最多 5 张）或 input_task_id。"
        "成功任务的 id 可交给 meshy_image_to_3d。"
    ),
    parameters=obj_schema(
        {
            "prompt": {"type": "string"},
            "ai_model": {"type": "string", "enum": list(_IMAGE_MODELS)},
            "reference_image_urls": {"type": "array", "items": {"type": "string"}},
            "reference_image_paths": {"type": "array", "items": {"type": "string"}},
            "input_task_id": {"type": "string"},
            "aspect_ratio": {
                "type": "string",
                "enum": ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"],
            },
            "background": {"type": "string", "enum": ["transparent", "opaque"]},
            "generate_multi_view": {"type": "boolean"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
        required=["prompt", "ai_model"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_image_to_image(
    prompt: str,
    ai_model: str,
    reference_image_urls: Optional[List[str]] = None,
    reference_image_paths: Optional[List[str]] = None,
    input_task_id: str = "",
    aspect_ratio: str = "",
    background: str = "",
    generate_multi_view: Optional[bool] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        text = (prompt or "").strip()
        model = (ai_model or "").strip()
        if not text or not model:
            return ToolResult(ok=False, error="需要 prompt 和 ai_model")
        if generate_multi_view and (aspect_ratio or "").strip():
            return ToolResult(ok=False, error="generate_multi_view 时不能同时传 aspect_ratio")
        body: Dict[str, Any] = {"prompt": text, "ai_model": model}
        if (input_task_id or "").strip():
            body["input_task_id"] = input_task_id.strip()
        else:
            refs: List[str] = []
            for url in reference_image_urls or []:
                if url:
                    refs.append(resolve_image_input(image_url=str(url)))
            for path in reference_image_paths or []:
                if path:
                    refs.append(resolve_image_input(image_path=str(path)))
            if not refs:
                return ToolResult(
                    ok=False,
                    error="需要 reference_image_urls/paths 或 input_task_id",
                )
            if len(refs) > 5:
                return ToolResult(ok=False, error="参考图最多 5 张")
            body["reference_image_urls"] = refs
        if aspect_ratio:
            body["aspect_ratio"] = aspect_ratio
        if background:
            body["background"] = background
        if generate_multi_view is not None:
            body["generate_multi_view"] = bool(generate_multi_view)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "image-to-image", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


def _print_size(body: Dict[str, Any], height: Optional[float], longest: Optional[float]) -> Optional[str]:
    if height is not None and longest is not None:
        return "intended_print_height_mm 与 intended_print_longest_side_mm 只能传一个"
    if height is not None:
        body["intended_print_height_mm"] = float(height)
    if longest is not None:
        body["intended_print_longest_side_mm"] = float(longest)
    return None


@tool(
    name="meshy_print_analyze",
    description=(
        "检查模型可打印性（免费，不改模型）。input_task_id 或 model_url/path。"
        "printer_type: fdm / sla / full_color。尺寸单位是毫米。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "printer_type": {"type": "string", "enum": ["fdm", "sla", "full_color"]},
            "intended_print_height_mm": {"type": "number"},
            "intended_print_longest_side_mm": {"type": "number"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_print_analyze(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    printer_type: str = "",
    intended_print_height_mm: Optional[float] = None,
    intended_print_longest_side_mm: Optional[float] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        err = _bind_model_source(
            body, input_task_id=input_task_id, model_url=model_url, model_path=model_path
        )
        if err:
            return ToolResult(ok=False, error=err)
        if printer_type:
            body["printer_type"] = printer_type
        size_err = _print_size(body, intended_print_height_mm, intended_print_longest_side_mm)
        if size_err:
            return ToolResult(ok=False, error=size_err)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "print-analyze", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_print_repair",
    description=(
        "修复可打印性问题（补洞、必要时加厚薄壁）。可把 meshy_print_analyze 的任务 id 当作 input_task_id。"
        "执行前说明会消耗额度。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "printer_type": {"type": "string", "enum": ["fdm", "sla", "full_color"]},
            "intended_print_height_mm": {"type": "number"},
            "intended_print_longest_side_mm": {"type": "number"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_print_repair(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    printer_type: str = "",
    intended_print_height_mm: Optional[float] = None,
    intended_print_longest_side_mm: Optional[float] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        err = _bind_model_source(
            body, input_task_id=input_task_id, model_url=model_url, model_path=model_path
        )
        if err:
            return ToolResult(ok=False, error=err)
        if printer_type:
            body["printer_type"] = printer_type
        size_err = _print_size(body, intended_print_height_mm, intended_print_longest_side_mm)
        if size_err:
            return ToolResult(ok=False, error=size_err)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "print-repair", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_print_split",
    description=(
        "把 Meshy 生成的模型拆成零件。mode: auto / by_parts / by_color。"
        "by_parts 与 by_color 必须带 prompt。input_task_id 必填。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "mode": {"type": "string", "enum": ["auto", "by_parts", "by_color"]},
            "prompt": {"type": "string", "description": "零件名，最多 600 字、10 个零件"},
            "target_formats": {"type": "array", "items": {"type": "string"}},
            "layout": {"type": "string", "enum": ["assembled", "on_plate"]},
            "keep_texture": {"type": "boolean"},
            "connectors": {"type": "boolean"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
        required=["input_task_id"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_print_split(
    input_task_id: str,
    mode: str = "",
    prompt: str = "",
    target_formats: Optional[List[str]] = None,
    layout: str = "",
    keep_texture: Optional[bool] = None,
    connectors: Optional[bool] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        tid = (input_task_id or "").strip()
        if not tid:
            return ToolResult(ok=False, error="input_task_id 不能为空")
        split_mode = (mode or "").strip().lower()
        if split_mode and split_mode not in ("auto", "by_parts", "by_color"):
            return ToolResult(ok=False, error="mode 只能是 auto、by_parts 或 by_color")
        if split_mode in ("by_parts", "by_color") and not (prompt or "").strip():
            return ToolResult(ok=False, error=f"mode={split_mode} 需要 prompt")
        body: Dict[str, Any] = {"input_task_id": tid}
        if split_mode:
            body["mode"] = split_mode
        if prompt:
            body["prompt"] = prompt.strip()
        if target_formats:
            body["target_formats"] = list(target_formats)
        if layout:
            body["layout"] = layout
        if keep_texture is not None:
            body["keep_texture"] = bool(keep_texture)
        if connectors is not None:
            body["connectors"] = bool(connectors)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "print-split", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_print_multicolor",
    description=(
        "把带颜色的模型转成多色 3MF 打印文件。style: realistic（需贴图）或 cartoon。"
        "max_colors 1–16。执行前说明消耗。"
    ),
    parameters=obj_schema(
        {
            "input_task_id": {"type": "string"},
            "model_url": {"type": "string"},
            "model_path": {"type": "string"},
            "max_colors": {"type": "integer"},
            "style": {"type": "string", "enum": ["realistic", "cartoon"]},
            "max_depth": {"type": "integer", "description": "3–6，仅 realistic"},
            "printer_brand": {
                "type": "string",
                "enum": [
                    "bambu",
                    "anycubic",
                    "creality",
                    "elegoo",
                    "flashforge",
                    "prusa",
                    "qidi",
                    "snapmaker",
                    "ankermake",
                ],
            },
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_print_multicolor(
    input_task_id: str = "",
    model_url: str = "",
    model_path: str = "",
    max_colors: Optional[int] = None,
    style: str = "",
    max_depth: Optional[int] = None,
    printer_brand: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        body: Dict[str, Any] = {}
        err = _bind_model_source(
            body, input_task_id=input_task_id, model_url=model_url, model_path=model_path
        )
        if err:
            return ToolResult(ok=False, error=err)
        if max_colors is not None:
            body["max_colors"] = int(max_colors)
        if style:
            body["style"] = style
        if max_depth is not None:
            body["max_depth"] = int(max_depth)
        if printer_brand:
            body["printer_brand"] = printer_brand
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "print-multi-color", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_relief",
    description=(
        "由照片生成浮雕模型和深度图。variant=high 更深，low 更浅。"
        "should_generate_model=false 时只出深度图。size_mm 为长边毫米（20–250）。约 20 credits。"
    ),
    parameters=obj_schema(
        {
            "image_url": {"type": "string"},
            "image_path": {"type": "string"},
            "variant": {"type": "string", "enum": ["high", "low"]},
            "should_generate_model": {"type": "boolean"},
            "size_mm": {"type": "number"},
            "carving_mode": {"type": "string", "enum": ["emboss", "engrave"]},
            "carving_depth_mm": {"type": "number"},
            "remove_base": {"type": "boolean"},
            "target_formats": {"type": "array", "items": {"type": "string"}},
            "color_mapping": {"type": "boolean"},
            **_META_SCHEMA,
            **_WAIT_SCHEMA,
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_relief(
    image_url: str = "",
    image_path: str = "",
    variant: str = "",
    should_generate_model: Optional[bool] = None,
    size_mm: Optional[float] = None,
    carving_mode: str = "",
    carving_depth_mm: Optional[float] = None,
    remove_base: Optional[bool] = None,
    target_formats: Optional[List[str]] = None,
    color_mapping: Optional[bool] = None,
    metadata: Optional[Dict[str, Any]] = None,
    wait: bool = False,
    wait_timeout: Optional[float] = None,
) -> ToolResult:
    try:
        if not (image_url or image_path):
            return ToolResult(ok=False, error="需要 image_url 或 image_path")
        body: Dict[str, Any] = {
            "image_url": resolve_image_input(image_url=image_url, image_path=image_path)
        }
        if variant:
            body["variant"] = variant
        if should_generate_model is not None:
            body["should_generate_model"] = bool(should_generate_model)
        if size_mm is not None:
            body["size_mm"] = float(size_mm)
        if carving_mode:
            body["carving_mode"] = carving_mode
        if carving_depth_mm is not None:
            body["carving_depth_mm"] = float(carving_depth_mm)
        if remove_base is not None:
            body["remove_base"] = bool(remove_base)
        if target_formats:
            body["target_formats"] = list(target_formats)
        if color_mapping is not None:
            body["color_mapping"] = bool(color_mapping)
        _stamp_metadata(body, metadata)
        return _create_and_maybe_wait(
            "relief", body, wait=wait, wait_timeout=wait_timeout
        )
    except Exception as e:
        return _err(e)


# ---------------------------------------------------------------------------
# Task lifecycle / download / import
# ---------------------------------------------------------------------------


@tool(
    name="meshy_list_tasks",
    readonly=True,
    description=(
        "列出自己的 Meshy 任务（新的在前）。type 可过滤，如 image-to-3d；省略则全部类型。"
        "page_size 最大 100。"
    ),
    parameters=obj_schema(
        {
            "task_type": {"type": "string", "description": "对应 API 的 type"},
            "page_num": {"type": "integer", "default": 1},
            "page_size": {"type": "integer", "default": 10},
            "sort_by": {"type": "string", "enum": ["-created_at", "+created_at"]},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_list_tasks(
    task_type: str = "",
    page_num: int = 1,
    page_size: int = 10,
    sort_by: str = "",
) -> ToolResult:
    try:
        data = _client().list_tasks(
            task_type=task_type,
            page_num=int(page_num or 1),
            page_size=int(page_size or 10),
            sort_by=sort_by,
        )
        rows = data.get("data") if isinstance(data, dict) else None
        count = len(rows) if isinstance(rows, list) else 0
        return ToolResult(
            ok=True,
            data=data,
            message=f"本页 {count} 条任务，has_more={data.get('has_more') if isinstance(data, dict) else None}",
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_delete_task",
    description="删除一个 Meshy 任务。进行中的任务会返回 409。此操作不可恢复。",
    parameters=obj_schema(
        {"task_id": {"type": "string"}},
        required=["task_id"],
    ),
    category="meshy",
    destructive=True,
    main_thread=False,
)
def meshy_delete_task(task_id: str) -> ToolResult:
    try:
        data = _client().delete_task(task_id)
        return ToolResult(ok=True, data=data, message=f"已删除 Meshy 任务 {task_id}")
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_list_usage",
    readonly=True,
    description=(
        "查询 Meshy 用量记录（默认近 30 天、来源 api）。"
        "start_time / end_time 为 RFC 3339。endpoints、status、sources 为逗号分隔。"
    ),
    parameters=obj_schema(
        {
            "start_time": {"type": "string"},
            "end_time": {"type": "string"},
            "endpoints": {"type": "string"},
            "status": {"type": "string", "enum": ["SUCCEEDED", "FAILED"]},
            "sources": {"type": "string", "description": "api,web,agent"},
            "page_num": {"type": "integer", "default": 1},
            "page_size": {"type": "integer", "default": 10},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_list_usage(
    start_time: str = "",
    end_time: str = "",
    endpoints: str = "",
    status: str = "",
    sources: str = "",
    page_num: int = 1,
    page_size: int = 10,
) -> ToolResult:
    try:
        data = _client().list_usage(
            start_time=start_time,
            end_time=end_time,
            endpoints=endpoints,
            status=status,
            sources=sources,
            page_num=int(page_num or 1),
            page_size=int(page_size or 10),
        )
        return ToolResult(ok=True, data=data, message="已获取 Meshy 用量记录")
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_get_task",
    readonly=True,
    description=(
        "查询 Meshy 任务状态与结果 URL。读取统一走 GET /v2/tasks/{id}。"
        f"kind 用于标注类型，可选: {', '.join(_KIND_ENUM)}。"
    ),
    parameters=obj_schema(
        {
            "kind": {"type": "string", "enum": _KIND_ENUM},
            "task_id": {"type": "string"},
        },
        required=["kind", "task_id"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_get_task(kind: str, task_id: str) -> ToolResult:
    try:
        task, _ = _client().get(kind, task_id)
        summary = summarize_task(task)
        status = summary.get("status")
        return ToolResult(
            ok=True,
            data={"kind": kind, "task": summary},
            message=f"任务 {task_id} 状态={status} progress={summary.get('progress')}",
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_wait_task",
    readonly=True,
    description=(
        "轮询 Meshy 任务直至 SUCCEEDED/FAILED（在工作线程执行，不卡 Maya 主线程）。"
        "成功后返回 model_urls 等，可再 meshy_import_to_maya。"
    ),
    parameters=obj_schema(
        {
            "kind": {"type": "string", "enum": _KIND_ENUM},
            "task_id": {"type": "string"},
            "timeout": {
                "type": "number",
                "description": "秒；默认用配置 meshy.wait_timeout",
            },
            "poll_interval": {"type": "number"},
        },
        required=["kind", "task_id"],
    ),
    category="meshy",
    main_thread=False,
)
def meshy_wait_task(
    kind: str,
    task_id: str,
    timeout: Optional[float] = None,
    poll_interval: Optional[float] = None,
) -> ToolResult:
    try:
        report_tool_progress(
            kind=kind,
            task_id=task_id,
            status="PENDING",
            progress=0,
            message=f"Meshy {kind} 等待中…",
        )
        task = _client().wait(
            kind,
            task_id,
            timeout=timeout,
            poll_interval=poll_interval,
            on_progress=_wait_progress(kind, task_id),
        )
        return ToolResult(
            ok=True,
            data={"kind": kind, "task_id": task_id, "task": summarize_task(task)},
            message=f"Meshy 任务已成功：{task_id}",
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_download_model",
    description=(
        "下载已成功任务的模型文件到本地。可传 task 查询参数，或直接 model_url。"
        "prefer_format 默认 fbx。"
    ),
    parameters=obj_schema(
        {
            "kind": {"type": "string", "enum": _KIND_ENUM},
            "task_id": {"type": "string"},
            "model_url": {"type": "string", "description": "若已有签名 URL 可直接下载"},
            "prefer_format": {
                "type": "string",
                "description": "fbx/glb/obj 等",
            },
            "filename": {"type": "string"},
            "output_dir": {"type": "string"},
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_download_model(
    kind: str = "",
    task_id: str = "",
    model_url: str = "",
    prefer_format: str = "fbx",
    filename: str = "",
    output_dir: str = "",
) -> ToolResult:
    try:
        client = _client()
        fmt = (prefer_format or "fbx").strip().lower()
        url = (model_url or "").strip()
        tid = (task_id or "").strip() or "model"
        if not url:
            if not kind or not task_id:
                return ToolResult(
                    ok=False, error="需要 model_url，或同时提供 kind + task_id"
                )
            task, _ = client.get(kind, task_id)
            if str(task.get("status")) != "SUCCEEDED":
                return ToolResult(
                    ok=False,
                    error=f"任务尚未成功（status={task.get('status')}）",
                    data=summarize_task(task),
                )
            fmt, url = pick_model_url(task, prefer=[fmt, "fbx", "glb", "obj"])
            tid = str(task.get("id") or tid)

        out_dir = Path(output_dir) if output_dir else download_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        name = (filename or "").strip() or f"meshy_{tid}.{fmt}"
        if "." not in name:
            name = f"{name}.{fmt}"
        dest = out_dir / name
        client.download(url, dest)
        return ToolResult(
            ok=True,
            data={"path": str(dest), "format": fmt, "task_id": tid},
            message=f"已下载: {dest}",
        )
    except Exception as e:
        return _err(e)


def _safe_delete_nodes(nodes: List[str]) -> None:
    import maya.cmds as cmds

    for n in nodes:
        if not n or not cmds.objExists(n):
            continue
        try:
            cmds.delete(n)
        except Exception:
            pass


def _file_texture_path(file_node: str) -> str:
    import maya.cmds as cmds

    for attr in ("computedFileTextureNamePattern", "fileTextureName"):
        try:
            val = cmds.getAttr(f"{file_node}.{attr}")
            if val:
                return str(val)
        except Exception:
            continue
    return ""


def _classify_meshy_map(file_node: str, path: str = "") -> Optional[str]:
    """Classify a file node as base_color / metallic / roughness / normal."""
    name = (file_node or "").lower()
    path_l = (path or _file_texture_path(file_node) or "").lower().replace("\\", "/")
    blob = f"{name} {path_l}"
    if any(k in blob for k in ("metallic", "metalness", "_metal")):
        return "metallic"
    if any(k in blob for k in ("roughness", "rough")):
        return "roughness"
    if any(k in blob for k in ("normal", "nrm", "nor_")):
        return "normal"
    if any(
        k in blob
        for k in ("base_color", "basecolor", "albedo", "diffuse", "base colour")
    ):
        return "base_color"
    # Meshy default: texture_0.png (no suffix) = base color
    leaf = path_l.rsplit("/", 1)[-1]
    if leaf.startswith("texture_") and leaf.endswith((".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff")):
        stem = leaf.rsplit(".", 1)[0]
        if "_" not in stem[len("texture_") :]:  # texture_0, texture_1
            return "base_color"
    return None


def _collect_file_nodes_from_shader(shader: str) -> List[str]:
    import maya.cmds as cmds

    found: List[str] = []
    seen = set()
    hist = cmds.listHistory(shader, pruneDagObjects=True) or []
    for n in hist:
        if n in seen or not cmds.objExists(n):
            continue
        seen.add(n)
        try:
            if cmds.nodeType(n) == "file":
                found.append(n)
        except Exception:
            continue
    return found


def _meshes_using_shader(shader: str) -> List[str]:
    """Return mesh shape long names shaded by this shader."""
    import maya.cmds as cmds

    sgs = cmds.listConnections(shader, type="shadingEngine") or []
    meshes: List[str] = []
    for sg in sgs:
        try:
            members = cmds.sets(sg, query=True) or []
        except Exception:
            members = []
        for m in members:
            if not cmds.objExists(m):
                continue
            # Face assign like Mesh.f[0:10] → Mesh
            dag = m.split(".")[0]
            shapes = []
            if cmds.nodeType(dag) == "mesh":
                shapes = [dag]
            else:
                shapes = cmds.listRelatives(dag, shapes=True, type="mesh", fullPath=True) or []
            for s in shapes:
                long_name = cmds.ls(s, long=True) or [s]
                meshes.extend(long_name)
    # unique preserve order
    out: List[str] = []
    seen = set()
    for m in meshes:
        if m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _shader_has_pbr_slots(shader: str) -> bool:
    import maya.cmds as cmds

    if not shader or not cmds.objExists(shader):
        return False
    for attr in ("baseColor", "metalness", "specularRoughness"):
        if not cmds.attributeQuery(attr, node=shader, exists=True):
            return False
    return True


def _force_connect(src: str, dst: str) -> None:
    import maya.cmds as cmds

    try:
        if cmds.isConnected(src, dst):
            return
    except Exception:
        pass
    incoming = cmds.listConnections(dst, s=True, d=False, p=True) or []
    for plug in incoming:
        try:
            cmds.disconnectAttr(plug, dst)
        except Exception:
            pass
    cmds.connectAttr(src, dst, force=True)


def _ensure_place2d(file_node: str) -> str:
    import maya.cmds as cmds

    existing = cmds.listConnections(f"{file_node}.uvCoord", s=True, d=False) or []
    if existing:
        return existing[0]
    place = cmds.shadingNode("place2dTexture", asUtility=True, name=f"{file_node}_place")
    for attr in (
        "coverage",
        "translateFrame",
        "rotateFrame",
        "mirrorU",
        "mirrorV",
        "stagger",
        "wrapU",
        "wrapV",
        "repeatUV",
        "offset",
        "rotateUV",
        "noiseUV",
        "vertexUvOne",
        "vertexUvTwo",
        "vertexUvThree",
        "vertexCameraOne",
    ):
        if cmds.attributeQuery(attr, node=place, exists=True) and cmds.attributeQuery(
            attr, node=file_node, exists=True
        ):
            try:
                cmds.connectAttr(f"{place}.{attr}", f"{file_node}.{attr}", force=True)
            except Exception:
                pass
    cmds.connectAttr(f"{place}.outUV", f"{file_node}.uvCoord", force=True)
    try:
        cmds.connectAttr(f"{place}.outUvFilterSize", f"{file_node}.uvFilterSize", force=True)
    except Exception:
        pass
    return place


def _configure_file_node(file_node: str, *, colorspace: str, data_map: bool) -> None:
    """Force OCIO/color-space and sampling so PBR maps keep authored values."""
    import maya.cmds as cmds

    _ensure_place2d(file_node)
    try:
        cmds.setAttr(f"{file_node}.ignoreColorSpaceFileRules", 1)
    except Exception:
        pass
    try:
        cmds.setAttr(f"{file_node}.colorSpace", colorspace, type="string")
    except Exception:
        pass
    # Meshy grayscale maps store data in RGB; PNG alpha is typically opaque 1.0.
    # Never use alphaIsLuminance=1 as a substitute for reading outColorR.
    try:
        cmds.setAttr(f"{file_node}.alphaIsLuminance", 0)
    except Exception:
        pass
    try:
        cmds.setAttr(f"{file_node}.alphaGain", 1.0)
        cmds.setAttr(f"{file_node}.alphaOffset", 0.0)
    except Exception:
        pass
    if data_map:
        try:
            cmds.setAttr(f"{file_node}.filterType", 0)  # Off — keep texel values
        except Exception:
            pass
        try:
            cmds.setAttr(f"{file_node}.defaultColor", 0.0, 0.0, 0.0, type="double3")
        except Exception:
            pass


def _connect_scalar_map(file_node: str, dest_plug: str) -> str:
    """
    Wire Meshy metallic/roughness maps.

    Meshy ships these as grayscale PNG (PIL mode ``L``). Maya expands them to
    RGB; the authored value lives in ``outColorR``. ``outAlpha`` is usually
    opaque 1.0 — connecting it makes metalness/roughness stuck at 1.
    """
    _configure_file_node(file_node, colorspace="Raw", data_map=True)
    src = f"{file_node}.outColorR"
    _force_connect(src, dest_plug)
    return src


def _connect_normal_map(file_node: str, shader: str) -> str:
    """
    Wire Meshy tangent-space normal map (RGB).

    Verified against Test06 / Test07 sessions:
    - ``aiNormalMap`` → viewport shows black holes / checker (VP2 does not eval it)
    - ``bump2d.bumpValue`` only accepts float; ``outAlpha`` drops XY → blotches
    - ``file.outColor → standardSurface.normalCamera`` keeps full RGB and works
      in both Viewport 2.0 and Arnold for these assets
    - Normal map MUST be Raw (FBX import leaves sRGB → tile blotches)
    """
    _configure_file_node(file_node, colorspace="Raw", data_map=True)
    dest = f"{shader}.normalCamera"
    _force_connect(f"{file_node}.outColor", dest)
    return file_node


def _enable_viewport_textures() -> None:
    import maya.cmds as cmds

    for panel in cmds.getPanel(type="modelPanel") or []:
        try:
            cmds.modelEditor(panel, edit=True, displayTextures=True)
        except Exception:
            pass


def _has_pbr_data_maps(maps: Dict[str, str]) -> bool:
    """True when metallic / roughness / normal maps are present (full Meshy PBR set)."""
    return bool(maps.get("metallic") or maps.get("roughness") or maps.get("normal"))


def _looks_like_meshy_generated_albedo(path_or_name: str) -> bool:
    """
    Meshy text/image-to-3D albedo files are typically texture_0.png / texture_1.png.
    Convert/rig of user assets often keep DCC names like lambert3_baseColor.png —
    those are diffuse-only and must not be force-upgraded to glossy PBR.
    """
    leaf = (path_or_name or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    stem = leaf.rsplit(".", 1)[0] if "." in leaf else leaf
    if stem.startswith("texture_") and stem[len("texture_") :].isdigit():
        return True
    if stem in ("base_color", "basecolor", "albedo"):
        return True
    return False


def _apply_matte_standard_surface(shader: str) -> None:
    """Match lambert-like matte look when no roughness/metallic maps exist."""
    import maya.cmds as cmds

    for attr, value in (
        ("base", 1.0),
        ("metalness", 0.0),
        ("specular", 0.0),
        ("specularRoughness", 0.85),
        ("coat", 0.0),
    ):
        try:
            if cmds.attributeQuery(attr, node=shader, exists=True):
                cmds.setAttr(f"{shader}.{attr}", float(value))
        except Exception:
            pass


def _rebuild_one_meshy_material(
    old_shader: str,
    maps: Dict[str, str],
    meshes: List[str],
) -> Optional[Dict[str, Any]]:
    """Replace Phong-style Meshy FBX material with standardSurface PBR."""
    import maya.cmds as cmds

    if not maps.get("base_color") and not (maps.get("metallic") or maps.get("roughness")):
        return None

    available = set(cmds.listNodeTypes("shader") or [])
    shader_type = "standardSurface" if "standardSurface" in available else "lambert"
    if shader_type == "lambert":
        return None

    base_name = (old_shader or "meshy_mat").split(":")[-1]
    base_name = base_name.replace("MaterialFBXASC046", "meshy_mat_")
    if not base_name.startswith("meshy_"):
        base_name = f"meshy_{base_name}"
    shader = cmds.shadingNode(shader_type, asShader=True, name=f"{base_name}_PBR")
    sg_name = f"{shader}SG"
    if cmds.objExists(sg_name):
        sg_name = f"{shader}_SG"
    sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=sg_name)
    cmds.connectAttr(f"{shader}.outColor", f"{sg}.surfaceShader", force=True)

    wired: Dict[str, Any] = {"shader": shader, "shading_group": sg, "type": shader_type}
    has_data = _has_pbr_data_maps(maps)

    try:
        cmds.setAttr(f"{shader}.base", 1.0)
    except Exception:
        pass

    # Full PBR sets need specular energy; diffuse-only must stay matte.
    # Previous bug: always specular=1.0 + default roughness≈0.2 → black/wet look
    # on convert/rig FBX that only ship a single *_baseColor map.
    if has_data and maps.get("roughness"):
        try:
            cmds.setAttr(f"{shader}.specular", 1.0)
        except Exception:
            pass
        try:
            if cmds.attributeQuery("metalness", node=shader, exists=True):
                cmds.setAttr(f"{shader}.metalness", 0.0)
        except Exception:
            pass
    else:
        _apply_matte_standard_surface(shader)
        wired["matte_defaults"] = True

    base = maps.get("base_color")
    if base and cmds.objExists(base):
        _configure_file_node(base, colorspace="sRGB", data_map=False)
        _force_connect(f"{base}.outColor", f"{shader}.baseColor")
        wired["base_color"] = base
        wired["base_color_plug"] = f"{base}.outColor"

    metal = maps.get("metallic")
    if metal and cmds.objExists(metal) and cmds.attributeQuery("metalness", node=shader, exists=True):
        wired["metallic_plug"] = _connect_scalar_map(metal, f"{shader}.metalness")
        wired["metallic"] = metal

    rough = maps.get("roughness")
    if rough and cmds.objExists(rough) and cmds.attributeQuery(
        "specularRoughness", node=shader, exists=True
    ):
        wired["roughness_plug"] = _connect_scalar_map(rough, f"{shader}.specularRoughness")
        wired["roughness"] = rough
        # Restore specular once roughness map drives the lobe
        try:
            cmds.setAttr(f"{shader}.specular", 1.0)
        except Exception:
            pass

    normal = maps.get("normal")
    if normal and cmds.objExists(normal) and cmds.attributeQuery(
        "normalCamera", node=shader, exists=True
    ):
        wired["normal_node"] = _connect_normal_map(normal, shader)
        wired["normal"] = normal

    # Assign meshes to new SG
    assigned = []
    for mesh in meshes:
        if not cmds.objExists(mesh):
            continue
        try:
            cmds.sets(mesh, edit=True, forceElement=sg)
            assigned.append(mesh)
        except Exception:
            # try parent transform
            try:
                parent = (cmds.listRelatives(mesh, parent=True, fullPath=True) or [None])[0]
                if parent:
                    cmds.sets(parent, edit=True, forceElement=sg)
                    assigned.append(parent)
            except Exception:
                pass
    wired["assigned"] = assigned

    keep_files = {v for v in maps.values() if v}
    old_sg = cmds.listConnections(old_shader, type="shadingEngine") or []
    junk = []
    for n in cmds.listHistory(old_shader, pruneDagObjects=True) or []:
        if n in keep_files or n == old_shader:
            continue
        try:
            nt = cmds.nodeType(n)
        except Exception:
            continue
        if nt in ("bump2d", "setRange", "aiNormalMap", "aiRange"):
            junk.append(n)
    junk.append(old_shader)
    junk.extend(old_sg)
    _safe_delete_nodes(junk)
    return wired


def _create_file_node_for_path(path: str, name: str) -> str:
    import maya.cmds as cmds

    node = cmds.shadingNode("file", asTexture=True, isColorManaged=True, name=name)
    cmds.setAttr(f"{node}.fileTextureName", str(path).replace("\\", "/"), type="string")
    _ensure_place2d(node)
    return node


def _maps_from_fbm_dir(fbm_dir: Path) -> Dict[str, str]:
    """Create file nodes for Meshy texture_0*.png sitting next to the FBX."""
    import maya.cmds as cmds

    maps: Dict[str, str] = {}
    if not fbm_dir.is_dir():
        return maps
    files = sorted(fbm_dir.iterdir(), key=lambda p: p.name.lower())
    for p in files:
        if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff"}:
            continue
        role = _classify_meshy_map("", str(p))
        if not role or role in maps:
            continue
        existing = None
        for fn in cmds.ls(type="file") or []:
            if _file_texture_path(fn).replace("\\", "/").lower() == str(p).replace("\\", "/").lower():
                existing = fn
                break
        maps[role] = existing or _create_file_node_for_path(p, f"meshy_{role}")
    return maps


def _rebuild_meshy_pbr_materials(
    *,
    before_meshes: Optional[set] = None,
    before_shaders: Optional[set] = None,
    fbx_path: str = "",
) -> Dict[str, Any]:
    """
    After FBX import, Maya often demotes Meshy PBR to Phong with wrong map wiring.
    Detect Meshy texture sets and rebuild as standardSurface.
    """
    import maya.cmds as cmds

    before_meshes = before_meshes or set()
    before_shaders = before_shaders or set()
    after_meshes = set(cmds.ls(type="mesh", long=True) or [])
    new_meshes = after_meshes - before_meshes
    if not new_meshes:
        # Fallback: all meshes that look Meshy-shaded
        new_meshes = after_meshes

    # Candidate shaders: newly created, or assigned to new meshes, and not already PBR-complete
    candidates: List[str] = []
    seen = set()

    after_shaders = set(cmds.ls(materials=True) or [])
    for sh in after_shaders - before_shaders:
        if sh not in seen:
            seen.add(sh)
            candidates.append(sh)

    for mesh in new_meshes:
        sgs = cmds.listConnections(mesh, type="shadingEngine") or []
        for sg in sgs:
            shaders = cmds.listConnections(f"{sg}.surfaceShader") or []
            for sh in shaders:
                if sh not in seen:
                    seen.add(sh)
                    candidates.append(sh)

    rebuilt: List[Dict[str, Any]] = []
    skipped: List[str] = []

    for shader in candidates:
        if not cmds.objExists(shader):
            continue
        try:
            stype = cmds.nodeType(shader)
        except Exception:
            continue
        # Skip default / already good PBR
        if shader in ("lambert1", "standardSurface1", "particleCloud1", "shaderGlow1"):
            continue

        files = _collect_file_nodes_from_shader(shader)
        maps: Dict[str, str] = {}
        for fnode in files:
            role = _classify_meshy_map(fnode)
            if role and role not in maps:
                maps[role] = fnode

        # Fill missing roles from the same .fbm folder (sibling textures)
        fbm_roots = set()
        for fnode in files:
            path = _file_texture_path(fnode).replace("\\", "/")
            low = path.lower()
            idx = low.find(".fbm")
            if idx >= 0:
                fbm_roots.add(path[: idx + 4])
        if fbm_roots and len(maps) < 4:
            for fnode in cmds.ls(type="file") or []:
                path = _file_texture_path(fnode).replace("\\", "/")
                if not any(path.startswith(root) or path.lower().startswith(root.lower()) for root in fbm_roots):
                    continue
                role = _classify_meshy_map(fnode, path)
                if role and role not in maps:
                    maps[role] = fnode

        if len(maps) < 2 and fbx_path:
            fbm = Path(fbx_path).with_suffix(".fbm")
            extra = _maps_from_fbm_dir(fbm)
            for role, node in extra.items():
                maps.setdefault(role, node)

        is_legacy = stype in ("phong", "phongE", "blinn", "lambert")
        already_pbr = _shader_has_pbr_slots(shader)
        needs = False
        has_data = _has_pbr_data_maps(maps)
        # Diffuse-only convert/rig FBX (e.g. lambert3_baseColor.png) must NOT be
        # force-upgraded: standardSurface defaults look black/wet vs original lambert.
        # Full Meshy PBR (metal/rough/normal) or Meshy albedo texture_N still rebuild.
        if maps and is_legacy:
            if has_data:
                needs = True
            elif maps.get("base_color"):
                albedo = maps["base_color"]
                albedo_path = _file_texture_path(albedo) if albedo else ""
                if _looks_like_meshy_generated_albedo(albedo_path or albedo):
                    needs = True  # rebuild with matte defaults when no data maps
                else:
                    # Keep original lambert/phong for user-asset convert→rig imports
                    needs = False
            else:
                needs = False
        elif maps and already_pbr:
            try:
                metal_src = cmds.listConnections(
                    f"{shader}.metalness", source=True, plugs=True
                ) or []
            except Exception:
                metal_src = []
            try:
                rough_src = cmds.listConnections(
                    f"{shader}.specularRoughness", source=True, plugs=True
                ) or []
            except Exception:
                rough_src = []
            try:
                nrm_src_nodes = (
                    cmds.listConnections(f"{shader}.normalCamera", source=True) or []
                )
                nrm_types = [
                    cmds.nodeType(n) for n in nrm_src_nodes if cmds.objExists(n)
                ]
            except Exception:
                nrm_types = []
            # Stuck at 1.0 when wired through opaque PNG alpha
            if maps.get("metallic") and (
                not metal_src or any(".outAlpha" in s for s in metal_src)
            ):
                needs = True
            if maps.get("roughness") and (
                not rough_src or any(".outAlpha" in s for s in rough_src)
            ):
                needs = True
            # Meshy normals must be file.outColor → normalCamera (Raw).
            # bump2d/aiNormalMap both produced blotches in Test06/07.
            if maps.get("normal") and (
                not nrm_types
                or any(t in ("bump2d", "aiNormalMap") for t in nrm_types)
            ):
                needs = True
            # FBX often leaves data maps in sRGB
            for role in ("metallic", "roughness", "normal"):
                fnode = maps.get(role)
                if not fnode or not cmds.objExists(fnode):
                    continue
                try:
                    cs = (cmds.getAttr(f"{fnode}.colorSpace") or "").lower()
                except Exception:
                    cs = ""
                if cs and cs not in ("raw", "utility - raw", "scene-linear rec.709-srgb"):
                    if "raw" not in cs:
                        needs = True
        if not needs:
            skipped.append(shader)
            continue

        meshes = _meshes_using_shader(shader)
        if new_meshes:
            meshes = [m for m in meshes if m in new_meshes] or meshes
        if not meshes:
            skipped.append(shader)
            continue

        try:
            info = _rebuild_one_meshy_material(shader, maps, meshes)
        except Exception:
            log.exception("rebuild PBR failed for %s", shader)
            info = None
        if info:
            rebuilt.append(info)

    _enable_viewport_textures()
    return {
        "rebuilt": rebuilt,
        "skipped": skipped,
        "new_mesh_count": len(new_meshes),
    }


def _new_mesh_texture_status(
    before_meshes: set,
) -> Dict[str, Any]:
    """After import, report whether newly added meshes have file textures wired."""
    import maya.cmds as cmds

    after = set(cmds.ls(type="mesh", long=True) or [])
    new_meshes = sorted(after - before_meshes)
    textured = 0
    bare = []
    for mesh in new_meshes:
        if not cmds.objExists(mesh):
            continue
        try:
            if cmds.getAttr(f"{mesh}.intermediateObject"):
                continue
        except Exception:
            pass
        sgs = cmds.listConnections(mesh, type="shadingEngine") or []
        has_file = False
        for sg in sgs:
            shaders = cmds.listConnections(f"{sg}.surfaceShader") or []
            for sh in shaders:
                for fnode in _collect_file_nodes_from_shader(sh):
                    path = _file_texture_path(fnode)
                    if path:
                        has_file = True
                        break
                if has_file:
                    break
            if has_file:
                break
        if has_file:
            textured += 1
        else:
            bare.append(mesh)
    return {
        "new_mesh_count": len(new_meshes),
        "textured_mesh_count": textured,
        "untextured_meshes": bare[:12],
        "has_textures": textured > 0,
    }


def _new_mesh_transforms(before_meshes: set) -> List[str]:
    """Unique transforms for meshes added since ``before_meshes``."""
    import maya.cmds as cmds
    from maya_agent.tools._mesh import transform_of

    after = set(cmds.ls(type="mesh", long=True) or [])
    new_shapes = after - (before_meshes or set())
    out: List[str] = []
    seen = set()
    for shape in sorted(new_shapes):
        tf = transform_of(shape)
        if tf in seen:
            continue
        seen.add(tf)
        out.append(tf)
    return out


def _maybe_prepare_normals(
    before_meshes: set,
    *,
    prepare_normals: bool,
    normal_soften_angle: float,
) -> Optional[Dict[str, Any]]:
    if not prepare_normals:
        return None
    from maya_agent.tools._mesh import unlock_and_soften_meshes

    transforms = _new_mesh_transforms(before_meshes)
    if not transforms:
        return {"processed": 0, "succeeded": 0, "meshes": [], "note": "无新导入网格"}
    return unlock_and_soften_meshes(
        transforms, angle=float(normal_soften_angle), unlock=True
    )


def _import_path_into_maya(
    path: str,
    namespace: str = "",
    *,
    rebuild_pbr: bool = True,
    prepare_normals: bool = False,
    normal_soften_angle: float = 30.0,
) -> ToolResult:
    if not in_maya():
        return ToolResult(ok=False, error="未在 Maya 中运行，无法导入")
    import maya.cmds as cmds

    p = Path(path)
    if not p.is_file():
        return ToolResult(ok=False, error=f"文件不存在: {path}")
    suffix = p.suffix.lower()
    kwargs: Dict[str, Any] = {
        "i": True,
        "ignoreVersion": True,
        "mergeNamespacesOnClash": False,
    }
    # namespace and renamingPrefix (rpr) conflict on some Maya builds when combined.
    ns = (namespace or "").strip()
    if ns:
        kwargs["namespace"] = ns
    else:
        kwargs["rpr"] = "meshy"

    before_meshes = set(cmds.ls(type="mesh", long=True) or [])
    before_shaders = set(cmds.ls(materials=True) or [])

    def _attach_normals(data: Dict[str, Any], msg: str) -> Tuple[Dict[str, Any], str]:
        try:
            normals = _maybe_prepare_normals(
                before_meshes,
                prepare_normals=bool(prepare_normals),
                normal_soften_angle=float(normal_soften_angle),
            )
        except Exception as e:
            log.exception("prepare_normals after import failed")
            data = dict(data)
            data["normals_error"] = str(e)
            return data, f"{msg}；法线准备失败: {e}"
        if normals is None:
            return data, msg
        data = dict(data)
        data["normals"] = normals
        ok_n = int(normals.get("succeeded") or 0)
        total = int(normals.get("processed") or 0)
        if total:
            msg = f"{msg}；已准备法线 unlock+soften×{ok_n}/{total}（angle={normal_soften_angle}）"
        return data, msg

    if suffix == ".fbx":
        if not ensure_plugin("fbxmaya"):
            return ToolResult(ok=False, error="无法加载 fbxmaya 插件")
        kwargs["type"] = "FBX"
        # Leave options unset — passing options="fbx" has caused TypeError on
        # the materials flag with namespace on some Maya locales/builds.
        try:
            import maya.mel as mel

            for cmd in (
                'FBXImportMode -v add',
                'FBXImportMergeAnimationLayers -v false',
                'FBXImportLights -v false',
                'FBXImportCameras -v false',
                'FBXImportGenerateLog -v false',
            ):
                try:
                    mel.eval(cmd)
                except Exception:
                    pass
        except Exception:
            pass
        try:
            nodes = cmds.file(str(p), **kwargs)
        except TypeError as e:
            # Retry with minimal flags (namespace-only imports have hit materials TypeError)
            log.warning("FBX import retry after TypeError: %s", e)
            minimal = {"i": True, "ignoreVersion": True, "type": "FBX"}
            if ns:
                minimal["namespace"] = ns
                minimal["mergeNamespacesOnClash"] = False
            nodes = cmds.file(str(p), **minimal)
        data: Dict[str, Any] = {"imported": nodes, "path": str(p)}
        msg = f"已导入 FBX: {p}"
        if rebuild_pbr:
            try:
                pbr = _rebuild_meshy_pbr_materials(
                    before_meshes=before_meshes,
                    before_shaders=before_shaders,
                    fbx_path=str(p),
                )
                data["pbr"] = pbr
                n = len(pbr.get("rebuilt") or [])
                if n:
                    names = [r.get("shader") for r in pbr["rebuilt"] if r.get("shader")]
                    msg += f"；已自动重建 PBR（standardSurface）×{n}: {', '.join(names)}"
                else:
                    msg += "；未检测到需重建的 Meshy Phong 材质"
            except Exception as e:
                log.exception("PBR rebuild after FBX import failed")
                data["pbr_error"] = str(e)
                msg += f"；PBR 重建失败（几何已导入）: {e}"
        try:
            tex = _new_mesh_texture_status(before_meshes)
            data["texture_status"] = tex
            if tex["new_mesh_count"] and not tex.get("has_textures"):
                msg += (
                    "；⚠ 新导入网格没有可用贴图连接（多为白模）。"
                    "常见原因：送 Meshy 的 FBX/GLB 未嵌入贴图——"
                    "请 export_fbx(embed_textures=true) → meshy_convert → meshy_rig 重做。"
                )
            # Meshy rig often collapses multi-material assets to one map in .fbm
            fbm = p.with_suffix(".fbm")
            if fbm.is_dir():
                imgs = [
                    x.name
                    for x in fbm.iterdir()
                    if x.suffix.lower() in {".png", ".jpg", ".jpeg", ".tga", ".tif", ".tiff"}
                ]
                data["fbm_textures"] = imgs
                if len(imgs) == 1 and tex.get("has_textures"):
                    msg += (
                        f"；⚠ 旁路 .fbm 仅含 1 张贴图（{imgs[0]}）。"
                        "若原资产有多套材质（头/身/发），Meshy 绑骨可能已丢弃其余贴图，"
                        "头部花屏属预期；请把权重拷回原始分件网格，或先烘焙单 atlas。"
                    )
        except Exception as e:
            log.warning("texture status check failed: %s", e)
        data, msg = _attach_normals(data, msg)
        return ToolResult(ok=True, data=data, message=msg)

    if suffix == ".obj":
        ensure_plugin("objExport")
        kwargs.update({"type": "OBJ", "options": "mo=1"})
        nodes = cmds.file(str(p), **kwargs)
        data = {"imported": nodes, "path": str(p)}
        msg = f"已导入 OBJ: {p}"
        data, msg = _attach_normals(data, msg)
        return ToolResult(ok=True, data=data, message=msg)

    if suffix in (".glb", ".gltf"):
        # Maya 通常无原生 glTF；提示用户先 convert/remesh 到 fbx
        return ToolResult(
            ok=False,
            error=(
                f"Maya 无法直接导入 {suffix}。请先用 meshy_convert / meshy_remesh "
                "将 target_formats 设为 [\"fbx\"] 后再导入，或改用 prefer_format=fbx。"
            ),
            data={"path": str(p)},
        )

    # Generic attempt
    try:
        nodes = cmds.file(str(p), **kwargs)
        data = {"imported": nodes, "path": str(p)}
        msg = f"已尝试导入: {p}"
        data, msg = _attach_normals(data, msg)
        return ToolResult(ok=True, data=data, message=msg)
    except Exception as e:
        return ToolResult(ok=False, error=f"导入失败: {e}", data={"path": str(p)})


@tool(
    name="meshy_import_to_maya",
    description=(
        "将 Meshy 成功任务的模型下载并导入当前 Maya 场景（优先 FBX）。"
        "FBX 导入后默认自动把 Meshy 完整 PBR（含 metallic/roughness/normal）从 Phong "
        "重建为 standardSurface：baseColor=sRGB；metallic/roughness 用 outColorR；"
        "法线 file.outColor→normalCamera（Raw）。"
        "仅有一张 *_baseColor / 漫反射贴图的 convert→rig 资产会保留原 lambert/phong，"
        "避免被升成高光 standardSurface 导致发黑发亮。"
        "prepare_normals=true 时对新建网格 unlock 顶点法线并按 angle 软边（默认关闭）。"
        "可传 kind+task_id，或已下载的 file_path。下载在工作线程，导入走主线程。"
    ),
    parameters=obj_schema(
        {
            "kind": {"type": "string", "enum": _KIND_ENUM},
            "task_id": {"type": "string"},
            "file_path": {"type": "string", "description": "已有本地文件则直接导入"},
            "prefer_format": {"type": "string", "default": "fbx"},
            "namespace": {"type": "string"},
            "output_dir": {"type": "string"},
            "rebuild_pbr": {
                "type": "boolean",
                "default": True,
                "description": "FBX 导入后是否自动重建 standardSurface PBR（默认 true）",
            },
            "prepare_normals": {
                "type": "boolean",
                "default": False,
                "description": "导入后对新网格解锁顶点法线并软边（默认 false）",
            },
            "normal_soften_angle": {
                "type": "number",
                "default": 30,
                "description": "prepare_normals 时的软边角度（度）",
            },
        },
    ),
    category="meshy",
    main_thread=False,
)
def meshy_import_to_maya(
    kind: str = "",
    task_id: str = "",
    file_path: str = "",
    prefer_format: str = "fbx",
    namespace: str = "",
    output_dir: str = "",
    rebuild_pbr: bool = True,
    prepare_normals: bool = False,
    normal_soften_angle: float = 30.0,
) -> ToolResult:
    try:
        local = (file_path or "").strip()
        if not local:
            dl = meshy_download_model(
                kind=kind,
                task_id=task_id,
                prefer_format=prefer_format or "fbx",
                output_dir=output_dir,
            )
            if not dl.ok:
                return dl
            local = str((dl.data or {}).get("path") or "")
            if not local:
                return ToolResult(ok=False, error="下载成功但未返回路径")

        return run_on_main_thread(
            lambda: _import_path_into_maya(
                local,
                namespace=namespace,
                rebuild_pbr=bool(rebuild_pbr),
                prepare_normals=bool(prepare_normals),
                normal_soften_angle=float(normal_soften_angle),
            )
        )
    except Exception as e:
        return _err(e)


@tool(
    name="meshy_balance",
    readonly=True,
    description="查询 Meshy 账户积分余额。配置 API Key 后可用来测试连接。",
    parameters=obj_schema({}),
    category="meshy",
    main_thread=False,
)
def meshy_balance() -> ToolResult:
    try:
        data = _client().balance()
        return ToolResult(ok=True, data=data, message="已获取 Meshy 余额")
    except Exception as e:
        return _err(e)
