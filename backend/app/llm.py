"""Thin async client for the per-role llama-server instances. models.url() starts a role's server on
first use, so callers never need to know whether a model is loaded."""
import base64
import json
import re
from collections.abc import AsyncIterator

import httpx

from . import engines, runtime
from .config import ROLES, SNAPDRAGON
from .models import active, url

_http = httpx.AsyncClient(timeout=httpx.Timeout(600, connect=5))
NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}
THINK_ROOM = 2048   # extra max_tokens for a structured call to a model that can't stop thinking (#18)
_THINK = re.compile(r"\A\s*<think>.*?(</think>\s*|\Z)", re.S)


def supports(role: str, cap: str) -> bool:
    """Whether the role's model has an engines.CAPS capability; features that need one ask here (#18)."""
    return active(role).can(cap)


def strip_thinking(text: str) -> str:
    """The answer without the <think>…</think> block a model that can't stop thinking writes first. An unclosed
    block (the reply is still being written, or ran out of tokens) is all thinking."""
    return _THINK.sub("", text, count=1)


def parse_json(text: str) -> dict:
    """The first JSON object in a reply, for servers that can't be held to a schema: models wrap it in prose or
    code fences. Raises ValueError if there's none."""
    text = strip_thinking(text)
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = json.JSONDecoder().raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    raise ValueError(f"no JSON object in the reply: {text[:200]!r}")


async def structured(role: str, messages: list[dict], name: str, schema: dict, max_tokens: int) -> dict:
    """A reply that is a JSON object following schema. Servers that support json_schema are held to it; others
    are shown the schema in the prompt, and their reply is parsed leniently, with one retry."""
    if not supports(role, "think_off"):
        max_tokens += THINK_ROOM
    if supports(role, "json_schema"):
        return json.loads(strip_thinking(await chat(role, messages, max_tokens=max_tokens, **NO_THINK, response_format={
            "type": "json_schema", "json_schema": {"name": name, "schema": schema}})))
    hint = f"\n\nReply with only a JSON object that follows this JSON schema, nothing else:\n{json.dumps(schema)}"
    messages = [{**messages[0], "content": messages[0]["content"] + hint}, *messages[1:]]
    for attempt in range(2):
        try:
            return parse_json(await chat(role, messages, max_tokens=max_tokens, **NO_THINK))
        except ValueError:
            if attempt:
                raise


def image_part(data: bytes, mime: str = "image/jpeg") -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}


async def chat(role: str, messages: list[dict], **params) -> str:
    return (await complete(role, messages, **params))["content"] or ""


async def complete(role: str, messages: list[dict], **params) -> dict:
    """One non-streamed reply as a message dict, including any tool_calls."""
    if SNAPDRAGON:
        from . import npu
        return await npu.complete(active(role), messages, **params)
    body, headers = engines.prepare(active(role), {"messages": messages, "temperature": 0, **params})
    r = await _http.post(f"{await url(role)}/chat/completions", json=body, headers=headers)
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return {**msg, "content": strip_thinking(msg.get("content") or "")}


async def complete_stream(role: str, messages: list[dict], **params) -> AsyncIterator[dict]:
    """complete(), but the reply is yielded while it is being written: the same dict, growing, and whole at the
    last yield. A tool call's arguments arrive as unfinished JSON text."""
    if SNAPDRAGON:
        yield await complete(role, messages, **params)
        return
    msg, raw = {"content": "", "tool_calls": []}, ""
    body, headers = engines.prepare(active(role), {"messages": messages, "temperature": 0, "stream": True, **params})
    async with _http.stream("POST", f"{await url(role)}/chat/completions", json=body, headers=headers) as r:
        if r.is_error:
            await r.aread()
            r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            delta = (json.loads(line[6:]).get("choices") or [{}])[0].get("delta") or {}
            raw += delta.get("content") or ""
            msg["content"] = strip_thinking(raw)
            for d in delta.get("tool_calls") or []:
                while len(msg["tool_calls"]) <= d.get("index", 0):
                    msg["tool_calls"].append({"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                call, fn = msg["tool_calls"][d.get("index", 0)], d.get("function") or {}
                call["id"] = d.get("id") or call["id"]
                call["function"]["name"] += fn.get("name") or ""
                call["function"]["arguments"] += fn.get("arguments") or ""
            yield msg
    yield msg


async def chat_stream(messages: list[dict], **params) -> AsyncIterator[str]:
    if SNAPDRAGON:
        from . import npu
        images = any(isinstance(m.get("content"), list) and any(p.get("type") == "image_url" for p in m["content"]) for m in messages)
        role = "vision" if images else "assistant"
        async for event in npu.events(active(role), {"op": "chat", "messages": messages,
                                                   "params": {"temperature": .3, **params}, "stream": True}):
            if event["type"] == "token":
                yield event["text"]
        return
    body, headers = engines.prepare(active("assistant"),
                                    {"messages": messages, "stream": True, "temperature": 0.3, **NO_THINK, **params})
    raw, sent = "", 0   # what the server wrote, and how much of the answer without thinking was yielded
    async with _http.stream("POST", f"{await url('assistant')}/chat/completions", json=body, headers=headers) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            raw += ((json.loads(line[6:]).get("choices") or [{}])[0].get("delta") or {}).get("content") or ""
            start = raw.lstrip()
            if not start or (len(start) < len("<think>") and "<think>".startswith(start)):
                continue   # might still become a <think> block: wait for more
            answer = strip_thinking(raw)
            if len(answer) > sent:
                yield answer[sent:]
                sent = len(answer)
    if len(answer := strip_thinking(raw)) > sent:   # a short reply that looked like the start of <think>
        yield answer[sent:]


async def embed(texts: list[str], query: bool = False) -> list[list[float]]:
    spec = active("embed")
    if SNAPDRAGON:
        from . import npu
        return await npu.embed(spec, texts, query)
    prefix = spec.query_prefix if query else spec.doc_prefix
    body, headers = engines.prepare(spec, {"input": [prefix + t for t in texts]})
    r = await _http.post(f"{await url('embed')}/embeddings", json=body, headers=headers)
    r.raise_for_status()
    return [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]


def status() -> dict[str, str]:
    """Per role: running (loaded now) | ready (downloaded, starts on demand) | missing."""
    up = runtime.running()
    if SNAPDRAGON:
        from . import npu
        up.update(npu.running())
    return {r: "running" if up.get(r) else "ready" if active(r).downloaded else "missing" for r in ROLES}
