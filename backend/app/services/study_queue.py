"""训练会话题目队列（轻量运行时 JSON，不新增数据库列）。

答题卡支持点击未答 / 未来题位跳转：这里按会话记录题位顺序、当前定位与
已生成的题目 ID。Anki 牌组会话在开始时一次性按 FSRS 顺序物化全部卡片；
普通训练在点击未来题位时按顺序惰性生成并缓存。文件位于
``<data_dir>/study_sessions/<session_id>.json``。
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from app.config import settings

_locks: dict[str, asyncio.Lock] = {}


def _session_dir() -> Path:
    return Path(settings.data_dir) / "study_sessions"


def _path(session_id: uuid.UUID | str) -> Path:
    return _session_dir() / f"{session_id}.json"


def _lock_for(session_id: uuid.UUID | str) -> asyncio.Lock:
    key = str(session_id)
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


@asynccontextmanager
async def session_lock(session_id: uuid.UUID | str) -> AsyncIterator[None]:
    async with _lock_for(session_id):
        yield


def _normalize(data: Any, session_id: uuid.UUID | str) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    slots: list[dict[str, str]] = []
    raw_slots = data.get("slots")
    if isinstance(raw_slots, list):
        for item in raw_slots:
            if isinstance(item, dict) and item.get("question_id"):
                slots.append({"question_id": str(item["question_id"])})
            else:
                slots.append({"question_id": ""})
    return {
        "session_id": str(session_id),
        "mode": str(data.get("mode") or "drill"),
        "size": max(0, int(data.get("size") or 0)),
        "position": max(0, int(data.get("position") or 0)),
        "slots": slots,
    }


async def load(session_id: uuid.UUID | str) -> dict[str, Any] | None:
    path = _path(session_id)
    try:
        raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        return None
    try:
        return _normalize(json.loads(raw), session_id)
    except (ValueError, TypeError):
        return None


async def save(state: dict[str, Any]) -> None:
    session_id = str(state.get("session_id") or "")
    if not session_id:
        return
    path = _path(session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "session_id": session_id,
        "mode": str(state.get("mode") or "drill"),
        "size": max(0, int(state.get("size") or 0)),
        "position": max(0, int(state.get("position") or 0)),
        "slots": [
            {"question_id": str(item.get("question_id") or "")}
            for item in (state.get("slots") or [])
            if isinstance(item, dict)
        ],
    }
    tmp = path.with_name(f".{path.name}.tmp")
    await asyncio.to_thread(
        tmp.write_text, json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    await asyncio.to_thread(os.replace, tmp, path)


async def init_session(
    session_id: uuid.UUID | str,
    *,
    mode: str,
    size: int,
    question_ids: list[uuid.UUID | str] | None = None,
    position: int = 0,
) -> dict[str, Any]:
    state = {
        "session_id": str(session_id),
        "mode": mode,
        "size": max(0, int(size)),
        "position": max(0, int(position)),
        "slots": [{"question_id": str(qid)} for qid in (question_ids or [])],
    }
    await save(state)
    return state


async def delete(session_id: uuid.UUID | str) -> None:
    path = _path(session_id)
    try:
        await asyncio.to_thread(path.unlink, missing_ok=True)
    except OSError:
        pass
    _locks.pop(str(session_id), None)
