"""Bounded, append-only query diagnostics shared by GUI and background jobs."""

import datetime
import threading
import logging
import os
from .file_lock import exclusive_file
from typing import Iterable, Optional

from .storage import write_json_atomic

MAX_ENTRIES = 500
_lock = threading.RLock()


def append_history(result, path: str, *, trigger: str = "background",
                   duration_ms: Optional[int] = None) -> None:
    try:
        with _lock, exclusive_file(os.fspath(path) + ".lock"):
            entries = load_history(path)
            entries.append({
                "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "room_id": str(result.room_id),
                "success": bool(result.success),
                "message": str(result.message or ""),
                "query_status": str(result.query_status or "unknown"),
                "write_action": str(result.write_action or "none"),
                "balance": round(float(result.balance), 3),
                "trigger": str(trigger),
                "duration_ms": duration_ms,
            })
            write_json_atomic(path, entries[-MAX_ENTRIES:], indent=2)
    except OSError as exc:
        logging.getLogger(__name__).warning("余额查询已完成，诊断记录未保存: %s", exc)



def load_history(path: str) -> list:
    import json
    try:
        with open(path, "r", encoding="utf-8") as stream:
            data = json.load(stream)
        return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []
    except (OSError, ValueError, TypeError):
        return []


def query_history_summary(entries: Iterable[dict]) -> dict:
    items = list(entries)
    successful = [entry for entry in items if entry.get("success")]
    latest = items[-1] if items else None
    return {
        "total": len(items),
        "successful": len(successful),
        "failed": len(items) - len(successful),
        "success_rate": round(len(successful) / len(items) * 100, 1) if items else None,
        "latest": latest,
    }
