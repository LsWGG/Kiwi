"""错题本：按 Anki 牌组 / 时间筛选与聚合查询。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from app.db.models import StudyAttempt, StudyQuestion
from app.db.session import async_session_factory


async def test_mistakes_filter_and_aggregate(client, kb):
    kb_id = uuid.UUID(kb["id"])
    async with async_session_factory() as db:
        q1 = StudyQuestion(
            kb_id=kb_id,
            fingerprint=f"mistake-{uuid.uuid4().hex}",
            question_type="single_choice",
            question_json={
                "question": "牌组题一",
                "options": ["A1", "B1"],
                "deck": "软考高项 / 真题",
            },
            answer_json={"correct_index": 0},
            difficulty="basic",
            cache_status="active",
        )
        q2 = StudyQuestion(
            kb_id=kb_id,
            fingerprint=f"mistake-{uuid.uuid4().hex}",
            question_type="true_false",
            question_json={
                "question": "牌组题二",
                "options": ["正确", "错误"],
                "deck": "软考高项 / 真题",
            },
            answer_json={"correct_index": 1},
            difficulty="basic",
            cache_status="active",
        )
        q3 = StudyQuestion(
            kb_id=kb_id,
            fingerprint=f"mistake-{uuid.uuid4().hex}",
            question_type="single_choice",
            question_json={"question": "普通题", "options": ["A3", "B3"]},
            answer_json={"correct_index": 0},
            difficulty="basic",
            cache_status="active",
        )
        db.add_all([q1, q2, q3])
        await db.flush()
        q1_id, q2_id = q1.id, q2.id
        db.add_all(
            [
                StudyAttempt(
                    kb_id=kb_id,
                    question_id=q1.id,
                    correct=False,
                    selected_index=1,
                    created_at=datetime(2026, 12, 1, 10, tzinfo=timezone.utc),
                ),
                StudyAttempt(
                    kb_id=kb_id,
                    question_id=q2.id,
                    correct=False,
                    selected_index=0,
                    created_at=datetime(2026, 12, 2, 10, tzinfo=timezone.utc),
                ),
                StudyAttempt(
                    kb_id=kb_id,
                    question_id=q3.id,
                    correct=False,
                    selected_index=1,
                    created_at=datetime(2026, 12, 2, 11, tzinfo=timezone.utc),
                ),
            ]
        )
        await db.commit()

    all_rows = await client.get("/api/study/mistakes", params={"kb_id": kb["id"]})
    assert all_rows.status_code == 200, all_rows.text
    assert all_rows.json()["total"] == 3
    decks = {item["question"]: item["deck"] for item in all_rows.json()["items"]}
    assert decks["牌组题一"] == "软考高项 / 真题"
    assert decks["普通题"] == ""

    by_deck = await client.get(
        "/api/study/mistakes",
        params={"kb_id": kb["id"], "deck": "软考高项 / 真题"},
    )
    assert by_deck.status_code == 200, by_deck.text
    assert by_deck.json()["total"] == 2
    assert {item["question_type"] for item in by_deck.json()["items"]} == {
        "single_choice",
        "true_false",
    }

    by_date = await client.get(
        "/api/study/mistakes",
        params={"kb_id": kb["id"], "date": "2026-12-02"},
    )
    assert by_date.status_code == 200, by_date.text
    assert by_date.json()["total"] == 2

    grouped_deck = await client.get(
        "/api/study/mistakes/aggregate",
        params={"kb_id": kb["id"], "group_by": "deck"},
    )
    assert grouped_deck.status_code == 200, grouped_deck.text
    payload = grouped_deck.json()
    assert payload["group_by"] == "deck"
    assert payload["total"] == 3
    by_key = {group["key"]: group for group in payload["items"]}
    assert by_key["软考高项 / 真题"]["count"] == 2
    assert by_key["软考高项 / 真题"]["question_types"] == {
        "single_choice": 1,
        "true_false": 1,
    }
    assert by_key[""]["label"] == "普通练习"
    assert by_key[""]["count"] == 1

    grouped_date = await client.get(
        "/api/study/mistakes/aggregate",
        params={"kb_id": kb["id"], "group_by": "date"},
    )
    assert grouped_date.status_code == 200, grouped_date.text
    date_payload = grouped_date.json()
    assert date_payload["total"] == 3
    assert [group["key"] for group in date_payload["items"]] == [
        "2026-12-02",
        "2026-12-01",
    ]
    assert [group["count"] for group in date_payload["items"]] == [2, 1]

    # 错题练习：按牌组筛选随机抽取，题目去重并物化答题卡题位。
    started = await client.post(
        "/api/study/sessions",
        params={"kb_id": kb["id"], "mode": "mistakes", "deck": "软考高项 / 真题"},
    )
    assert started.status_code == 200, started.text
    data = started.json()
    assert data["mode"] == "mistakes"
    assert data["size"] == 2
    assert data["question"]["id"] in {str(q1_id), str(q2_id)}
    slots = await client.get(
        f"/api/study/sessions/{data['session_id']}/slots",
        params={"kb_id": kb["id"]},
    )
    assert slots.status_code == 200, slots.text
    assert {row["question_id"] for row in slots.json()} == {str(q1_id), str(q2_id)}
    active = await client.get(
        "/api/study/sessions/active", params={"kb_id": kb["id"]}
    )
    assert active.status_code == 200
    assert active.json()["mode"] == "mistakes"
    assert active.json()["size"] == 2
