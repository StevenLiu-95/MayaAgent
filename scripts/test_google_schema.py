"""Gemini tool schemas drop JSON Schema keywords other providers still use."""
import sys
import types
from pathlib import Path

httpx = types.ModuleType("httpx")
_captured = {}


class _FakeResponse:
    status_code = 200
    text = ""

    def json(self):
        return {}


class _FakeClient:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, json=None, **kwargs):
        _captured["body"] = json
        return _FakeResponse()


httpx.Client = _FakeClient
sys.modules["httpx"] = httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from maya_agent.llm.base import ChatMessage, ToolCall, ToolSpec
from maya_agent.llm.google_provider import GoogleProvider, gemini_parameters
from maya_agent.tools.registry import obj_schema

raw = obj_schema(
    {
        "name": {"type": "string", "default": ""},
        "tags": {
            "type": "array",
            "items": {"type": "string"},
            "default": [],
        },
        "meta": {
            "type": "object",
            "description": "自由键值",
            "additionalProperties": {"type": "string"},
        },
    },
    required=["name"],
)
cleaned = gemini_parameters(raw)
assert raw["additionalProperties"] is False
assert raw["properties"]["name"]["default"] == ""
assert "additionalProperties" not in cleaned
assert cleaned["type"] == "object"
assert cleaned["required"] == ["name"]
assert cleaned["properties"]["name"] == {"type": "string"}
assert "default" not in cleaned["properties"]["tags"]
assert cleaned["properties"]["tags"]["items"] == {"type": "string"}
assert "additionalProperties" not in cleaned["properties"]["meta"]
assert cleaned["properties"]["meta"]["description"] == "自由键值"

spec = ToolSpec(name="ping", description="ping", parameters=raw)
provider = GoogleProvider("k", "https://example.invalid", "gemini-3.5-flash-lite")
try:
    provider.chat([], tools=[spec], stream=False)
except Exception:
    pass

decl = _captured["body"]["tools"][0]["functionDeclarations"][0]
assert decl["parameters"] == cleaned
assert spec.parameters is raw
assert spec.to_openai()["function"]["parameters"]["additionalProperties"] is False

parsed = GoogleProvider._parse(
    {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "functionCall": {
                                "name": "search_tools",
                                "args": {"query": "IK"},
                            },
                            "thoughtSignature": "sig-1",
                        }
                    ]
                }
            }
        ]
    }
)
assert parsed.tool_calls[0].thought_signature == "sig-1"
assert parsed.tool_calls[0].name == "search_tools"

msg = ChatMessage(
    role="assistant",
    content="",
    tool_calls=[
        {
            "id": "gemini_call_0",
            "type": "function",
            "function": {
                "name": "search_tools",
                "arguments": '{"query": "IK"}',
            },
            "thought_signature": "sig-1",
        }
    ],
)
_system, contents = GoogleProvider._convert([msg])
part = contents[0]["parts"][0]
assert part["thoughtSignature"] == "sig-1"
assert part["functionCall"]["name"] == "search_tools"
openai_call = msg.to_openai()["tool_calls"][0]
assert "thought_signature" not in openai_call
assert openai_call["function"]["name"] == "search_tools"

plain = ChatMessage(
    role="assistant",
    content="",
    tool_calls=[
        {
            "id": "c1",
            "type": "function",
            "function": {"name": "ping", "arguments": "{}"},
        }
    ],
)
assert "thought_signature" not in plain.to_openai()["tool_calls"][0]
_system, plain_contents = GoogleProvider._convert([plain])
assert "thoughtSignature" not in plain_contents[0]["parts"][0]

acc = []
GoogleProvider._take_tool_call(
    acc, ToolCall(id="a", name="search_tools", arguments="{}")
)
GoogleProvider._take_tool_call(
    acc,
    ToolCall(id="b", name="search_tools", arguments="{}", thought_signature="sig-2"),
)
assert len(acc) == 1 and acc[0].thought_signature == "sig-2"

import maya_agent.llm.google_provider as gp

gp.time.sleep = lambda *_a, **_k: None
_posts = {"n": 0, "urls": []}


class _SSL(Exception):
    pass


class _StreamCtx:
    status_code = 200

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_lines(self):
        raise _SSL("EOF occurred in violation of protocol (_ssl.c:1002)")


class _OkResp:
    status_code = 200
    text = ""

    def json(self):
        return {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": "先查工具",
                                "functionCall": {
                                    "name": "search_tools",
                                    "args": {"query": "IK"},
                                },
                                "thoughtSignature": "sig-fb",
                            }
                        ]
                    }
                }
            ]
        }


class _RetryClient:
    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, method, url, json=None, **kwargs):
        _posts["urls"].append(url)
        return _StreamCtx()

    def post(self, url, json=None, **kwargs):
        _posts["n"] += 1
        _posts["urls"].append(url)
        if _posts["n"] == 1:
            raise _SSL("EOF occurred in violation of protocol (_ssl.c:1002)")
        return _OkResp()


httpx.Client = _RetryClient
gen = provider.chat(
    [ChatMessage(role="user", content="做一条骨骼链")], stream=True
)
chunks = []
while True:
    try:
        chunks.append(next(gen))
    except StopIteration as stop:
        final = stop.value
        break
assert any(getattr(c, "text", "") == "先查工具" for c in chunks)
assert final.tool_calls[0].name == "search_tools"
assert final.tool_calls[0].thought_signature == "sig-fb"
assert _posts["n"] == 2
assert any("streamGenerateContent" in u for u in _posts["urls"])
assert any(":generateContent?" in u for u in _posts["urls"])
print("OK")
