"""Anki 牌组练习与管理：牌组列表、卡片查看、重命名、练习会话与删除。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.db.models import StudyProfile, StudyReview
from app.db.session import async_session_factory
from app.services.anki_export import AnkiCard, build_anki_package, question_to_card

FIXED_TIME = datetime(2026, 12, 23, 10, 0, tzinfo=timezone.utc)
DECK_A = "测试牌组A"
DECK_B = "测试牌组B"


def _package() -> bytes:
    single = question_to_card(
        question_id="q-single",
        question_type="single_choice",
        question_json={
            "question": "1 + 1 等于？",
            "options": ["1", "2", "3"],
            "answer_index": 1,
            "explanation": "基础算术。",
        },
        answer_json={"correct_index": 1},
        difficulty="medium",
        deck=DECK_A,
    )
    cloze = AnkiCard(
        key="q-cloze",
        deck=DECK_A,
        front_html="<div>HTTP 状态码 {{c1::404::未找到}} 表示资源不存在。</div>",
        back_html="<div>404 是客户端错误。</div>",
        tags=["type::fill_blank", "exam::网络"],
        sort_field="HTTP 状态码",
    )
    short = AnkiCard(
        key="q-short",
        deck=DECK_B,
        front_html="<div>什么是幂等？</div>",
        back_html="<div>答案：同一操作执行多次结果一致。</div>",
        tags=["exam::基础"],
        sort_field="什么是幂等？",
    )
    return build_anki_package([single, cloze, short], "Kiwi::测试", created_at=FIXED_TIME)


async def _import(client, kb: dict) -> None:
    resp = await client.post(
        f"/api/study/import/anki?kb_id={kb['id']}",
        files={"file": ("decks.apkg", _package(), "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["imported"] == 3
    assert set(data["decks"]) == {DECK_A, DECK_B}


async def test_anki_deck_practice_and_management(client, kb):
    await _import(client, kb)

    decks = (await client.get(f"/api/study/anki/decks?kb_id={kb['id']}")).json()
    by_name = {deck["name"]: deck for deck in decks}
    assert by_name[DECK_A]["count"] == 2
    assert by_name[DECK_A]["types"] == {"single_choice": 1, "fill_blank": 1}
    assert by_name[DECK_B]["count"] == 1
    assert by_name[DECK_B]["types"] == {"short_answer": 1}

    cards_resp = await client.get(
        "/api/study/anki/decks/cards",
        params={"kb_id": kb["id"], "deck": DECK_A},
    )
    assert cards_resp.status_code == 200, cards_resp.text
    cards = cards_resp.json()
    assert len(cards) == 2
    answers = {card["question_type"]: card["answer"] for card in cards}
    assert "B. 2" in answers["single_choice"]
    assert "404" in answers["fill_blank"]
    assert all(card["deck"] == DECK_A for card in cards)

    # 重命名牌组并同步卡片。
    renamed = await client.patch(
        "/api/study/anki/decks",
        params={"kb_id": kb["id"]},
        json={"deck": DECK_A, "name": "测试牌组A-改名"},
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json() == {"deck": "测试牌组A-改名", "updated": 2}
    old_cards = await client.get(
        "/api/study/anki/decks/cards",
        params={"kb_id": kb["id"], "deck": DECK_A},
    )
    assert old_cards.status_code == 404

    # 按牌组开始练习：同一组内不重复，不写入掌握度 / 复习调度。
    started = await client.post(
        "/api/study/sessions",
        params={"kb_id": kb["id"], "mode": "anki", "deck": "测试牌组A-改名"},
    )
    assert started.status_code == 200, started.text
    start_data = started.json()
    assert start_data["mode"] == "anki"
    assert start_data["deck"] == "测试牌组A-改名"
    assert start_data["size"] == 2
    question = start_data["question"]
    assert question["deck"] == "测试牌组A-改名"
    session_id = start_data["session_id"]

    answered_ids: list[str] = []
    for index in range(2):
        if index > 0:
            nxt = await client.post(
                f"/api/study/sessions/{session_id}/questions",
                params={"kb_id": kb["id"]},
            )
            assert nxt.status_code == 200, nxt.text
            question = nxt.json()
        assert question["id"] not in answered_ids
        answered_ids.append(question["id"])
        if question["question_type"] == "single_choice":
            payload = {"question_id": question["id"], "selected_index": 1}
        else:
            payload = {"question_id": question["id"], "text": "404"}
        answer = await client.post(
            f"/api/study/sessions/{session_id}/answer",
            params={"kb_id": kb["id"]},
            json=payload,
        )
        assert answer.status_code == 200, answer.text
        result = answer.json()
        assert result["correct"] is True
        assert result["mastery"] == {}
        assert result["review_due_at"] is None
        assert result["variant_available"] is False

        active = await client.get(
            "/api/study/sessions/active", params={"kb_id": kb["id"]}
        )
        assert active.status_code == 200
        active_data = active.json()
        assert active_data["mode"] == "anki"
        assert active_data["deck"] == "测试牌组A-改名"
        assert active_data["size"] == 2
        assert active_data["answered_count"] == index + 1

    exhausted = await client.post(
        f"/api/study/sessions/{session_id}/questions",
        params={"kb_id": kb["id"]},
    )
    assert exhausted.status_code == 400
    assert "练完" in exhausted.json()["detail"]

    finished = await client.post(
        f"/api/study/sessions/{session_id}/finish",
        params={"kb_id": kb["id"]},
    )
    assert finished.status_code == 200, finished.text
    assert finished.json()["question_count"] == 2
    assert finished.json()["correct_count"] == 2

    async with async_session_factory() as db:
        kb_id = uuid.UUID(kb["id"])
        profiles = (
            await db.execute(select(StudyProfile).where(StudyProfile.kb_id == kb_id))
        ).scalars().all()
        reviews = (
            await db.execute(select(StudyReview).where(StudyReview.kb_id == kb_id))
        ).scalars().all()
    assert profiles == []
    assert reviews == []

    # 删除单张卡片；删空后牌组从列表消失。
    deck_b_cards = (
        await client.get(
            "/api/study/anki/decks/cards",
            params={"kb_id": kb["id"], "deck": DECK_B},
        )
    ).json()
    assert len(deck_b_cards) == 1
    card_delete = await client.delete(
        f"/api/study/anki/cards/{deck_b_cards[0]['id']}",
        params={"kb_id": kb["id"]},
    )
    assert card_delete.status_code == 200, card_delete.text
    decks_after_card = (await client.get(f"/api/study/anki/decks?kb_id={kb['id']}")).json()
    assert [deck["name"] for deck in decks_after_card] == ["测试牌组A-改名"]

    # 删除整个牌组。
    deck_delete = await client.delete(
        "/api/study/anki/decks",
        params={"kb_id": kb["id"], "deck": "测试牌组A-改名"},
    )
    assert deck_delete.status_code == 200, deck_delete.text
    assert deck_delete.json()["deleted"] == 2
    assert (await client.get(f"/api/study/anki/decks?kb_id={kb['id']}")).json() == []

    missing_deck = await client.post(
        "/api/study/sessions",
        params={"kb_id": kb["id"], "mode": "anki"},
    )
    assert missing_deck.status_code == 400
