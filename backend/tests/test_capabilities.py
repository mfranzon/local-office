"""Features keep working on a server that lacks a capability (#18): no json_schema, no tools, thinking that can't
be turned off. HTTP is mocked."""
import asyncio
import json

import httpx
import pytest

from app import agent, llm, mcp, skills
from app.models import Spec


def server(*caps):
    return Spec("assistant", "http://127.0.0.1:8080/v1", "", provider="server", engine="generic", caps=caps)


@pytest.fixture
def on(monkeypatch):
    """Makes the assistant a server with the given capabilities."""
    def use(*caps):
        monkeypatch.setattr(llm, "active", lambda role: server(*caps))
    return use


def replies(monkeypatch, *texts, seen=None):
    it = iter(texts)

    async def fake_chat(role, messages, **params):
        if seen is not None:
            seen.append((messages, params))
        return next(it)
    monkeypatch.setattr(llm, "chat", fake_chat)


@pytest.mark.parametrize("text,answer", [
    ("Hello", "Hello"),
    ("<think>the user wants a greeting</think>\n\nHello", "Hello"),
    ("  <think>\nhmm\n</think>Hello <think>kept</think>", "Hello <think>kept</think>"),
    ("<think>still thinking when the tokens ran out", ""),
])
def test_thinking_is_taken_out_of_the_answer(text, answer):
    assert llm.strip_thinking(text) == answer


@pytest.mark.parametrize("text", [
    '{"skill": "none"}',
    'Sure! Here it is:\n```json\n{"skill": "none"}\n```',
    '<think>{"skill": "weekly-brief"} maybe?</think>{"skill": "none"}',
    'The {braces} come first, then {"skill": "none"} and {"skill": "other"}',
])
def test_the_first_json_object_is_read_from_a_loose_reply(text):
    assert llm.parse_json(text) == {"skill": "none"}


def test_a_reply_without_json_is_an_error():
    with pytest.raises(ValueError, match="no JSON object"):
        llm.parse_json("I can't help with that.")


SCHEMA = {"type": "object", "properties": {"skill": {"type": "string"}}, "required": ["skill"]}
ASK = [{"role": "system", "content": "Pick a skill."}, {"role": "user", "content": "hi"}]


def test_servers_with_json_schema_are_held_to_it(on, monkeypatch):
    on("think_off", "json_schema")
    seen = []
    replies(monkeypatch, '{"skill": "none"}', seen=seen)
    assert asyncio.run(llm.structured("assistant", ASK, "route", SCHEMA, max_tokens=40)) == {"skill": "none"}
    messages, params = seen[0]
    assert params["response_format"]["json_schema"] == {"name": "route", "schema": SCHEMA}
    assert params["max_tokens"] == 40 and messages == ASK


def test_without_json_schema_the_schema_goes_in_the_prompt_with_one_retry(on, monkeypatch):
    on("think_off")
    seen = []
    replies(monkeypatch, "Let me think.", 'Here: {"skill": "none"}', seen=seen)
    assert asyncio.run(llm.structured("assistant", ASK, "route", SCHEMA, max_tokens=40)) == {"skill": "none"}
    assert len(seen) == 2
    messages, params = seen[0]
    assert "response_format" not in params
    assert messages[0]["content"].startswith("Pick a skill.") and json.dumps(SCHEMA) in messages[0]["content"]
    assert ASK[0]["content"] == "Pick a skill."   # the caller's messages are left alone

    replies(monkeypatch, "no", "still no")
    with pytest.raises(ValueError):
        asyncio.run(llm.structured("assistant", ASK, "route", SCHEMA, max_tokens=40))


def test_a_model_that_keeps_thinking_gets_room_for_a_structured_reply(on, monkeypatch):
    on("json_schema")
    seen = []
    replies(monkeypatch, '<think>easy</think>{"skill": "none"}', seen=seen)
    assert asyncio.run(llm.structured("assistant", ASK, "route", SCHEMA, max_tokens=40)) == {"skill": "none"}
    assert seen[0][1]["max_tokens"] == 40 + llm.THINK_ROOM


def test_without_tools_nothing_is_routed_to_a_skill(on, monkeypatch, tmp_path):
    on("think_off", "json_schema")
    monkeypatch.setattr(llm, "chat", lambda *a, **k: pytest.fail("no routing call without tools"))
    skill = skills.Skill("weekly-brief", "Summarize the week.", "...", tmp_path, builtin=True)
    assert asyncio.run(agent.route("brief me on this week", [skill])) is None


def test_the_router_works_without_json_schema(on, monkeypatch, tmp_path):
    on("think_off", "tools")
    monkeypatch.setattr(mcp, "summary", lambda: "")   # no connected services
    replies(monkeypatch, 'I would pick {"skill": "weekly-brief"}.')
    skill = skills.Skill("weekly-brief", "Summarize the week.", "...", tmp_path, builtin=True)
    assert asyncio.run(agent.route("brief me on this week", [skill])) is skill


def stream(monkeypatch, chunks, plain=None):
    """A server answering with these content chunks, streamed (or plain, not streamed)."""
    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if not body.get("stream"):
            return httpx.Response(200, json={"choices": [{"message": {"content": plain}}]})
        events = [{"choices": [{"delta": {"content": c}}]} for c in chunks]
        return httpx.Response(200, text="".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n")

    async def url(role):
        return "http://127.0.0.1:8080/v1"
    monkeypatch.setattr(llm, "_http", httpx.AsyncClient(transport=httpx.MockTransport(respond)))
    monkeypatch.setattr(llm, "url", url)
    monkeypatch.setattr(llm, "SNAPDRAGON", False)


async def collect(gen):
    return [x async for x in gen]


@pytest.mark.parametrize("chunks,answer", [
    (["<th", "ink>plan", " the answer</th", "ink>\n", "Due ", "on Friday."], "Due on Friday."),
    (["Due ", "on Friday."], "Due on Friday."),
    (["<"], "<"),                                  # a reply that only looked like the start of <think>
    (["\n", "<think>plan</think>", "Hello"], "Hello"),   # whitespace before <think> is held back too
])
def test_streamed_answers_leave_the_thinking_out(on, monkeypatch, chunks, answer):
    on("json_schema", "tools")
    stream(monkeypatch, chunks)
    tokens = asyncio.run(collect(llm.chat_stream([{"role": "user", "content": "when?"}])))
    assert "".join(tokens) == answer and "think" not in "".join(tokens)


def test_tool_runs_get_answers_without_thinking(on, monkeypatch):
    on("json_schema", "tools")
    stream(monkeypatch, ["<think>hmm</think>", "Done."], plain="<think>hmm</think>Done.")
    ask = [{"role": "user", "content": "go"}]
    assert asyncio.run(llm.complete("assistant", ask))["content"] == "Done."
    async def copies():   # complete_stream yields the same dict, growing
        return [dict(d) async for d in llm.complete_stream("assistant", ask)]
    drafts = asyncio.run(copies())
    assert drafts[-1]["content"] == "Done." and all("think" not in d["content"] for d in drafts)
