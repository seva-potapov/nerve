"""Session titles in the runtime's own session list (``agent.native_titles``).

The Claude backend writes a session's title into the CLI's history file as
the ``custom-title`` entry ``/rename`` writes; the engine does it after each
turn and whenever the title changes.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from types import SimpleNamespace

import pytest
import pytest_asyncio
from claude_agent_sdk import get_session_info

from nerve.agent.backends import claude as claude_backend
from nerve.agent.backends.base import BackendCapabilities
from nerve.agent.backends.claude import ClaudeBackend
from nerve.agent.backends.events import NormalizedUsage, TextDelta, TurnCompleted
from nerve.agent.engine import AgentEngine
from nerve.config import NerveConfig

NATIVE = "6f1d2c3b-4a5e-4f60-8a7b-9c0d1e2f3a4b"
OLD_NS = 1_700_000_000 * 10**9  # 2023-11-14, long before any test runs


def _history(tmp_path, monkeypatch, entries: list[dict]) -> tuple[ClaudeBackend, str, str]:
    """A ClaudeBackend on a host whose CLI keeps the conversation NATIVE
    with *entries*. Returns it with the cwd and the history file's path."""
    ws = tmp_path / "ws"
    ws.mkdir()
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    project = home / ".claude" / "projects" / re.sub(
        r"[^a-zA-Z0-9]", "-", os.path.realpath(str(ws)),
    )
    project.mkdir(parents=True)
    path = project / f"{NATIVE}.jsonl"
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    os.utime(path, ns=(OLD_NS, OLD_NS))
    backend = ClaudeBackend(SimpleNamespace(config=lambda: SimpleNamespace()))
    return backend, str(ws), str(path)


def _prompt(text: str = "<session-context>\nmemories\n</session-context>\n\nhello") -> dict:
    return {
        "type": "user", "sessionId": NATIVE, "uuid": "u1", "parentUuid": None,
        "isSidechain": False, "timestamp": "2026-11-01T00:00:00.000Z",
        "message": {"role": "user", "content": text},
    }


def _last_entry(path: str) -> dict:
    with open(path) as f:
        return json.loads(f.read().splitlines()[-1])


# ---------------------------------------------------------------------------
# Claude backend: the custom-title entry
# ---------------------------------------------------------------------------


def test_writes_the_entry_that_rename_writes(tmp_path, monkeypatch):
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])

    assert backend.write_native_title(NATIVE, ws, "  Fix the flaky test  ") is True

    assert _last_entry(path) == {
        "type": "custom-title", "customTitle": "Fix the flaky test", "sessionId": NATIVE,
    }
    assert get_session_info(NATIVE, directory=ws).custom_title == "Fix the flaky test"


def test_keeps_the_modification_time(tmp_path, monkeypatch):
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    size = os.stat(path).st_size

    backend.write_native_title(NATIVE, ws, "Old conversation")

    st = os.stat(path)
    assert st.st_size > size
    assert st.st_mtime_ns == OLD_NS


def test_leaves_the_time_when_someone_else_wrote_meanwhile(tmp_path, monkeypatch):
    """A CLI that appends between the stat and the rename made the file new
    for real: its time stays."""
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    real_rename = claude_backend.rename_session

    def rename_while_the_cli_writes(native_id, title, directory=None):
        with open(path, "a") as f:
            f.write(json.dumps({"type": "last-prompt", "sessionId": native_id}) + "\n")
        real_rename(native_id, title, directory=directory)

    monkeypatch.setattr(claude_backend, "rename_session", rename_while_the_cli_writes)

    assert backend.write_native_title(NATIVE, ws, "Busy conversation") is True
    assert os.stat(path).st_mtime_ns != OLD_NS


def test_writes_nothing_when_the_name_is_current(tmp_path, monkeypatch):
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    backend.write_native_title(NATIVE, ws, "Same name")
    size = os.stat(path).st_size

    assert backend.write_native_title(NATIVE, ws, "Same name") is False
    assert os.stat(path).st_size == size


def test_a_new_name_wins(tmp_path, monkeypatch):
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    backend.write_native_title(NATIVE, ws, "First name")

    assert backend.write_native_title(NATIVE, ws, "Second name") is True
    assert get_session_info(NATIVE, directory=ws).custom_title == "Second name"


def test_writes_again_when_the_cli_wrote_an_older_name_last(tmp_path, monkeypatch):
    """A CLI that re-appends the name it cached earlier leaves that name
    last; the next write puts the session's name back."""
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    backend.write_native_title(NATIVE, ws, "New name")
    with open(path, "a") as f:
        f.write(json.dumps({"type": "custom-title", "customTitle": "Stale name", "sessionId": NATIVE}) + "\n")

    assert backend.write_native_title(NATIVE, ws, "New name") is True
    assert _last_entry(path)["customTitle"] == "New name"


def test_no_history_file_writes_nothing(tmp_path, monkeypatch):
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    other = "0f1e2d3c-4b5a-4968-8776-655443322110"

    assert backend.write_native_title(other, ws, "Nobody's name") is False
    assert not os.path.exists(os.path.join(os.path.dirname(path), f"{other}.jsonl"))


def test_an_empty_title_writes_nothing(tmp_path, monkeypatch):
    backend, ws, path = _history(tmp_path, monkeypatch, [_prompt()])
    size = os.stat(path).st_size

    assert backend.write_native_title(NATIVE, ws, "   ") is False
    assert os.stat(path).st_size == size


def test_the_saved_cost_is_still_read_after_a_name(tmp_path, monkeypatch):
    """Nerve reads the CLI's last cost entry from the end of the history;
    a name written after it must not hide it."""
    backend, ws, _ = _history(tmp_path, monkeypatch, [
        _prompt(), {"type": "cost-state", "totalCostUSD": 1.25, "sessionId": NATIVE},
    ])

    backend.write_native_title(NATIVE, ws, "Costly conversation")

    assert backend.cost_counter_start(NATIVE, ws) == 1.25


# ---------------------------------------------------------------------------
# Session store: the title hook
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_title_change_calls_the_hook_once(db):
    await db.create_session("s1", title="Start", source="web", actor=None)
    calls: list[str] = []
    db.on_title_changed = calls.append

    await db.update_session_title("s1", "Renamed")
    await db.update_session_title("s1", "Renamed")
    await db.change_session_fields("s1", {"starred": 1})

    assert calls == ["s1"]


@pytest.mark.asyncio
async def test_a_failing_hook_does_not_fail_the_write(db):
    await db.create_session("s1", title="Start", source="web", actor=None)

    def broken(_session_id: str) -> None:
        raise RuntimeError("boom")

    db.on_title_changed = broken

    assert await db.update_session_title("s1", "Renamed") is True
    assert (await db.get_session("s1"))["title"] == "Renamed"


@pytest.mark.asyncio
async def test_get_native_thread(db):
    await db.create_session("s1", source="web", actor=None)
    assert await db.get_native_thread("claude", "s1") is None

    await db.bind_native_thread("claude", NATIVE, "s1")

    assert await db.get_native_thread("claude", "s1") == NATIVE
    assert await db.get_native_thread("codex", "s1") is None


# ---------------------------------------------------------------------------
# Engine: when the title is written
# ---------------------------------------------------------------------------


class _RecordingBackend:
    name = "claude"

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def write_native_title(self, native_id: str, cwd: str, title: str) -> bool:
        self.calls.append((native_id, cwd, title))
        return True


@pytest_asyncio.fixture
async def engine(tmp_path, db):
    config = NerveConfig.from_dict({
        "workspace": str(tmp_path / "ws"),
        "agent": {"backend": "claude"},
        "codex": {"home_dir": str(tmp_path / "codex-home")},
    })
    config.workspace.mkdir(parents=True, exist_ok=True)
    engine = AgentEngine(config, db)
    engine._backends["claude"] = _RecordingBackend()
    yield engine
    for session_id in list(engine._idle_watchers):
        engine._stop_idle_watcher(session_id)


async def _settle(engine: AgentEngine) -> None:
    while engine._title_tasks:
        await asyncio.gather(*list(engine._title_tasks))


@pytest.mark.asyncio
async def test_a_renamed_session_names_its_conversation(engine, db):
    await db.create_session("s1", title="Start", source="web", actor=None)
    await db.bind_native_thread("claude", NATIVE, "s1")

    await db.update_session_title("s1", "Renamed", source="manual")
    await _settle(engine)

    assert engine._backends["claude"].calls == [
        (NATIVE, str(engine.config.workspace), "Renamed"),
    ]


class _TurnClient:
    """A runtime process whose one turn starts the conversation NATIVE."""

    model = "claude-test"
    resume_dropped = False

    def __init__(self) -> None:
        self._native = None

    @property
    def native_session_id(self):
        return self._native

    async def connect(self):
        pass

    async def start_turn(self, turn):
        pass

    async def receive_turn(self):
        self._native = NATIVE
        yield TextDelta(text="reply")
        yield TurnCompleted(
            native_session_id=NATIVE, native_turn_id="turn-1",
            usage=NormalizedUsage.from_anthropic({"input_tokens": 10, "output_tokens": 5}),
            total_cost_usd=0.01,
        )

    async def interrupt(self, **kw):
        pass

    def is_alive(self):
        return True

    async def disconnect(self, timeout: float = 5.0):
        pass

    def try_receive_idle_events(self):
        return None

    def buffer_used(self):
        return 0


class _TurnBackend(_RecordingBackend):
    capabilities = BackendCapabilities(supports_idle_stream=False, supports_cache_ttl=False)

    def default_model(self, source):
        return "claude-test"

    def excluded_tools(self):
        return set()

    def validate_resume_target(self, native_id, cwd):
        return True

    async def create_client(self, spec):
        return _TurnClient()


@pytest.mark.asyncio
async def test_a_new_conversation_gets_the_title_when_its_first_turn_ends(engine, db):
    backend = engine._backends["claude"] = _TurnBackend()
    engine.config.agent.outcome_titles = False  # no model call for a title here
    await engine.sessions.get_or_create(
        "chat", title="First words...", source="web", backend="claude", actor=None,
    )

    await engine.run("chat", "hello", source="web", channel="web", actor=None)
    await _settle(engine)

    assert (NATIVE, str(engine.config.workspace), "First words...") in backend.calls


@pytest.mark.asyncio
async def test_the_session_cwd_is_used(engine, db, tmp_path):
    await db.create_session("s1", title="Start", source="web", actor=None)
    await db.update_session_fields("s1", {"cwd": str(tmp_path / "repo")})
    await db.bind_native_thread("claude", NATIVE, "s1")

    engine._schedule_native_title("s1")
    await _settle(engine)

    assert engine._backends["claude"].calls == [(NATIVE, str(tmp_path / "repo"), "Start")]


@pytest.mark.asyncio
async def test_nothing_is_written_without_a_conversation(engine, db):
    await db.create_session("s1", title="Start", source="web", actor=None)

    await db.update_session_title("s1", "Renamed")
    await _settle(engine)

    assert engine._backends["claude"].calls == []


@pytest.mark.asyncio
async def test_switched_off_writes_nothing(engine, db):
    engine.config.agent.native_titles = False
    await db.create_session("s1", title="Start", source="web", actor=None)
    await db.bind_native_thread("claude", NATIVE, "s1")

    await db.update_session_title("s1", "Renamed")
    engine._schedule_native_title("s1")
    await _settle(engine)

    assert engine._backends["claude"].calls == []


@pytest.mark.asyncio
async def test_a_backend_without_names_is_skipped(engine, db):
    engine._backends["claude"] = SimpleNamespace(name="claude")
    await db.create_session("s1", title="Start", source="web", actor=None)
    await db.bind_native_thread("claude", NATIVE, "s1")

    await db.update_session_title("s1", "Renamed")
    await _settle(engine)  # no exception, nothing to call


@pytest.mark.asyncio
async def test_a_failing_write_is_logged_not_raised(engine, db, caplog):
    class _Broken(_RecordingBackend):
        def write_native_title(self, native_id, cwd, title):
            raise OSError("disk full")

    engine._backends["claude"] = _Broken()
    await db.create_session("s1", title="Start", source="web", actor=None)
    await db.bind_native_thread("claude", NATIVE, "s1")

    await db.update_session_title("s1", "Renamed")
    await _settle(engine)

    assert "disk full" in caplog.text
