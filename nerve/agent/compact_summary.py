"""Compactions in the chat: the marker block, and the summary on demand.

When the Claude CLI compacts a conversation (on its own near the context
limit, or for Compact), it sends a ``compact_boundary`` system frame. The
engine stores a ``compact`` block for it at its place in the turn
(:func:`compact_block`). The summary that replaced the history is not
stored: the CLI writes it into its transcript, after a boundary line with
the same ``uuid``, and :func:`read_compact_summary` reads it from there when
someone asks for it (``GET /api/sessions/{id}/compactions/{uuid}/summary``).
"""

from __future__ import annotations

import json
import re
from typing import Any

COMPACT_BLOCK = "compact"

# What a compaction id may look like before it is searched for in a file:
# the CLI's uuids, and nothing that could end a JSON string.
_COMPACT_ID = re.compile(r"[A-Za-z0-9-]{1,64}")

# The CLI's fixed first line of a summary, and the block of tool names it
# puts before the summary itself. Both are for the model, not for a reader
# (Markdown would also drop the block and the lines that follow it).
_PREAMBLE = "This session is being continued from a previous conversation"
_LEADING_REMINDER = re.compile(r"\A\s*<system-reminder>.*?</system-reminder>[ \t]*\n?", re.S)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return None


def compact_block(data: dict[str, Any]) -> dict[str, Any] | None:
    """The chat block of a ``compact_boundary`` frame, or None when a
    sub-agent compacted its own conversation (``parent_tool_use_id``)."""
    if data.get("parent_tool_use_id"):
        return None
    meta = data.get("compact_metadata")
    if not isinstance(meta, dict):
        meta = {}
    trigger = meta.get("trigger")
    uuid = data.get("uuid")
    return {
        "type": COMPACT_BLOCK,
        "trigger": trigger if isinstance(trigger, str) and trigger else None,
        "pre_tokens": _int_or_none(meta.get("pre_tokens")),
        "post_tokens": _int_or_none(meta.get("post_tokens")),
        "duration_ms": _int_or_none(meta.get("duration_ms")),
        "uuid": uuid if isinstance(uuid, str) and uuid else None,
    }


def valid_compact_id(compact_id: str) -> bool:
    return bool(_COMPACT_ID.fullmatch(compact_id or ""))


def _summary_text(entry: dict[str, Any]) -> str:
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return ""


def strip_preamble(text: str) -> str:
    """The summary without the CLI's fixed first line and the tool-name
    block that follows it."""
    first, sep, rest = text.partition("\n")
    if first.startswith(_PREAMBLE):
        text = rest if sep else ""
    text = _LEADING_REMINDER.sub("", text, count=1)
    return text.strip("\n")


def _anchor_of(boundary: dict[str, Any]) -> str | None:
    meta = boundary.get("compactMetadata")
    if not isinstance(meta, dict):
        return None
    for key in ("preservedSegment", "preservedMessages"):
        part = meta.get(key)
        if isinstance(part, dict) and isinstance(part.get("anchorUuid"), str):
            return part["anchorUuid"]
    return None


def _loads(line: str) -> dict[str, Any] | None:
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def read_compact_summary(path: str, compact_id: str) -> dict[str, Any] | None:
    """The summary of the compaction ``compact_id`` in the CLI transcript
    at ``path``, or None when the transcript has no such compaction or no
    summary after it.

    The summary is the line whose uuid the boundary names as its anchor
    (``compactMetadata.preservedSegment.anchorUuid``); without one, the
    first ``isCompactSummary`` line after the boundary. Lines are parsed
    only when they contain the text being looked for, so a 40 MB
    transcript takes a fraction of a second.
    """
    if not valid_compact_id(compact_id):
        return None
    needle = f'"{compact_id}"'
    boundary: dict[str, Any] | None = None
    anchor: str | None = None
    fallback: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if boundary is None:
                if needle not in line or "compact_boundary" not in line:
                    continue
                entry = _loads(line)
                if (
                    entry is not None
                    and entry.get("type") == "system"
                    and entry.get("subtype") == "compact_boundary"
                    and entry.get("uuid") == compact_id
                ):
                    boundary = entry
                    anchor = _anchor_of(entry)
                continue
            if "isCompactSummary" not in line:
                continue
            if anchor is not None and f'"{anchor}"' not in line and fallback is not None:
                continue
            entry = _loads(line)
            if entry is None or not entry.get("isCompactSummary"):
                continue
            if anchor is not None and entry.get("uuid") == anchor:
                summary = entry
                break
            if fallback is None:
                fallback = entry
                if anchor is None:
                    break
    summary = summary or fallback
    if boundary is None or summary is None:
        return None
    meta = boundary.get("compactMetadata")
    if not isinstance(meta, dict):
        meta = {}
    trigger = meta.get("trigger")
    return {
        "uuid": compact_id,
        "summary": strip_preamble(_summary_text(summary)),
        "trigger": trigger if isinstance(trigger, str) and trigger else None,
        "pre_tokens": _int_or_none(meta.get("preTokens")),
        "post_tokens": _int_or_none(meta.get("postTokens")),
        "duration_ms": _int_or_none(meta.get("durationMs")),
        "timestamp": boundary.get("timestamp") if isinstance(boundary.get("timestamp"), str) else None,
    }
