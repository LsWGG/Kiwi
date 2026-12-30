"""Anki 牌组管理：已导入牌组的列表、卡片查看 / 删除、重命名与抽题。

Anki 导入把卡片写入 ``study_questions``，并在 ``question_json`` 中保留
``deck`` / ``anki_note_id`` / ``anki_tags`` 等来源信息。这里不新增数据表，
直接以 ``question_json.deck`` 作为牌组键，兼容既有导入数据。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import (
    Float,
    Text,
    case,
    cast,
    delete,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import StudyQuestion, StudySession
from app.schemas.study import AnkiCardOut, AnkiDeckOut
from app.services.fsrs import (
    GOOD,
    FSRSState,
    fsrs_schedule,
    rating_for_ratio,
)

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


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value.strip():
        try:
            moment = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


def _due_ts_expr():
    return cast(StudyQuestion.question_json["anki_fsrs"]["due_ts"].astext, Float)


def schedule_anki_question(
    q: StudyQuestion,
    ratio: float,
    correct: bool,
) -> datetime:
    """按 FSRS-5 更新单张 Anki 卡片的记忆状态，返回下次复习时间。

    状态保存在 ``question_json.anki_fsrs``，不新增数据库列；复习队列与
    知识点掌握度仍保持独立（不会把导入卡片计入 Wiki 知识点）。
    """
    now = _now_utc()
    qj = dict(q.question_json or {})
    raw = qj.get("anki_fsrs")
    data = raw if isinstance(raw, dict) else {}
    state = FSRSState(
        stability=float(data.get("stability") or 0.0),
        difficulty=float(data.get("difficulty") or 0.0),
        reps=int(data.get("reps") or 0),
        lapses=int(data.get("lapses") or 0),
        state=str(data.get("state") or "new"),
        last_rating=data.get("last_rating"),
    )
    last_reviewed = _parse_dt(data.get("last_reviewed_at"))
    elapsed_days = (
        max(0.0, (now - last_reviewed).total_seconds() / 86400.0)
        if last_reviewed is not None
        else None
    )
    if correct and ratio >= 0.999:
        rating = GOOD
    else:
        rating = rating_for_ratio(ratio, q.difficulty)
    result = fsrs_schedule(state, rating, elapsed_days=elapsed_days)
    due_at = now + timedelta(days=result.interval_days)
    qj["anki_fsrs"] = {
        "stability": result.stability,
        "difficulty": result.difficulty,
        "reps": result.reps,
        "lapses": result.lapses,
        "state": result.state,
        "last_rating": result.last_rating,
        "interval_days": result.interval_days,
        "due_at": due_at.astimezone(timezone.utc).isoformat(timespec="microseconds"),
        "due_ts": due_at.timestamp(),
        "last_reviewed_at": now.isoformat(timespec="microseconds"),
    }
    q.question_json = qj
    return due_at


async def normalize_anki_deck_names(db: AsyncSession, kb_id: uuid.UUID) -> int:
    """把历史牌组名里的 Anki 层级分隔符 ``::`` 统一为「 / 」。"""
    from app.services.anki_import import normalize_deck_name

    deck = _deck_expr()
    names = (
        (await db.execute(select(deck).where(*_imported_conditions(kb_id)).distinct()))
        .scalars()
        .all()
    )
    mapping = {
        str(name): normalize_deck_name(str(name))
        for name in names
        if name and normalize_deck_name(str(name)) != str(name)
    }
    if not mapping:
        return 0
    for old_name, new_name in mapping.items():
        await db.execute(
            update(StudyQuestion)
            .where(*_imported_conditions(kb_id), deck == old_name)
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
    return len(mapping)


async def repair_stored_anki_cards(db: AsyncSession, kb_id: uuid.UUID) -> int:
    """自动修复旧版导入把选择题误判为简答题的卡片与牌组名（幂等）。"""
    from app.services.anki_import import reparse_stored_anki_card

    await normalize_anki_deck_names(db, kb_id)
    rows = (
        (
            await db.execute(
                select(StudyQuestion).where(
                    *_imported_conditions(kb_id),
                    StudyQuestion.cache_status == "active",
                    StudyQuestion.question_type == "short_answer",
                )
            )
        )
        .scalars()
        .all()
    )
    changed = 0
    for q in rows:
        qj = dict(q.question_json or {})
        fixed = reparse_stored_anki_card(
            str(qj.get("question") or ""),
            q.answer_json or {},
            str(qj.get("explanation") or ""),
        )
        if fixed is None:
            continue
        if fixed["question_type"] == "short_answer" and not fixed["options"]:
            continue
        q.question_type = fixed["question_type"]
        q.answer_json = fixed["answer_json"]
        qj["question"] = fixed["question"]
        qj["options"] = fixed["options"]
        qj["explanation"] = fixed["explanation"]
        q.question_json = qj
        changed += 1
    if changed:
        await db.commit()
    return changed


async def list_anki_decks(db: AsyncSession, kb_id: uuid.UUID) -> list[AnkiDeckOut]:
    """按 ``question_json.deck`` 聚合当前知识库的 Anki 牌组。"""
    await repair_stored_anki_cards(db, kb_id)
    deck = _deck_expr()
    now_ts = _now_utc().timestamp()
    due_ts = _due_ts_expr()
    due_rows = await db.execute(
        select(deck.label("deck"), func.count(StudyQuestion.id))
        .where(
            *_imported_conditions(kb_id),
            StudyQuestion.cache_status == "active",
            or_(due_ts.is_(None), due_ts <= now_ts),
        )
        .group_by(deck)
    )
    due_by_deck = {
        str(name): int(count or 0) for name, count in due_rows.all()
    }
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
                "due_count": due_by_deck.get(str(name), 0),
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
    await repair_stored_anki_cards(db, kb_id)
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


async def list_anki_queue_question_ids(
    db: AsyncSession,
    kb_id: uuid.UUID,
    deck: str,
) -> list[uuid.UUID]:
    """按 FSRS 到期顺序返回整个牌组的卡片 ID，用于会话队列物化。"""
    deck_name = (deck or "").strip()
    if not deck_name:
        return []
    now_ts = _now_utc().timestamp()
    due_ts = _due_ts_expr()
    priority = case(
        (due_ts.is_(None), 1),
        (due_ts <= now_ts, 0),
        else_=2,
    )
    rows = (
        await db.execute(
            select(StudyQuestion.id)
            .where(
                *_imported_conditions(kb_id),
                _deck_expr() == deck_name,
                StudyQuestion.cache_status == "active",
            )
            .order_by(
                priority.asc(),
                due_ts.asc().nulls_last(),
                func.random(),
            )
        )
    ).scalars().all()
    return list(rows)


async def pick_anki_question(
    db: AsyncSession,
    kb_id: uuid.UUID,
    deck: str | None = None,
    exclude_ids: set[uuid.UUID] | None = None,
    *,
    question_types: list[str] | None = None,
    keyword: str | None = None,
    due_only: bool = False,
) -> StudyQuestion | None:
    """按 FSRS 遗忘曲线抽取下一张 Anki 卡片。

    优先级：到期复习卡（最久未复习优先）→ 新卡 → 尚未到期的卡片；
    ``due_only`` 仅用于普通学习模式混合出题，避免提前复习未到期卡片。
    """
    deck_name = (deck or "").strip()
    conditions: list[Any] = [
        *_imported_conditions(kb_id),
        StudyQuestion.cache_status == "active",
    ]
    if deck_name:
        conditions.append(_deck_expr() == deck_name)
    if exclude_ids:
        conditions.append(StudyQuestion.id.notin_(list(exclude_ids)))
    if question_types:
        conditions.append(StudyQuestion.question_type.in_(list(question_types)))
    now_ts = _now_utc().timestamp()
    due_ts = _due_ts_expr()
    if due_only:
        conditions.append(or_(due_ts.is_(None), due_ts <= now_ts))
    keyword_text = (keyword or "").strip()
    if keyword_text:
        pattern = f"%{keyword_text}%"
        conditions.append(
            or_(
                StudyQuestion.question_json["deck"].astext.ilike(pattern),
                StudyQuestion.question_json["question"].astext.ilike(pattern),
                StudyQuestion.question_json["anki_tags"].cast(Text).ilike(pattern),
            )
        )
    priority = case(
        (due_ts.is_(None), 1),
        (due_ts <= now_ts, 0),
        else_=2,
    )
    stmt = (
        select(StudyQuestion)
        .where(*conditions)
        .order_by(
            priority.asc(),
            due_ts.asc().nulls_last(),
            func.random(),
        )
        .limit(1)
    )
    return (await db.execute(stmt)).scalars().first()
