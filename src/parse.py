"""Parse Claude Code session JSONL transcripts into normalized token records.

Pure, offline, no network. This is the only input to herdr-burn's cost engine.

Schema verified against real transcripts under ``~/.claude/projects/`` (see
``docs/attribution.md``): an assistant record has ``type == "assistant"`` and
carries ``message.model`` plus ``message.usage`` with ``input_tokens``,
``output_tokens``, ``cache_read_input_tokens``, and
``cache_creation_input_tokens``. ``message.usage.cache_creation`` splits the
cache write into ``ephemeral_5m_input_tokens`` and ``ephemeral_1h_input_tokens``
tiers, which are priced differently.
"""
from __future__ import annotations

import json
import os
from typing import Iterable, Iterator, List, Optional


def _int(value) -> int:
    """Coerce a possibly-null / missing / negative token count to a >= 0 int."""
    if value is None:
        return 0
    try:
        n = int(value)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def normalize_record(raw: dict) -> Optional[dict]:
    """Return a normalized token record for an assistant message, else ``None``.

    Non-assistant records, malformed shapes, and assistant records without a
    ``usage`` object all yield ``None`` so callers can ignore them.
    """
    if not isinstance(raw, dict):
        return None
    if raw.get("type") != "assistant":
        return None
    msg = raw.get("message")
    if not isinstance(msg, dict):
        return None
    usage = msg.get("usage")
    if not isinstance(usage, dict):
        return None

    cache_creation = usage.get("cache_creation")
    if not isinstance(cache_creation, dict):
        cache_creation = {}
    write_5m = _int(cache_creation.get("ephemeral_5m_input_tokens"))
    write_1h = _int(cache_creation.get("ephemeral_1h_input_tokens"))
    write_total = _int(usage.get("cache_creation_input_tokens"))
    if write_5m == 0 and write_1h == 0 and write_total > 0:
        # Older transcripts record only the aggregate cache-write count with no
        # tier breakdown. Attribute it to the 5-minute tier (the default cache
        # TTL); this is flagged as an estimate by the cost engine.
        write_5m = write_total

    return {
        "session_id": raw.get("sessionId") or msg.get("id"),
        "ts": raw.get("timestamp"),
        "model": msg.get("model"),
        "message_id": msg.get("id"),
        "request_id": raw.get("requestId"),
        "tok_in": _int(usage.get("input_tokens")),
        "tok_out": _int(usage.get("output_tokens")),
        "tok_cache_read": _int(usage.get("cache_read_input_tokens")),
        "tok_cache_write": write_total if write_total else (write_5m + write_1h),
        "tok_cache_write_5m": write_5m,
        "tok_cache_write_1h": write_1h,
    }


def iter_records(path: str) -> Iterator[dict]:
    """Yield normalized token records from one session JSONL file.

    Tolerates blank lines and malformed JSON (both skipped). A missing file
    yields nothing rather than raising.
    """
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                raw = json.loads(line)
            except json.JSONDecodeError:
                continue
            rec = normalize_record(raw)
            if rec is not None:
                yield rec


def deduplicate(records: Iterable[dict]) -> List[dict]:
    """Drop repeated assistant writes sharing ``(message_id, request_id)``.

    Claude Code can re-emit the same assistant record; counting it twice would
    double-bill the pane. Records with no ``message_id`` are always kept (there
    is nothing stable to key on).
    """
    seen = set()
    out: List[dict] = []
    for rec in records:
        mid = rec.get("message_id")
        if mid is None:
            out.append(rec)
            continue
        key = (mid, rec.get("request_id"))
        if key in seen:
            continue
        seen.add(key)
        out.append(rec)
    return out


def sessions_root() -> str:
    """Directory Claude Code writes per-project session transcripts under."""
    return os.path.join(os.path.expanduser("~"), ".claude", "projects")
