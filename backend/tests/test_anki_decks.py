"""Anki 牌组练习与管理：牌组列表、卡片查看、重命名、练习会话与删除。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select

from app.db.models import StudyProfile, StudyQuestion, StudyReview, WikiPage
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
        assert result["review_due_at"] is not None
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

    history = await client.get(
        f"/api/study/sessions/{session_id}/history",
        params={"kb_id": kb["id"]},
    )
    assert history.status_code == 200, history.text
    history_items = history.json()
    assert [item["index"] for item in history_items] == [1, 2]
    assert [item["question"]["id"] for item in history_items] == answered_ids
    assert all(item["result"]["correct"] is True for item in history_items)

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
        questions = (
            await db.execute(select(StudyQuestion).where(StudyQuestion.kb_id == kb_id))
        ).scalars().all()
    assert profiles == []
    assert reviews == []
    # 卡片级 FSRS 状态保存在 question_json，不脏知识点复习表。
    practiced = [q for q in questions if str(q.id) in answered_ids]
    assert len(practiced) == 2
    assert all((q.question_json or {}).get("anki_fsrs", {}).get("due_ts") for q in practiced)
    assert all((q.question_json or {}).get("anki_fsrs", {}).get("state") == "learning" for q in practiced)
    untouched = [q for q in questions if str(q.id) not in answered_ids]
    assert untouched and not (untouched[0].question_json or {}).get("anki_fsrs")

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


async def test_anki_deck_auto_repairs_stored_short_answer_with_options(client, kb):
    """旧版导入误判为简答题的选择题，打开牌组时自动恢复选项与题型。"""
    kb_id = uuid.UUID(kb["id"])
    qj = {
        "question": (
            "根据页面内容，本页所说明的质量管理三大子过程是哪一组？\n"
            "A规划质量管理、管理质量、控制质量\n"
            "B规划质量、实施质量保证、控制质量\n"
            "C质量规划、质量保证、质量控制\n"
            "D数据采集、数据清洗、质量审计"
        ),
        "options": [],
        "explanation": "",
        "anki_tags": ["type::choice"],
        "deck": "质量管理::选择题",
        "anki_note_id": "legacy-note-1",
    }
    async with async_session_factory() as db:
        db.add(
            StudyQuestion(
                kb_id=kb_id,
                fingerprint=f"legacy-{uuid.uuid4().hex}",
                question_type="short_answer",
                question_json=qj,
                body_json={},
                answer_json={"reference_answer": "A", "key_points": []},
                difficulty="basic",
                confidence_level="unverified",
                cache_status="active",
            )
        )
        await db.commit()

    decks = (await client.get(f"/api/study/anki/decks?kb_id={kb['id']}")).json()
    by_name = {deck["name"]: deck for deck in decks}
    assert by_name["质量管理 / 选择题"]["types"] == {"single_choice": 1}
    assert by_name["质量管理 / 选择题"]["due_count"] == 1

    cards = (
        await client.get(
            "/api/study/anki/decks/cards",
            params={"kb_id": kb["id"], "deck": "质量管理 / 选择题"},
        )
    ).json()
    assert cards[0]["question_type"] == "single_choice"
    assert cards[0]["options"][0] == "规划质量管理、管理质量、控制质量"
    assert cards[0]["answer"].startswith("A. 规划质量管理")


async def test_normal_study_prefers_due_anki_question_and_schedules_fsrs(
    client, kb, monkeypatch
):
    from app.services import study_engine

    kb_id = uuid.UUID(kb["id"])
    async with async_session_factory() as db:
        db.add(
            WikiPage(
                kb_id=kb_id,
                slug="quality-management",
                page_type="entity",
                title="质量管理",
                body_md=(
                    "项目质量管理包含规划质量管理、管理质量、控制质量三个过程。"
                    "每个过程都有明确的输入、工具与技术以及输出。"
                ),
            )
        )
        db.add(
            StudyProfile(
                kb_id=kb_id,
                goal_type="domain",
                level_prior="beginner",
                daily_minutes=30,
                mastery={},
            )
        )
        await db.commit()

    resp = await client.post(
        f"/api/study/import/anki?kb_id={kb['id']}",
        files={"file": ("question.apkg", _choice_package(), "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text

    async def fail_generate(*args, **kwargs):
        raise AssertionError("有匹配的到期 Anki 卡片时不应等待大模型出题")

    monkeypatch.setattr(study_engine, "_generate_question", fail_generate)
    started = await client.post(
        "/api/study/sessions",
        params={"kb_id": kb["id"], "mode": "drill"},
    )
    assert started.status_code == 200, started.text
    data = started.json()
    question = data["question"]
    assert question["deck"] == "质量管理"
    assert question["question_type"] == "single_choice"
    assert question["options"][0] == "规划质量管理、管理质量、控制质量"
    assert question["question"].startswith("根据页面内容")

    answer = await client.post(
        f"/api/study/sessions/{data['session_id']}/answer",
        params={"kb_id": kb["id"]},
        json={"question_id": question["id"], "selected_index": 0},
    )
    assert answer.status_code == 200, answer.text
    result = answer.json()
    assert result["correct"] is True
    assert result["mastery"] == {}
    assert result["review_due_at"] is not None
    assert result["variant_available"] is False

    async with async_session_factory() as db:
        stored = await db.get(StudyQuestion, uuid.UUID(question["id"]))
        assert stored is not None
        fsrs = (stored.question_json or {}).get("anki_fsrs") or {}
        assert fsrs.get("reps") == 1
        assert fsrs.get("due_ts", 0) > datetime.now(timezone.utc).timestamp()


def _choice_package() -> bytes:
    import json
    import sqlite3
    import tempfile
    import zipfile
    from io import BytesIO
    from pathlib import Path

    # 直接构造带无分隔选项格式的 Anki 牌组，验证普通学习模式也能抽取。
    from app.services.anki_export import (
        DECK_ID_BASE,
        FIELD_SEP,
        MODEL_ID,
        SCHEMA,
        _dconf_json,
        _deck_json,
        _field_checksum,
        _int_id,
        _model_json,
        _note_guid,
        _plain,
    )

    front = (
        "根据页面内容，本页所说明的质量管理三大子过程是哪一组？"
        "<br>A规划质量管理、管理质量、控制质量"
        "<br>B规划质量、实施质量保证、控制质量"
        "<br>C质量规划、质量保证、质量控制"
        "<br>D数据采集、数据清洗、质量审计"
    )
    back = "答案：A<br>解析：PMBOK 第六版。"
    deck = "质量管理"
    now = int(FIXED_TIME.timestamp())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "collection.anki2"
        connection = sqlite3.connect(path)
        try:
            connection.executescript(SCHEMA)
            deck_id = DECK_ID_BASE
            conf = {
                "activeDecks": [deck_id],
                "curDeck": deck_id,
                "newSpread": 0,
                "collapseTime": 1200,
                "timeLim": 0,
                "estTimes": True,
                "dueCounts": True,
                "curModel": MODEL_ID,
                "nextPos": 2,
                "sortType": "noteFld",
                "sortBackwards": False,
                "addToCur": True,
            }
            models = _model_json(deck_id)
            decks = {str(deck_id): _deck_json(deck_id, deck)}
            connection.execute(
                "INSERT INTO col VALUES (1, ?, ?, ?, 11, 0, 0, 0, ?, ?, ?, ?, '{}')",
                (
                    now,
                    now * 1000,
                    now * 1000,
                    json.dumps(conf, ensure_ascii=False),
                    json.dumps(models, ensure_ascii=False),
                    json.dumps(decks, ensure_ascii=False),
                    json.dumps(_dconf_json(), ensure_ascii=False),
                ),
            )
            key = "quality-choice"
            note_id = _int_id("note", key)
            card_id = _int_id("card", key)
            flds = f"{front}{FIELD_SEP}{back}"
            sort_field = _plain(front)[:1000]
            connection.execute(
                "INSERT INTO notes VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, 0, '')",
                (
                    note_id,
                    _note_guid(key),
                    MODEL_ID,
                    now,
                    " type::choice ",
                    flds,
                    sort_field,
                    _field_checksum(sort_field),
                ),
            )
            connection.execute(
                "INSERT INTO cards VALUES (?, ?, ?, 0, ?, 0, 0, 0, ?, 0, 0, 0, 0, 0, 0, 0, 0, '')",
                (card_id, note_id, deck_id, now, 1),
            )
            connection.commit()
        finally:
            connection.close()
        buffer = BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.write(path, "collection.anki2")
            archive.writestr("media", "{}")
        return buffer.getvalue()


async def test_anki_wrong_answer_returns_to_due_queue(client, kb):
    resp = await client.post(
        f"/api/study/import/anki?kb_id={kb['id']}",
        files={"file": ("question.apkg", _choice_package(), "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text
    started = await client.post(
        "/api/study/sessions",
        params={"kb_id": kb["id"], "mode": "anki", "deck": "质量管理"},
    )
    assert started.status_code == 200, started.text
    data = started.json()
    answer = await client.post(
        f"/api/study/sessions/{data['session_id']}/answer",
        params={"kb_id": kb["id"]},
        json={"question_id": data["question"]["id"], "selected_index": 1},
    )
    assert answer.status_code == 200, answer.text
    result = answer.json()
    assert result["correct"] is False
    due_at = datetime.fromisoformat(result["review_due_at"].replace("Z", "+00:00"))
    assert due_at.timestamp() <= datetime.now(timezone.utc).timestamp() + 5
    decks = (await client.get(f"/api/study/anki/decks?kb_id={kb['id']}")).json()
    assert decks[0]["due_count"] == 1


async def test_reimport_same_note_updates_card_in_place(client, kb):
    from app.services.anki_export import AnkiCard, build_anki_package

    old = AnkiCard(
        key="reimport-note",
        deck="更新牌组",
        front_html="<div>这是旧题面</div>",
        back_html="<div>答案：旧答案</div>",
        tags=[],
        sort_field="这是旧题面",
    )
    new = AnkiCard(
        key="reimport-note",
        deck="更新牌组",
        front_html=(
            "<div>以下哪个是正确选项？</div>"
            "<div>A第一项</div><div>B第二项</div><div>C第三项</div>"
        ),
        back_html="<div>答案：B</div>",
        tags=[],
        sort_field="以下哪个是正确选项？",
    )
    for card, expected_type in ((old, "short_answer"), (new, "single_choice")):
        payload = build_anki_package([card], "更新牌组", created_at=FIXED_TIME)
        resp = await client.post(
            f"/api/study/import/anki?kb_id={kb['id']}",
            files={"file": ("upd.apkg", payload, "application/octet-stream")},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if card is old:
            assert body["imported"] == 1 and body["updated"] == 0
        else:
            assert body["imported"] == 0 and body["updated"] == 1
    cards = (
        await client.get(
            "/api/study/anki/decks/cards",
            params={"kb_id": kb["id"], "deck": "更新牌组"},
        )
    ).json()
    assert len(cards) == 1
    assert cards[0]["question_type"] == "single_choice"
    assert cards[0]["options"] == ["第一项", "第二项", "第三项"]


async def test_anki_session_covers_entire_deck(client, kb):
    from app.services.anki_export import AnkiCard, build_anki_package

    cards = [
        AnkiCard(
            key=f"bulk-{index}",
            deck="批量牌组",
            front_html=(
                f"<div>第 {index} 题？</div>"
                f"<div>A选项{index}甲</div><div>B选项{index}乙</div>"
            ),
            back_html="<div>答案：A</div>",
            tags=[],
            sort_field=f"第 {index} 题？",
        )
        for index in range(1, 13)
    ]
    payload = build_anki_package(cards, "批量牌组", created_at=FIXED_TIME)
    imported = await client.post(
        f"/api/study/import/anki?kb_id={kb['id']}",
        files={"file": ("bulk.apkg", payload, "application/octet-stream")},
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["imported"] == 12

    started = await client.post(
        "/api/study/sessions",
        params={"kb_id": kb["id"], "mode": "anki", "deck": "批量牌组"},
    )
    assert started.status_code == 200, started.text
    assert started.json()["size"] == 12
    active = await client.get(
        "/api/study/sessions/active", params={"kb_id": kb["id"]}
    )
    assert active.status_code == 200
    assert active.json()["size"] == 12

    started_data = started.json()
    session_id = started_data["session_id"]
    slots = (
        await client.get(
            f"/api/study/sessions/{session_id}/slots",
            params={"kb_id": kb["id"]},
        )
    )
    assert slots.status_code == 200, slots.text
    slot_rows = slots.json()
    assert len(slot_rows) == 12
    assert all(row["question_id"] for row in slot_rows)
    assert slot_rows[0]["question_id"] == started_data["question"]["id"]

    # 未答 / 任意题位均可点击定位（Anki 牌组会话已物化全部卡片）。
    jumped = await client.post(
        f"/api/study/sessions/{session_id}/questions",
        params={"kb_id": kb["id"], "position": 9},
    )
    assert jumped.status_code == 200, jumped.text
    assert jumped.json()["id"] == slot_rows[8]["question_id"]
    backward = await client.post(
        f"/api/study/sessions/{session_id}/questions",
        params={"kb_id": kb["id"], "position": 1},
    )
    assert backward.status_code == 200, backward.text
    assert backward.json()["id"] == slot_rows[0]["question_id"]
