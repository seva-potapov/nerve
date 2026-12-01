"""``/langfuse [on|off]``: say whether Langfuse traces a session, or turn its
switch (``langfuse.sessions: opt_in``). Its text, its data, the web text
route and the Telegram handler, in a chat and in a topic."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from nerve.channels import command_data
from nerve.channels.command_data import CommandRefused
from nerve.channels.command_text import (
    LANGFUSE_CODEX,
    LANGFUSE_DISABLED,
    LANGFUSE_EVERY_SESSION,
    LANGFUSE_USAGE,
    langfuse_switch_text,
    langfuse_text,
)
from nerve.channels.telegram import TelegramChannel
from nerve.commands import commands_for
from nerve.observability import langfuse as lf

URL = "https://lf.example/project/proj-1/sessions/s-1"


@pytest.fixture(autouse=True)
def _langfuse_state():
    saved = (lf._enabled, lf._host, lf._project_id, lf._session_mode, lf._traced_sessions)
    yield
    lf._enabled, lf._host, lf._project_id, lf._session_mode, lf._traced_sessions = saved


def _status(enabled=True, mode="opt_in", project="proj-1"):
    lf._enabled = enabled
    lf._host = "https://lf.example/"
    lf._project_id = project
    lf._session_mode = mode


def _info(**overrides):
    return {"session_id": "s-1", "enabled": True, "mode": "opt_in", "codex": False,
            "traced": False, "url": URL, **overrides}


def test_on_both_surfaces():
    for surface in ("telegram", "web"):
        command = {c.name: c for c in commands_for(surface)}["langfuse"]
        assert command.args == "[on or off]"


def test_text_off_on_and_every_session():
    off = langfuse_text(_info())
    assert off.startswith("Langfuse tracing is off for this session")
    assert "/langfuse on" in off and URL not in off
    on = langfuse_text(_info(traced=True))
    assert on.startswith("Langfuse tracing is on for this session")
    assert on.endswith(f"Its traces: {URL}")
    assert langfuse_text(_info(mode="all", url=None)) == LANGFUSE_EVERY_SESSION


def test_text_disabled_and_codex():
    assert langfuse_text(_info(enabled=False, traced=True)) == LANGFUSE_DISABLED
    assert langfuse_text(_info(codex=True)) == LANGFUSE_CODEX


def test_switch_text():
    assert "from its next turn" in langfuse_switch_text(True)
    assert "are dropped" in langfuse_switch_text(False)


@pytest.mark.asyncio
async def test_info_from_the_session_row(db):
    _status()
    await db.create_session("s-1", metadata={"langfuse_trace": True}, actor=None)
    await db.create_session("s-2", actor=None)
    await db.create_session("s-3", backend="codex", actor=None)
    engine = SimpleNamespace(db=db)

    on = await command_data.langfuse_info(engine, "s-1")
    assert on == {"session_id": "s-1", "enabled": True, "mode": "opt_in",
                  "codex": False, "traced": True, "url": URL}
    assert (await command_data.langfuse_info(engine, "s-2"))["traced"] is False
    assert (await command_data.langfuse_info(engine, "s-3"))["codex"] is True
    assert await command_data.langfuse_info(engine, "gone") is None

    _status(project=None)
    assert (await command_data.langfuse_info(engine, "s-1"))["url"] is None


@pytest.fixture
def routes_app(bypass_auth, monkeypatch, db):
    from nerve.gateway.auth import require_auth
    from nerve.gateway.routes import commands as routes

    engine = SimpleNamespace(db=db)
    monkeypatch.setattr(routes, "get_deps", lambda: SimpleNamespace(engine=engine, db=db))
    monkeypatch.setattr(routes, "get_config", lambda: SimpleNamespace(timezone="UTC"))
    app = FastAPI()
    app.include_router(routes.router)
    bypass_auth(app)
    app.dependency_overrides[require_auth] = lambda: None
    return app


@pytest.mark.asyncio
async def test_the_text_route(routes_app, db):
    _status()
    await db.create_session("s-1", metadata={"langfuse_trace": True}, actor=None)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=routes_app), base_url="http://t") as c:
        r = await c.get("/api/commands/langfuse/text", params={"session_id": "s-1"})
        assert r.status_code == 200
        assert r.json()["text"].startswith("Langfuse tracing is on for this session")
        assert (await c.get("/api/commands/langfuse/text", params={"session_id": "gone"})).status_code == 404
        assert (await c.get("/api/commands/langfuse/text")).status_code == 404


# --------------------------------------------------------------------------- #
#  Telegram                                                                    #
# --------------------------------------------------------------------------- #

def _channel(info, *, sessions=None):
    """A channel whose router knows two sessions: the chat's and a topic's."""
    sessions = {"telegram:42": "s-1"} if sessions is None else sessions
    ch = TelegramChannel.__new__(TelegramChannel)
    ch._touch = lambda: None
    ch._is_authorized = lambda _uid: True
    ch._topics_enabled = lambda: True
    infos = {"s-1": info} if "enabled" in info else info   # one info, or one per session
    ch.router = SimpleNamespace(
        get_last_session=AsyncMock(side_effect=lambda key: sessions.get(key)),
        langfuse_info=AsyncMock(side_effect=lambda sid: infos.get(sid)),
        update_session=AsyncMock(),
    )
    return ch


def _upd(text, thread_id=None):
    message = SimpleNamespace(
        text=text, reply_text=AsyncMock(), reply_to_message=None, message_id=99,
        is_topic_message=thread_id is not None, message_thread_id=thread_id,
    )
    update = SimpleNamespace(
        effective_user=SimpleNamespace(id=1),
        effective_chat=SimpleNamespace(id=42, type="supergroup", is_forum=True),
        message=message,
    )
    return update, message


def _said(message):
    return message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_telegram_shows_the_state():
    ch = _channel(_info(traced=True))
    update, message = _upd("/langfuse")
    await ch._handle_langfuse(update, None)
    assert _said(message).startswith("Langfuse tracing is on for this session")
    ch.router.update_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_telegram_turns_it_on_and_off():
    ch = _channel(_info())
    update, message = _upd("/langfuse on")
    await ch._handle_langfuse(update, None)
    ch.router.update_session.assert_awaited_once_with("s-1", {"langfuse_trace": True})
    assert _said(message) == langfuse_switch_text(True)

    ch = _channel(_info(traced=True))
    update, message = _upd("/langfuse OFF")
    await ch._handle_langfuse(update, None)
    ch.router.update_session.assert_awaited_once_with("s-1", {"langfuse_trace": False})
    assert _said(message) == langfuse_switch_text(False)


@pytest.mark.asyncio
async def test_telegram_in_a_topic_acts_on_the_topics_session():
    infos = {"s-main": _info(session_id="s-main"), "s-topic": _info(session_id="s-topic")}
    ch = _channel(infos, sessions={"telegram:42": "s-main", "telegram:42:7": "s-topic"})
    update, message = _upd("/langfuse on", thread_id=7)

    await ch._handle_langfuse(update, None)

    ch.router.get_last_session.assert_awaited_once_with("telegram:42:7")
    ch.router.update_session.assert_awaited_once_with("s-topic", {"langfuse_trace": True})


@pytest.mark.asyncio
async def test_telegram_already_and_usage():
    ch = _channel(_info(traced=True))
    update, message = _upd("/langfuse on")
    await ch._handle_langfuse(update, None)
    assert _said(message) == "Already on."
    update, message = _upd("/langfuse maybe")
    await ch._handle_langfuse(update, None)
    assert _said(message) == LANGFUSE_USAGE
    ch.router.update_session.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("info, said", [
    (_info(enabled=False), LANGFUSE_DISABLED),
    (_info(codex=True), LANGFUSE_CODEX),
    (_info(mode="all", url=None), LANGFUSE_EVERY_SESSION),
])
async def test_telegram_has_no_switch_to_turn(info, said):
    ch = _channel(info)
    update, message = _upd("/langfuse on")
    await ch._handle_langfuse(update, None)
    assert _said(message) == said
    ch.router.update_session.assert_not_awaited()


@pytest.mark.asyncio
async def test_telegram_refusal_and_no_session():
    ch = _channel(_info())
    ch.router.update_session = AsyncMock(side_effect=CommandRefused("Session not found"))
    update, message = _upd("/langfuse on")
    await ch._handle_langfuse(update, None)
    assert _said(message) == "Session not found"

    ch = _channel(_info(), sessions={})
    update, message = _upd("/langfuse on")
    await ch._handle_langfuse(update, None)
    assert _said(message) == "No active session."
