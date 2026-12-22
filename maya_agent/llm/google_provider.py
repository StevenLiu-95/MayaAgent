"""Google Gemini (Generative Language API) provider."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, Generator, List, Optional, Union

import httpx

from maya_agent.llm.base import (
    BaseProvider,
    ChatMessage,
    ChatResponse,
    StreamChunk,
    ToolCall,
    ToolSpec,
    normalize_usage,
    raise_llm_http_error,
)

# Gemini functionDeclarations.parameters is an OpenAPI Schema subset, not JSON Schema.
# https://docs.cloud.google.com/gemini/platform/models/tools/function-calling
# Unknown names (additionalProperties, default, …) fail the whole request with HTTP 400.
_GEMINI_SCHEMA_KEYS = frozenset(
    {
        "type",
        "nullable",
        "required",
        "format",
        "description",
        "properties",
        "items",
        "enum",
        "anyOf",
        "$ref",
        "$defs",
    }
)


def _transient_transport(exc: BaseException) -> bool:
    """TLS/connection drops. Gemini's SSE stream often closes this way on Windows."""
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if "timeout" in name or "timeout" in text:
        return False
    markers = (
        "eof occurred in violation of protocol",
        "unexpected eof",
        "unexpected_eof",
        "connection reset",
        "connection aborted",
        "server disconnected",
        "incomplete chunked read",
        "peer closed connection",
        "broken pipe",
        "remoteprotocol",
        "ssl",
    )
    if any(m in text or m in name for m in markers):
        return True
    return type(exc).__name__ in {
        "ReadError",
        "WriteError",
        "ConnectError",
        "RemoteProtocolError",
        "CloseError",
        "SSLError",
        "SSLEOFError",
    }


def gemini_parameters(schema: Any) -> Any:
    """Copy a JSON Schema into the subset Gemini accepts. Does not mutate the input."""
    if isinstance(schema, list):
        return [gemini_parameters(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: Dict[str, Any] = {}
    for key, value in schema.items():
        if key not in _GEMINI_SCHEMA_KEYS:
            continue
        if key in ("properties", "$defs") and isinstance(value, dict):
            out[key] = {
                name: gemini_parameters(sub) for name, sub in value.items()
            }
            continue
        if key in ("items", "anyOf"):
            out[key] = gemini_parameters(value)
            continue
        out[key] = value
    return out


class GoogleProvider(BaseProvider):
    name = "google"
    supports_tools = True

    def chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolSpec]] = None,
        stream: bool = False,
    ) -> Union[ChatResponse, Generator[StreamChunk, None, ChatResponse]]:
        system, contents = self._convert(
            messages, include_images=self.supports_vision
        )
        body: Dict[str, Any] = {
            "contents": contents,
            "generationConfig": {
                "temperature": self.temperature,
                "maxOutputTokens": self.max_tokens or 4096,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parameters": gemini_parameters(t.parameters),
                        }
                        for t in tools
                    ]
                }
            ]
        if stream:
            return self._stream(body)
        return self._complete(body)

    def _url(self, stream: bool) -> str:
        action = "streamGenerateContent" if stream else "generateContent"
        url = f"{self.base_url}/models/{self.model}:{action}?key={self.api_key}"
        if stream:
            url += "&alt=sse"
        return url

    def _post_json(self, url: str, body: Dict[str, Any]) -> Dict[str, Any]:
        last: Optional[BaseException] = None
        for attempt in range(2):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    r = client.post(url, json=body)
                if r.status_code >= 400:
                    raise_llm_http_error(
                        r.status_code,
                        r.text,
                        max_tokens=self.max_tokens,
                        model=self.model,
                        provider_label="Gemini",
                    )
                return r.json()
            except RuntimeError:
                raise
            except Exception as e:
                last = e
                if attempt == 0 and _transient_transport(e):
                    time.sleep(0.35)
                    continue
                if _transient_transport(e):
                    raise RuntimeError(
                        "Gemini 连接被中断（TLS 连接意外关闭）。请再发一次；"
                        "若连续出现，可在设置里暂时关闭流式输出。"
                    ) from e
                raise
        raise RuntimeError("Gemini 连接被中断") from last

    def _complete(self, body: Dict[str, Any]) -> ChatResponse:
        return self._parse(self._post_json(self._url(False), body))

    def _stream(self, body: Dict[str, Any]) -> Generator[StreamChunk, None, ChatResponse]:
        content_parts: List[str] = []
        thinking_parts: List[str] = []
        tool_calls: List[ToolCall] = []
        usage: Dict[str, int] = {}
        try:
            with httpx.Client(timeout=self.timeout) as client:
                with client.stream("POST", self._url(True), json=body) as r:
                    if r.status_code >= 400:
                        err = r.read().decode("utf-8", errors="replace")
                        raise_llm_http_error(
                            r.status_code,
                            err,
                            max_tokens=self.max_tokens,
                            model=self.model,
                            provider_label="Gemini",
                        )
                    for line in r.iter_lines():
                        if not line.startswith("data:"):
                            continue
                        raw = line[5:].strip()
                        if not raw:
                            continue
                        try:
                            data = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        partial = self._parse(data)
                        if partial.usage:
                            # Gemini SSE usage is typically cumulative — keep latest
                            usage = dict(partial.usage)
                        if partial.thinking:
                            thinking_parts.append(partial.thinking)
                            yield StreamChunk(thinking=partial.thinking)
                        if partial.content:
                            content_parts.append(partial.content)
                            yield StreamChunk(text=partial.content)
                        for tc in partial.tool_calls:
                            self._take_tool_call(tool_calls, tc)
        except RuntimeError:
            raise
        except Exception as e:
            if not _transient_transport(e):
                raise
            # Nothing reached the UI yet: one non-streaming attempt usually succeeds
            # when Gemini drops the SSE connection before the first event.
            if not content_parts and not thinking_parts and not tool_calls:
                resp = self._complete(body)
                if resp.thinking:
                    yield StreamChunk(thinking=resp.thinking)
                if resp.content:
                    yield StreamChunk(text=resp.content)
                return resp
            return ChatResponse(
                content="".join(content_parts),
                thinking="".join(thinking_parts),
                tool_calls=tool_calls,
                usage=usage,
            )
        return ChatResponse(
            content="".join(content_parts),
            thinking="".join(thinking_parts),
            tool_calls=tool_calls,
            usage=usage,
        )

    @staticmethod
    def _convert(messages: List[ChatMessage], include_images: bool = True):
        system_parts = []
        contents = []
        for m in messages:
            if m.role == "system":
                system_parts.append(m.content)
                continue
            if m.role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": m.name or "tool",
                                    "response": {"result": m.content or ""},
                                }
                            }
                        ],
                    }
                )
                continue
            role = "model" if m.role == "assistant" else "user"
            parts: List[Dict[str, Any]] = []
            text = m.content or ""
            if m.role == "user" and m.images and not include_images:
                text = m._text_for_api(False)
            if text:
                parts.append({"text": text})
            if include_images and m.role == "user":
                for img in m.images or []:
                    if img.data_b64:
                        parts.append(img.to_gemini_part())
            if m.tool_calls:
                for tc in m.tool_calls:
                    fn = tc.get("function") or {}
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    part: Dict[str, Any] = {
                        "functionCall": {
                            "name": fn.get("name") or "",
                            "args": args,
                        }
                    }
                    sig = tc.get("thought_signature") or ""
                    if isinstance(sig, str) and sig:
                        part["thoughtSignature"] = sig
                    parts.append(part)
            if parts:
                contents.append({"role": role, "parts": parts})
        return "\n\n".join(system_parts), GoogleProvider._merge_same_role(contents)

    @staticmethod
    def _take_tool_call(acc: List[ToolCall], tc: ToolCall) -> None:
        """Keep one call when a later SSE chunk only adds the thought signature."""
        if (
            acc
            and tc.thought_signature
            and not acc[-1].thought_signature
            and acc[-1].name == tc.name
            and acc[-1].arguments == tc.arguments
        ):
            acc[-1].thought_signature = tc.thought_signature
            return
        acc.append(tc)

    @staticmethod
    def _merge_same_role(contents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        for msg in contents:
            if merged and merged[-1].get("role") == msg.get("role"):
                prev_parts = list(merged[-1].get("parts") or [])
                prev_parts.extend(msg.get("parts") or [])
                merged[-1] = {"role": msg["role"], "parts": prev_parts}
            else:
                merged.append(dict(msg))
        return merged

    @staticmethod
    def _parse(data: Dict[str, Any]) -> ChatResponse:
        cands = data.get("candidates") or []
        if not cands:
            return ChatResponse(content="", raw=data)
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        texts = []
        thinking_parts = []
        tool_calls = []
        for i, p in enumerate(parts):
            if "text" in p:
                # Gemini thinking models mark thought parts with thought=true
                if p.get("thought"):
                    thinking_parts.append(p["text"])
                else:
                    texts.append(p["text"])
            if "functionCall" in p:
                fc = p["functionCall"]
                sig = (
                    p.get("thoughtSignature")
                    or p.get("thought_signature")
                    or fc.get("thoughtSignature")
                    or fc.get("thought_signature")
                    or ""
                )
                tool_calls.append(
                    ToolCall(
                        id=f"gemini_call_{i}",
                        name=fc.get("name") or "",
                        arguments=json.dumps(fc.get("args") or {}, ensure_ascii=False),
                        thought_signature=sig if isinstance(sig, str) else "",
                    )
                )
        return ChatResponse(
            content="".join(texts),
            thinking="".join(thinking_parts),
            tool_calls=tool_calls,
            raw=data,
            finish_reason=(cands[0].get("finishReason") or ""),
            usage=normalize_usage(data.get("usageMetadata") or {}),
        )
