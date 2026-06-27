"""File-based chat logging for debugging."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from . import config

_LOCK = threading.Lock()
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _safe_case_id(case_id: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("_", case_id or "unknown").strip("._")
    return cleaned or "unknown"


def _record(
    case_id: str,
    event_type: str,
    *,
    role: Optional[str] = None,
    content: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    ts: Optional[float] = None,
) -> Dict[str, Any]:
    ts = time.time() if ts is None else ts
    item: Dict[str, Any] = {
        "ts": ts,
        "timestamp_utc": datetime.fromtimestamp(ts, timezone.utc).isoformat(),
        "case_id": case_id,
        "event_type": event_type,
    }
    if role is not None:
        item["role"] = role
    if content is not None:
        item["content"] = content
    if metadata:
        item["metadata"] = metadata
    return item


def log_chat_event(
    case_id: str,
    event_type: str,
    *,
    role: Optional[str] = None,
    content: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    ts: Optional[float] = None,
) -> None:
    """Append a chat/debug event to per-case and aggregate JSONL logs.

    Logging must never break the chat path, so all filesystem errors are ignored.
    """
    if not config.CHAT_LOG_ENABLED:
        return
    try:
        log_dir: Path = config.CHAT_LOG_DIR
        log_dir.mkdir(parents=True, exist_ok=True)
        item = _record(case_id, event_type, role=role, content=content, metadata=metadata, ts=ts)
        line = json.dumps(item, ensure_ascii=False) + "\n"
        case_path = log_dir / f"{_safe_case_id(case_id)}.jsonl"
        all_path = log_dir / "all.jsonl"
        with _LOCK:
            case_path.open("a", encoding="utf-8").write(line)
            all_path.open("a", encoding="utf-8").write(line)
    except Exception:  # noqa: BLE001
        return
