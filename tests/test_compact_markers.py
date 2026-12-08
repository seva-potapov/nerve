"""Compactions in the chat: the ``compact`` block that the engine stores where
the runtime compacted, and ``GET /api/sessions/{id}/compactions/{uuid}/summary``,
which reads the summary from the runtime's transcript only when asked.

Transcripts here are synthetic, in the CLI's shape: a ``compact_boundary``
line whose ``compactMetadata.preservedSegment.anchorUuid`` names the
``isCompactSummary`` line after it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from nerve.agent.backends import events as ev
from nerve.agent.backends.claude import _encode_project_dir
from nerve.agent.compact_summary import compact_block, read_compact_summary, strip_preamble
from nerve.agent.engine import AgentEngine, _TurnState
from nerve.agent.streaming import broadcaster
from nerve.config import NerveConfig

SID = "s-cmp1"
PREAMBLE = (
    "This session is being continued from a previous conversation that ran out "
    "of context. The summary below covers the earlier portion of the conversation."
)
REMINDER = (
    "<system-reminder>\n<tools-used-before-summary>Bash, Read</tools-used-before-summary>\n"
    "</system-reminder>\n"
)
BODY_1 = "Summary:\n1. Primary Request and Intent:\n   The fake request of the test."


def _boundary(uuid: str, *, anchor: str | None = None, trigger: str = "auto",
              pre: int = 991000, post: int = 25000) -> dict:
    meta: dict = {"trigger": trigger, "preTokens": pre, "postTokens": post, "durationMs": 33000}
    if anchor:
        meta["preservedSegment"] = {"headUuid": "h", "anchorUuid": anchor, "tailUuid": "t"}
    return {
        "type": "system", "subtype": "compact_boundary", "uuid": uuid,
        "timestamp": "2026-12-01T10:00:00.000Z", "compactMetadata": meta,
    }


def _summary(uuid: str, text: str, *, as_list: bool = False) -> dict:
    content: object = [{"type": "text", "text": text}] if as_list else text
    return {
        "type": "user", "uuid": uuid, "isCompactSummary": True,
        "message": {"role": "user", "content": content},
    }


def _transcript_lines() -> list[dict]:
    return [
        {"type": "user", "uuid": "u-0", "message": {"role": "user", "content": "hello"}},
        # An earlier compaction: its summary comes before the one asked for.
        _boundary("cb-0", anchor="sum-0"),
        _summary("sum-0", "Summary:\nthe earlier one"),
        {"type": "assistant", "uuid": "a-1", "message": {"role": "assistant", "content": "cb-1 mentioned"}},
        # The compaction asked for: a summary line that is not its anchor comes
        # first, so only the anchor finds the right one.
        _boundary("cb-1", anchor="sum-1"),
        _summary("sum-x", "Summary:\nnot the anchored one"),
        _summary("sum-1", f"{PREAMBLE}\n\n{REMINDER}{BODY_1}"),
        # No anchor: the first summary after the boundary.
        _boundary("cb-2", trigger="manual", pre=400, post=600),
        _summary("sum-2", f"{PREAMBLE}\n\nSummary:\nthe third one", as_list=True),
    ]


def _write(path: Path, lines: list[dict]) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    return str(path)


# --------------------------------------------------------------------------- #
#  The block and the transcript                                                #
# --------------------------------------------------------------------------- #


def test_the_block_of_a_boundary_has_its_figures_and_uuid():
    data = {
        "type": "system", "subtype": "compact_boundary", "uuid": "cb-9",
        "compact_metadata": {"trigger": "auto", "pre_tokens": 991000, "post_tokens": 25000,
                             "duration_ms": 33000, "preserved_segment": {"anchor_uuid": "x"}},
    }
    assert compact_block(data) == {
        "type": "compact", "trigger": "auto", "pre_tokens": 991000,
        "post_tokens": 25000, "duration_ms": 33000, "uuid": "cb-9",
    }


def test_a_boundary_without_figures_keeps_none():
    assert compact_block({}) == {
        "type": "compact", "trigger": None, "pre_tokens": None,
        "post_tokens": None, "duration_ms": None, "uuid": None,
    }


def test_a_sub_agents_boundary_has_no_block():
    assert compact_block({"uuid": "cb-9", "parent_tool_use_id": "toolu_A"}) is None


def test_the_summary_is_the_boundarys_anchor(tmp_path):
    path = _write(tmp_path / "t.jsonl", _transcript_lines())
    found = read_compact_summary(path, "cb-1")
    assert found == {
        "uuid": "cb-1", "summary": BODY_1, "trigger": "auto",
        "pre_tokens": 991000, "post_tokens": 25000, "duration_ms": 33000,
        "timestamp": "2026-12-01T10:00:00.000Z",
    }


def test_without_an_anchor_the_summary_is_the_first_after_the_boundary(tmp_path):
    path = _write(tmp_path / "t.jsonl", _transcript_lines())
    found = read_compact_summary(path, "cb-2")
    assert found is not None
    assert (found["summary"], found["trigger"]) == ("Summary:\nthe third one", "manual")
    assert (found["pre_tokens"], found["post_tokens"]) == (400, 600)


def test_an_unknown_or_malformed_id_has_no_summary(tmp_path):
    path = _write(tmp_path / "t.jsonl", _transcript_lines())
    # "a-1" and "u-0" are uuids of other lines; "sum-1" is a summary's.
    for compact_id in ("cb-404", "a-1", "u-0", "sum-1", "", 'cb-1"', "x" * 65):
        assert read_compact_summary(path, compact_id) is None


def test_a_boundary_with_no_summary_after_it_has_none(tmp_path):
    path = _write(tmp_path / "t.jsonl", [_boundary("cb-1", anchor="sum-1")])
    assert read_compact_summary(path, "cb-1") is None


def test_the_preamble_and_tool_block_are_left_out():
    assert strip_preamble(f"{PREAMBLE}\n\n{REMINDER}{BODY_1}") == BODY_1
    assert strip_preamble(f"{PREAMBLE}\n\n{BODY_1}") == BODY_1
    # Text that does not start with the preamble stays as it is.
    assert strip_preamble(BODY_1) == BODY_1
    assert strip_preamble(f"Intro\n{REMINDER}{BODY_1}") == f"Intro\n{REMINDER}{BODY_1}"


# --------------------------------------------------------------------------- #
#  The engine: the block in a turn                                             #
# --------------------------------------------------------------------------- #


def _boundary_event(uuid: str = "cb-1", **extra) -> ev.SystemEvent:
    return ev.SystemEvent("compact_boundary", {
        "type": "system", "subtype": "compact_boundary", "uuid": uuid,
        "compact_metadata": {"trigger": "auto", "pre_tokens": 991000,
                             "post_tokens": 25000, "duration_ms": 33000},
        **extra,
    })


BLOCK_1 = {
    "type": "compact", "trigger": "auto", "pre_tokens": 991000,
    "post_tokens": 25000, "duration_ms": 33000, "uuid": "cb-1",
}


@pytest.fixture
def sent():
    events: list[dict] = []

    async def _listen(_sid, msg):
        events.append(msg)

    return events, _listen


@pytest.mark.asyncio
async def test_a_compaction_in_a_turn_is_a_block_at_its_place(sent):
    events, listen = sent
    engine = AgentEngine.__new__(AgentEngine)
    st = _TurnState()
    await broadcaster.register(SID, "cmp-test", listen)
    try:
        await engine._process_agent_event(SID, ev.TextDelta(text="before"), st)
        await engine._process_agent_event(SID, _boundary_event(), st)
        await engine._process_agent_event(SID, ev.TextDelta(text="after"), st)
    finally:
        await broadcaster.unregister(SID, "cmp-test")
    assert st.ordered_blocks == [
        {"type": "text", "content": "before"}, BLOCK_1, {"type": "text", "content": "after"},
    ]
    assert st.full_response_text == "beforeafter"
    assert [m for m in events if m["type"] == "compact"] == [{**BLOCK_1, "session_id": SID}]


@pytest.mark.asyncio
async def test_a_sub_agents_compaction_is_not_the_conversations(sent):
    events, listen = sent
    engine = AgentEngine.__new__(AgentEngine)
    st = _TurnState()
    await broadcaster.register(SID, "cmp-test", listen)
    try:
        await engine._process_agent_event(
            SID, _boundary_event(parent_tool_use_id="toolu_A"), st,
        )
    finally:
        await broadcaster.unregister(SID, "cmp-test")
    assert st.ordered_blocks == []
    assert [m for m in events if m["type"] == "compact"] == []


class _EventClient:
    """A live runtime whose turn yields ``events`` (normalized)."""

    native_session_id = "native-1"
    model = "claude-test"

    def __init__(self, events: list):
        self.events = events

    async def connect(self) -> None:
        pass

    async def start_turn(self, turn) -> None:
        pass

    async def receive_turn(self):
        for event in self.events:
            yield event

    async def interrupt(self, *, cancel_queued: bool = False) -> None:
        pass

    def is_alive(self) -> bool:
        return True

    async def disconnect(self, timeout: float = 5.0) -> None:
        pass

    def try_receive_idle_events(self):
        return None

    def buffer_used(self) -> int:
        return 0


@pytest.mark.asyncio
async def test_a_turn_stores_its_compaction_with_the_reply(db, tmp_path, sent):
    events, listen = sent
    workspace = tmp_path / "ws"
    workspace.mkdir()
    engine = AgentEngine(NerveConfig.from_dict({
        "workspace": str(workspace), "agent": {"backend": "claude"},
    }), db)
    await engine.sessions.get_or_create(SID, source="web", backend="claude", actor=None)
    client = _EventClient([
        ev.TextDelta(text="Reading the logs."),
        _boundary_event(),
        ev.TextDelta(text="Done."),
        ev.TurnCompleted(native_session_id="native-1", usage=ev.NormalizedUsage()),
    ])

    async def _client(sid, source, model, **kw):
        engine.sessions.set_client(sid, client)
        return client

    engine._get_or_create_client = _client
    await broadcaster.register(SID, "cmp-test", listen)
    try:
        out = await engine.run(SID, "go on", source="web", channel="web", actor=None)
    finally:
        await broadcaster.unregister(SID, "cmp-test")
    assert out == "Reading the logs.Done."
    user, reply = await db.get_messages(SID)
    assert reply["role"] == "assistant" and reply["content"] == "Reading the logs.Done."
    assert reply["blocks"] == [
        {"type": "text", "content": "Reading the logs."}, BLOCK_1, {"type": "text", "content": "Done."},
    ]
    types = [m["type"] for m in events]
    assert types.index("compact") < types.index("done")


# --------------------------------------------------------------------------- #
#  The route                                                                   #
# --------------------------------------------------------------------------- #


@pytest_asyncio.fixture
async def api(db, tmp_path, bypass_auth, monkeypatch):
    from nerve.gateway.auth import require_auth
    from nerve.gateway.routes import _deps as deps_module
    from nerve.gateway.routes.session_context import router

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    workspace = tmp_path / "ws"
    workspace.mkdir()
    cfg = NerveConfig.from_dict({"workspace": str(workspace), "agent": {"backend": "claude"}})
    engine = AgentEngine(cfg, db)
    monkeypatch.setattr(deps_module, "_deps", deps_module.RouteDeps(engine=engine, db=db))
    await engine.sessions.get_or_create(SID, source="web", backend="claude", actor=None)
    await db.update_session_fields(SID, {"sdk_session_id": "native-1"})
    projects = home / ".claude" / "projects" / _encode_project_dir(os.path.realpath(workspace))

    def transcript(native_id: str, lines: list[dict]) -> str:
        return _write(projects / f"{native_id}.jsonl", lines)

    app = FastAPI()
    app.include_router(router)
    bypass_auth(app)
    app.dependency_overrides[require_auth] = lambda: db.system_actor
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://nerve-test",
    ) as client:
        yield SimpleNamespace(client=client, engine=engine, db=db, transcript=transcript)


def _url(session_id: str, compact_id: str) -> str:
    return f"/api/sessions/{session_id}/compactions/{compact_id}/summary"


def _code(response: httpx.Response) -> str:
    assert response.status_code == 404
    return response.json()["detail"]["code"]


@pytest.mark.asyncio
async def test_the_route_reads_the_summary_from_the_transcript(api):
    api.transcript("native-1", _transcript_lines())
    response = await api.client.get(_url(SID, "cb-1"))
    assert response.status_code == 200
    assert response.json() == {
        "session_id": SID, "uuid": "cb-1", "summary": BODY_1, "trigger": "auto",
        "pre_tokens": 991000, "post_tokens": 25000, "duration_ms": 33000,
        "timestamp": "2026-12-01T10:00:00.000Z",
    }


@pytest.mark.asyncio
async def test_an_unknown_compaction_is_404_not_found(api):
    api.transcript("native-1", _transcript_lines())
    assert _code(await api.client.get(_url(SID, "cb-404"))) == "not_found"
    assert _code(await api.client.get(_url(SID, "not%20an%20id"))) == "not_found"


@pytest.mark.asyncio
async def test_a_session_with_no_transcript_is_404_no_transcript(api):
    # The history file is gone.
    assert _code(await api.client.get(_url(SID, "cb-1"))) == "no_transcript"
    # No conversation yet.
    await api.db.update_session_fields(SID, {"sdk_session_id": None})
    assert _code(await api.client.get(_url(SID, "cb-1"))) == "no_transcript"


@pytest.mark.asyncio
async def test_a_codex_session_has_no_transcript(api):
    from nerve.agent.backends.codex.backend import CodexBackend

    assert not hasattr(CodexBackend, "transcript_path")
    api.transcript("native-1", _transcript_lines())
    await api.db.update_session_fields(SID, {"backend": "codex"})
    assert _code(await api.client.get(_url(SID, "cb-1"))) == "no_transcript"


@pytest.mark.asyncio
async def test_an_unknown_session_is_404(api):
    response = await api.client.get(_url("s-none", "cb-1"))
    assert _code(response) == "session_not_found"


@pytest.mark.asyncio
async def test_a_fork_reads_the_conversation_it_was_forked_from(api):
    api.transcript("native-1", _transcript_lines())
    # Before its first turn the fork has only its source.
    await api.db.create_session(
        "s-fork1", source="web", backend="claude", actor=None,
        fork_source_native_id="native-1",
    )
    response = await api.client.get(_url("s-fork1", "cb-1"))
    assert response.status_code == 200 and response.json()["summary"] == BODY_1

    # After it, its own conversation, which lacks the parent's compaction;
    # the parent session has it.
    api.transcript("native-fork2", [{"type": "user", "uuid": "f-1", "message": {"content": "x"}}])
    await api.db.create_session(
        "s-fork2", source="web", backend="claude", actor=None, parent_session_id=SID,
    )
    await api.db.update_session_fields("s-fork2", {"sdk_session_id": "native-fork2"})
    response = await api.client.get(_url("s-fork2", "cb-1"))
    assert response.status_code == 200 and response.json()["summary"] == BODY_1
    assert _code(await api.client.get(_url("s-fork2", "cb-404"))) == "not_found"


# --------------------------------------------------------------------------- #
#  The divider of a Compact is no reply                                        #
# --------------------------------------------------------------------------- #


@pytest.mark.asyncio
async def test_a_channel_reply_ignores_the_compact_event():
    from nerve.channels.base import ChannelCapability, ChannelConstraints
    from nerve.channels.stream_adapter import StreamAdapter

    channel = MagicMock()
    channel.capabilities = ChannelCapability.SEND_TEXT
    channel.constraints = ChannelConstraints(max_message_length=4000, supports_message_edit=False)
    channel.format_response = lambda text: text
    channel.send = AsyncMock()
    adapter = StreamAdapter(channel, "C1", SID)
    await adapter.on_event(SID, {**BLOCK_1, "session_id": SID})
    await adapter.on_event(SID, {"type": "done"})
    channel.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_memory_leaves_out_the_divider(tmp_path, monkeypatch):
    from nerve import paths
    from nerve.memory.memu_bridge import MemUBridge

    monkeypatch.setattr(paths, "nerve_path", lambda name: tmp_path / name)
    monkeypatch.setattr(paths, "ensure_nerve_home", lambda: None)
    bridge = MemUBridge.__new__(MemUBridge)
    bridge._available = True
    bridge._metrics = MagicMock()
    bridge.memorize_file = AsyncMock(return_value=True)
    bridge._resolve_event_dates = AsyncMock()
    bridge._audit = AsyncMock()
    divider = {"role": "assistant", "content": "", "blocks": [BLOCK_1]}

    assert await bridge.memorize_conversation(SID, [divider]) is False
    bridge.memorize_file.assert_not_awaited()

    assert await bridge.memorize_conversation(SID, [
        {"role": "user", "content": "compact it"}, divider,
        {"role": "assistant", "content": "ok"},
    ]) is True
    (path,) = bridge.memorize_file.await_args.args[:1]
    entries = json.loads(Path(path).read_text())
    assert [e["content"] for e in entries] == ["compact it", "ok"]


@pytest.mark.asyncio
async def test_the_title_context_skips_the_divider(db):
    await db.create_session("s-t1", actor=None)
    await db.add_message("s-t1", "user", "the ask", actor=None)
    await db.add_message("s-t1", "assistant", "the answer", actor=None)
    await db.add_message("s-t1", "assistant", "", blocks=[BLOCK_1], actor=None)
    assert await db.get_title_context("s-t1") == ("the ask", "the answer")
