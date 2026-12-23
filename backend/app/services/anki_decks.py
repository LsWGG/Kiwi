"""Anki 牌组管理：已导入牌组的列表、卡片查看 / 删除、重命名与抽题。

Anki 导入把卡片写入 ``study_questions``，并在 ``question_json`` 中保留
``deck`` / ``anki_note_id`` / ``anki_tags`` 等来源信息。这里不新增数据表，
直接以 ``question_json.deck`` 作为牌组键，兼容既有导入数据。
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import StudyQuestion, StudySession
from app.schemas.study import AnkiCardOut, AnkiDeckOut

MAX_DECK_NAME = 120


class AnkiDeckError(ValueError):
    """牌组操作不合法（不存在、重名、非法名称）时抛出。"""


def _deck_expr():
    return StudyQuestion.question_json["deck"].astext


def _imported_conditions(kb_id: uuid.UUID):
    deck = _deck_expr()
    return (
        StudyQuestion.kb_id == kb_id,
        deck.isnot(None),
        deck != "",
    )


async def list_anki_decks(db: AsyncSession, kb_id: uuid.UUID) -> list[AnkiDeckOut]:
    """按 ``question_json.deck`` 聚合当前知识库的 Anki 牌组。"""
    deck = _deck_expr()
    rows = (
        await db.execute(
            select(
                deck.label("deck"),
                StudyQuestion.question_type,
                func.count(StudyQuestion.id),
                func.min(StudyQuestion.created_at),
                func.max(StudyQuestion.updated_at),
            )
            .where(*_imported_conditions(kb_id))
            .group_by(deck, StudyQuestion.question_type)
        )
    ).all()
    decks: dict[str, dict[str, Any]] = {}
    for name, qtype, count, created_at, updated_at in rows:
        item = decks.setdefault(
            str(name),
            {
                "name": str(name),
                "count": 0,
                "types": {},
                "created_at": created_at,
                "updated_at": updated_at,
            },
        )
        count = int(count or 0)
        item["count"] += count
        qtype = qtype or "single_choice"
        item["types"][qtype] = item["types"].get(qtype, 0) + count
        if created_at is not None and (
            item["created_at"] is None or created_at < item["created_at"]
        ):
            item["created_at"] = created_at
        if updated_at is not None and (
            item["updated_at"] is None or updated_at > item["updated_at"]
        ):
            item["updated_at"] = updated_at
    ordered = sorted(decks.values(), key=lambda item: (-item["count"], item["name"]))
    return [AnkiDeckOut(**item) for item in ordered]


async def count_anki_cards(db: AsyncSession, kb_id: uuid.UUID, deck: str) -> int:
    deck = (deck or "").strip()
    if not deck:
        return 0
    total = (
        await db.execute(
            select(func.count(StudyQuestion.id)).where(
                *_imported_conditions(kb_id),
                _deck_expr() == deck,
            )
        )
    ).scalar_one()
    return int(total or 0)


def _card_answer(q: StudyQuestion) -> str:
    qj = q.question_json or {}
    ans = q.answer_json or {}
    qtype = q.question_type or "single_choice"
    options = qj.get("options") or []
    if qtype == "multiple_choice":
        indexes = ans.get("correct_indexes") or qj.get("answer_indexes") or []
        parts: list[str] = []
        for raw in indexes:
            try:
                index = int(raw)
            except (TypeError, ValueError):
                continue
            if 0 <= index < len(options):
                parts.append(f"{chr(ord('A') + index)}. {options[index]}")
            elif 0 <= index < 26:
                parts.append(chr(ord("A") + index))
        return "；".join(parts)
    if qtype in ("single_choice", "true_false"):
        try:
            index = int(ans.get("correct_index", qj.get("answer_index", -1)))
        except (TypeError, ValueError):
            index = -1
        if 0 <= index < len(options):
            return f"{chr(ord('A') + index)}. {options[index]}"
        return ""
    if qtype == "fill_blank":
        accepted = [
            str(item).strip()
            for item in (ans.get("accepted_answers") or [])
            if str(item).strip()
        ]
        reference = str(ans.get("reference_answer") or "").strip()
        if reference and reference not in accepted:
            accepted.append(reference)
        return " / ".join(dict.fromkeys(accepted))
    return str(ans.get("reference_answer") or "")


def _card_out(q: StudyQuestion) -> AnkiCardOut:
    qj = q.question_json or {}
    tags = [str(tag) for tag in (qj.get("anki_tags") or []) if str(tag).strip()]
    return AnkiCardOut(
        id=q.id,
        deck=str(qj.get("deck") or ""),
        question=str(qj.get("question") or ""),
        question_type=q.question_type or "single_choice",
        options=[str(option) for option in (qj.get("options") or [])],
        answer=_card_answer(q),
        explanation=str(qj.get("explanation") or ""),
        tags=tags,
        difficulty=q.difficulty or "basic",
        created_at=q.created_at,
    )


async def list_anki_cards(
    db: AsyncSession,
    kb_id: uuid.UUID,
    deck: str,
    *,
    limit: int = 200,
    offset: int = 0,
) -> list[AnkiCardOut]:
    deck = (deck or "").strip()
    if not deck:
        raise AnkiDeckError("牌组名不能为空")
    rows = (
        (
            await db.execute(
                select(StudyQuestion)
                .where(*_imported_conditions(kb_id), _deck_expr() == deck)
                .order_by(StudyQuestion.created_at, StudyQuestion.id)
                .limit(max(1, min(limit, 500)))
                .offset(max(0, offset))
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        raise AnkiDeckError("牌组不存在或已无卡片")
    return [_card_out(row) for row in rows]


async def rename_anki_deck(
    db: AsyncSession, kb_id: uuid.UUID, deck: str, name: str
) -> int:
    old_name = (deck or "").strip()
    new_name = (name or "").strip()
    if not old_name:
        raise AnkiDeckError("牌组名不能为空")
    if not new_name:
        raise AnkiDeckError("新牌组名不能为空")
    if len(new_name) > MAX_DECK_NAME:
        raise AnkiDeckError(f"牌组名不能超过 {MAX_DECK_NAME} 个字符")
    total = await count_anki_cards(db, kb_id, old_name)
    if total == 0:
        raise AnkiDeckError("牌组不存在或已无卡片")
    if new_name == old_name:
        return total
    if await count_anki_cards(db, kb_id, new_name) > 0:
        raise AnkiDeckError("同名牌组已存在")

    await db.execute(
        update(StudyQuestion)
        .where(*_imported_conditions(kb_id), _deck_expr() == old_name)
        .values(
            question_json=StudyQuestion.question_json.op("||")(
                func.jsonb_build_object("deck", new_name)
            )
        )
    )
    await db.execute(
        update(StudySession)
        .where(
            StudySession.kb_id == kb_id,
            StudySession.mode == "anki",
            StudySession.topic_slug == old_name,
        )
        .values(topic_slug=new_name)
    )
    await db.commit()
    return total


async def delete_anki_deck(db: AsyncSession, kb_id: uuid.UUID, deck: str) -> int:
    deck = (deck or "").strip()
    if not deck:
        return 0
    result = await db.execute(
        delete(StudyQuestion).where(*_imported_conditions(kb_id), _deck_expr() == deck)
    )
    await db.commit()
    return int(result.rowcount or 0)


async def delete_anki_card(
    db: AsyncSession, kb_id: uuid.UUID, question_id: uuid.UUID
) -> str:
    q = await db.get(StudyQuestion, question_id)
    if q is None or q.kb_id != kb_id:
        raise AnkiDeckError("卡片不存在")
    deck = str((q.question_json or {}).get("deck") or "").strip()
    if not deck:
        raise AnkiDeckError("该题目不是导入的 Anki 卡片")
    await db.delete(q)
    await db.commit()
    return deck


async def pick_anki_question(
    db: AsyncSession,
    kb_id: uuid.UUID,
    deck: str,
    exclude_ids: set[uuid.UUID] | None = None,
) -> StudyQuestion | None:
    """从牌组随机抽一张尚未在本组练习过的卡片。"""
    deck = (deck or "").strip()
    if not deck:
        return None
    stmt = select(StudyQuestion).where(
        *_imported_conditions(kb_id),
        _deck_expr() == deck,
        StudyQuestion.cache_status == "active",
    )
    if exclude_ids:
        stmt = stmt.where(StudyQuestion.id.notin_(list(exclude_ids)))
    stmt = stmt.order_by(func.random()).limit(1)
    return (await db.execute(stmt)).scalars().first()
