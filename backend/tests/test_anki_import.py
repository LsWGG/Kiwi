"""Anki `.apkg` 导入：题型识别、去重、媒体与往返导出。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app.config import settings
from app.db.models import StudyQuestion
from app.db.session import async_session_factory
from app.services.anki_export import AnkiCard, build_anki_package, question_to_card
from app.services.anki_import import parse_apkg

FIXED_TIME = datetime(2026, 10, 22, 12, 0, tzinfo=timezone.utc)
PNG_BYTES = b"\x89PNG\r\n\x1a\nanki-media"


def _package() -> bytes:
    single = question_to_card(
        question_id="q-single",
        question_type="single_choice",
        question_json={
            "question": "缓存命中率低时应该？",
            "options": ["扩容", "回源", "忽略"],
            "answer_index": 1,
            "explanation": "先回源保证正确性。",
        },
        answer_json={"correct_index": 1},
        difficulty="medium",
        deck="Kiwi::测试::缓存",
    )
    single.front_html += '<div><img src="diagram.png"></div>'
    cloze = AnkiCard(
        key="q-cloze",
        deck="Kiwi::测试::填空",
        front_html="<div>HTTP 状态码 {{c1::404::未找到}} 表示资源不存在。</div>",
        back_html="<div>404 是客户端错误。</div>",
        tags=["type::fill_blank", "exam::网络"],
        sort_field="HTTP 状态码",
    )
    return build_anki_package(
        [single, cloze],
        "Kiwi::测试",
        media={"diagram.png": PNG_BYTES},
        created_at=FIXED_TIME,
    )


def _cleanup_media(kb_id: str) -> None:
    root = Path(settings.upload_dir) / "media" / kb_id
    if not root.is_dir():
        return
    for child in root.glob("anki-*"):
        if not child.is_dir():
            continue
        for item in child.iterdir():
            item.unlink()
        child.rmdir()
    try:
        root.rmdir()
    except OSError:
        pass


def test_parse_apkg_detects_types_tags_and_media():
    parsed = parse_apkg(_package())
    assert len(parsed.cards) == 2
    assert parsed.media_names == {"0": "diagram.png"}

    single = parsed.cards[0]
    assert single.question == "缓存命中率低时应该？"
    assert single.question_type == "single_choice"
    assert single.options == ["扩容", "回源", "忽略"]
    assert single.answer_json == {"correct_index": 1}
    assert single.deck == "Kiwi / 测试 / 缓存"
    assert single.difficulty == "medium"
    assert "先回源保证正确性。" in single.question_json["explanation"]
    assert single.media == ["diagram.png"]

    cloze = parsed.cards[1]
    assert cloze.question_type == "fill_blank"
    assert "____" in cloze.question
    assert cloze.answer_json["accepted_answers"] == ["404"]
    assert "exam::网络" in cloze.tags


async def test_import_endpoint_dedupes_and_serves_media(client, kb):
    try:
        resp = await client.post(
            f"/api/study/import/anki?kb_id={kb['id']}",
            files={"file": ("demo.apkg", _package(), "application/octet-stream")},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["imported"] == 2
        assert data["skipped"] == 0
        assert data["media_files"] == 1
        assert "Kiwi / 测试 / 缓存" in data["decks"]

        async with async_session_factory() as session:
            questions = (
                (
                    await session.execute(
                        select(StudyQuestion).where(StudyQuestion.kb_id == uuid.UUID(kb["id"]))
                    )
                )
                .scalars()
                .all()
            )
        assert len(questions) == 2
        media_urls = [
            ref["url"]
            for question in questions
            for ref in (question.question_json.get("media") or [])
        ]
        assert len(media_urls) == 1
        media = await client.get(media_urls[0])
        assert media.status_code == 200
        assert media.content == PNG_BYTES

        again = await client.post(
            f"/api/study/import/anki?kb_id={kb['id']}",
            files={"file": ("demo.apkg", _package(), "application/octet-stream")},
        )
        assert again.status_code == 200, again.text
        assert again.json()["imported"] == 0
        assert again.json()["skipped"] == 2

        exported = await client.get(
            f"/api/study/export/anki?kb_id={kb['id']}&group_by=topic"
        )
        assert exported.status_code == 200, exported.text
        roundtrip = parse_apkg(exported.content)
        assert len(roundtrip.cards) == 2
        assert any(card.media for card in roundtrip.cards)
        assert any(
            "exam::网络" in card.tags for card in roundtrip.cards
        )
    finally:
        _cleanup_media(kb["id"])


async def test_import_rejects_invalid_archive(client, kb):
    resp = await client.post(
        f"/api/study/import/anki?kb_id={kb['id']}",
        files={"file": ("bad.apkg", b"not a zip", "application/octet-stream")},
    )
    assert resp.status_code == 400
    assert "牌组" in resp.json()["detail"]


def _parse(front: str, back: str, field_names=None):
    from app.services.anki_import import _parse_note

    return _parse_note(
        "note-1",
        f"{front}\x1f{back}",
        "",
        "model-1",
        "测试牌组",
        0,
        field_names or ["Front", "Back"],
    )


def test_parse_choice_options_without_separator():
    card = _parse(
        "根据页面内容，本页所说明的质量管理三大子过程是哪一组？"
        "<br>A规划质量管理、管理质量、控制质量"
        "<br>B规划质量、实施质量保证、控制质量"
        "<br>C质量规划、质量保证、质量控制"
        "<br>D数据采集、数据清洗、质量审计",
        "答案：A<br>解析：PMBOK 第六版把质量管理分为规划质量管理、管理质量、控制质量。",
    )
    assert card is not None
    assert card.question_type == "single_choice"
    assert card.question.startswith("根据页面内容")
    assert card.options == [
        "规划质量管理、管理质量、控制质量",
        "规划质量、实施质量保证、控制质量",
        "质量规划、质量保证、质量控制",
        "数据采集、数据清洗、质量审计",
    ]
    assert card.answer_json == {"correct_index": 0}
    assert "PMBOK" in card.question_json["explanation"]


def test_parse_options_from_back_and_multiple_answer_letters():
    card = _parse(
        "以下哪些属于缓存策略？",
        "A. TTL<br>B. LRU<br>C. TCP<br>答案：AB<br>解析：TTL 与 LRU 都可控制缓存。",
    )
    assert card is not None
    assert card.question_type == "multiple_choice"
    assert card.options == ["TTL", "LRU", "TCP"]
    assert card.answer_json == {"correct_indexes": [0, 1]}


def test_parse_separate_option_fields():
    from app.services.anki_import import _parse_note

    flds = "\x1f".join(["缓存命中率低时应该？", "扩容", "回源", "忽略", "B"])
    card = _parse_note(
        "note-2",
        flds,
        "",
        "model-2",
        "测试牌组",
        0,
        ["Question", "Option A", "Option B", "Option C", "Answer"],
    )
    assert card is not None
    assert card.question == "缓存命中率低时应该？"
    assert card.options == ["扩容", "回源", "忽略"]
    assert card.question_type == "single_choice"
    assert card.answer_json == {"correct_index": 1}


def test_parse_true_false_without_explicit_options():
    card = _parse("缓存一定提升数据一致性。", "答案：错误<br>解析：缓存可能带来不一致。")
    assert card is not None
    assert card.question_type == "true_false"
    assert card.options == ["正确", "错误"]
    assert card.answer_json == {"correct_index": 1}


def test_reparse_stored_short_answer_card_recovers_options():
    from app.services.anki_import import reparse_stored_anki_card

    fixed = reparse_stored_anki_card(
        "根据页面内容，本页所说明的质量管理三大子过程是哪一组？\n"
        "A规划质量管理、管理质量、控制质量\n"
        "B规划质量、实施质量保证、控制质量\n"
        "C质量规划、质量保证、质量控制\n"
        "D数据采集、数据清洗、质量审计",
        {"reference_answer": "A"},
        "",
    )
    assert fixed is not None
    assert fixed["question_type"] == "single_choice"
    assert fixed["options"][0] == "规划质量管理、管理质量、控制质量"
    assert fixed["answer_json"] == {"correct_index": 0}


def test_answer_with_option_text_containing_letters_stays_single_choice():
    card = _parse(
        "关键路径活动 B 延误时应优先采取哪项措施？",
        "A. 启动快速跟进策略，将活动B与后续活动并行执行"
        "<br>B. 重新评估活动B的依赖关系"
        "<br>C. 调整非关键路径资源"
        "<br>D. 对活动B实施赶工"
        "<br>正确答案：A. 启动快速跟进策略，将活动B与后续活动并行执行"
        "<br>解析：没有预算无法赶工，优先快速跟进。",
    )
    assert card is not None
    assert card.question_type == "single_choice"
    assert card.answer_json == {"correct_index": 0}


async def test_import_same_note_id_across_decks_does_not_hijack_cards(client, kb):
    from app.services.anki_export import AnkiCard, build_anki_package

    def package(deck: str, text: str) -> bytes:
        return build_anki_package(
            [
                AnkiCard(
                    key="shared-note-id",
                    deck=deck,
                    front_html=(
                        f"<div>{text}</div>"
                        "<div>A第一项</div><div>B第二项</div>"
                    ),
                    back_html="<div>答案：A</div>",
                    tags=[],
                    sort_field=text,
                )
            ],
            deck,
            created_at=FIXED_TIME,
        )

    for deck, text in (("牌组甲", "甲的问题？"), ("牌组乙", "乙的问题？")):
        resp = await client.post(
            f"/api/study/import/anki?kb_id={kb['id']}",
            files={"file": ("deck.apkg", package(deck, text), "application/octet-stream")},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["imported"] == 1
        assert resp.json()["updated"] == 0

    decks = (await client.get(f"/api/study/anki/decks?kb_id={kb['id']}")).json()
    counts = {item["name"]: item["count"] for item in decks}
    assert counts == {"牌组甲": 1, "牌组乙": 1}
