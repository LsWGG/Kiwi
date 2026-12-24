"""Anki `.apkg` 导入。

解析 Anki schema 11 集合（``collection.anki2`` / ``collection.anki21``），把
笔记转成 Kiwi 题库：识别单选、多选、判断、填空与简答题，保留牌组名、标签
和媒体文件。媒体复制到 ``/media/<kb_id>/anki-<token>/``，题目正文以纯文本
保存，媒体引用写入 ``question_json.media``，导出时可重新打包进牌组。
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import tempfile
import uuid
import zipfile
from dataclasses import dataclass, field
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import StudyQuestion
from app.services.object_store import get_object_store

MAX_APKG_BYTES = 300 * 1024 * 1024
MAX_MEDIA_FILE_BYTES = 25 * 1024 * 1024
MAX_MEDIA_TOTAL_BYTES = 300 * 1024 * 1024
MAX_NOTES = 20_000
MAX_TAGS = 40

COLLECTION_NAMES = ("collection.anki21", "collection.anki2")
TRUE_FALSE_OPTIONS = {
    ("正确", "错误"),
    ("对", "错"),
    ("true", "false"),
    ("True", "False"),
}

_CLOZE_RE = re.compile(r"\{\{c\d+::(.*?)(?:::[^{}]*)?\}\}", re.DOTALL)
_OPTION_FIELD_PATTERNS = (
    re.compile(r"^(?:option|choice|opt|选项|选择)?[\s_\-]*([A-H])$", re.I),
    re.compile(r"^([A-H])[\s_\-]*(?:选项|option|choice)$", re.I),
)
# 选项行支持：A. xxx / A、xxx / A) xxx / (A) xxx / A xxx / A规划xxx（字母后直接中文）
_OPTION_LINE_RE = re.compile(
    r"^\s*(?:[\(（]\s*([A-Ha-h])\s*[\)）]"
    r"|([A-Ha-h])\s*(?:[.．、\)）:：]|\s+|(?=[^\sA-Za-z0-9])))"
    r"\s*(.+?)\s*$"
)
_INLINE_OPTION_RE = re.compile(
    r"(?:^|(?<=\s))([A-Ha-h])\s*"
    r"(?:[.．、\)）:：]|\s+|(?=[^\sA-Za-z0-9]))\s*"
)
_ANSWER_RE = re.compile(
    r"^(?:答案|正确答案|参考答案|answer|correct\s*answer)\s*[:：]?\s*(.*)$", re.I
)
_EXPLANATION_RE = re.compile(r"^(?:答案解析|解析|解释|explanation)\s*[:：]\s*(.*)$", re.I)
_SOUND_RE = re.compile(r"\[sound:([^\]]+)\]")
_BLANK_RE = re.compile(r"_{2,}|＿{2,}|[（(]\s*[）)]")
_BOOL_TOKENS = {
    "正确": 0,
    "对": 0,
    "是": 0,
    "√": 0,
    "✓": 0,
    "true": 0,
    "t": 0,
    "yes": 0,
    "y": 0,
    "错误": 1,
    "错": 1,
    "否": 1,
    "×": 1,
    "✗": 1,
    "false": 1,
    "f": 1,
    "no": 1,
    "n": 1,
}


class AnkiImportError(ValueError):
    """牌组无法解析时抛出，路由层转成 400。"""


@dataclass
class ParsedCard:
    deck: str
    question: str
    options: list[str]
    question_type: str
    question_json: dict[str, Any]
    answer_json: dict[str, Any]
    difficulty: str
    tags: list[str]
    media: list[str] = field(default_factory=list)


@dataclass
class ParsedDeck:
    cards: list[ParsedCard]
    media_names: dict[str, str]  # zip 内索引 -> 原始文件名
    skipped: int = 0


@dataclass
class AnkiImportResult:
    imported: int
    skipped: int
    media_files: int
    decks: list[str]
    updated: int = 0


class _HtmlText(HTMLParser):
    """把 Anki 字段 HTML 转成带换行的纯文本，并收集图片 / 音频引用。"""

    _BLOCK_TAGS = {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
        "table",
        "tr",
        "blockquote",
        "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.media: list[tuple[str, str]] = []  # (src, kind)
        self._skip_depth = 0
        self._list_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in {"script", "style"}:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "img":
            src = dict(attrs).get("src") or ""
            if src:
                self.media.append((src, "image"))
            self.parts.append("\n")
        elif tag in {"audio", "video"}:
            src = dict(attrs).get("src") or ""
            if src:
                self.media.append((src, tag))
            self.parts.append("\n")
        elif tag in self._BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in self._BLOCK_TAGS or tag in {"li", "td", "th"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.parts.append(data)

    def text(self) -> str:
        raw = "".join(self.parts).replace("\xa0", " ")
        lines = [line.strip() for line in raw.splitlines()]
        cleaned: list[str] = []
        for line in lines:
            if line:
                cleaned.append(line)
            elif cleaned and cleaned[-1] != "":
                cleaned.append("")
        return "\n".join(cleaned).strip()


def _html_text(value: str) -> tuple[str, list[tuple[str, str]]]:
    parser = _HtmlText()
    try:
        parser.feed(value or "")
        parser.close()
    except Exception:  # noqa: BLE001 - 损坏的 HTML 不应中断整个导入
        return html.unescape(re.sub(r"<[^>]+>", " ", value or "")).strip(), parser.media
    return parser.text(), parser.media


def _clean_tags(raw: str) -> list[str]:
    tags = []
    for item in re.split(r"\s+", raw or ""):
        item = item.strip()
        if not item or item.lower() == "kiwi":
            continue
        tags.append(item[:64])
    return tags[:MAX_TAGS]


def normalize_deck_name(value: str) -> str:
    """把 Anki 子牌组层级分隔符 ``::`` 转为更易读的「 / 」。"""
    text = re.sub(r"\s*::\s*", " / ", str(value or "").strip())
    text = re.sub(r"(?:\s*/\s*)+", " / ", text).strip(" /")
    return text[:120] or "未分类"


def _difficulty(tags: list[str]) -> str:
    for tag in tags:
        if tag.startswith("difficulty::"):
            value = tag.split("::", 1)[1]
            if value in {"basic", "medium", "hard"}:
                return value
    return "basic"


def _strip_option_prefix(line: str) -> str:
    text = line.strip()
    while text[:2] in ("- ", "• ", "* "):
        text = text[2:].strip()
    return text


def _parse_option_line(line: str) -> tuple[str, str] | None:
    text = _strip_option_prefix(line)
    match = _OPTION_LINE_RE.match(text)
    if not match:
        return None
    letter = (match.group(1) or match.group(2) or "").upper()
    body = (match.group(3) or "").strip()
    if not letter or not body:
        return None
    return letter, body


def _parse_inline_options(line: str) -> list[str] | None:
    text = _strip_option_prefix(line)
    matches = list(_INLINE_OPTION_RE.finditer(text))
    if len(matches) < 2:
        return None
    letters = [match.group(1).upper() for match in matches]
    if letters != [chr(ord("A") + index) for index in range(len(letters))]:
        return None
    options: list[str] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end() : end].strip()
        if not body:
            return None
        options.append(body)
    return options


def _extract_options(lines: list[str]) -> tuple[list[str], list[str]]:
    """从文本行中识别连续的 A/B/C… 选项块，返回 (选项, 剩余行)。

    选项块可以在任意位置（常见于背面字段放在答案之前）；兼容带标点、
    空白分隔、字母后直接跟中文（如 ``A规划质量管理、管理质量、控制质量``）
    以及同一行内用空格分隔的多个选项。
    """
    runs: list[tuple[int, int, list[str]]] = []
    index = 0
    while index < len(lines):
        first = _parse_option_line(lines[index])
        if first and first[0] == "A":
            options = [first[1]]
            cursor = index + 1
            expected = "B"
            while cursor < len(lines) and expected <= "H":
                parsed = _parse_option_line(lines[cursor])
                if not parsed or parsed[0] != expected:
                    break
                options.append(parsed[1])
                expected = chr(ord(expected) + 1)
                cursor += 1
            if len(options) >= 2:
                runs.append((index, cursor, options))
                index = cursor
                continue
        index += 1
    if runs:
        start, end, options = max(runs, key=lambda item: (len(item[2]), -item[0]))
        return options, lines[:start] + lines[end:]
    for index, line in enumerate(lines):
        inline = _parse_inline_options(line)
        if inline:
            return inline, lines[:index] + lines[index + 1 :]
    return [], list(lines)


def _option_field_indexes(field_names: list[str] | None) -> list[tuple[str, int]]:
    matches: list[tuple[str, int]] = []
    for index, raw_name in enumerate(field_names or []):
        name = str(raw_name or "").strip()
        if not name:
            continue
        for pattern in _OPTION_FIELD_PATTERNS:
            match = pattern.match(name)
            if match:
                matches.append((match.group(1).upper(), index))
                break
    if len(matches) >= 2:
        letters = [letter for letter, _ in matches]
        if letters == [chr(ord("A") + index) for index in range(len(letters))]:
            return matches
    return []


def _boolean_index(value: str) -> int | None:
    text = str(value or "").strip().strip(" \t\r\n。.!！;；：:")
    if not text:
        return None
    return _BOOL_TOKENS.get(text.lower())


def _answer_indexes(value: str, options: list[str]) -> list[int]:
    text = str(value or "").strip()
    if not text or not options:
        return []

    def _indexes_from_letters(letters: str) -> list[int]:
        indexes = {ord(ch.upper()) - ord("A") for ch in letters}
        return sorted(index for index in indexes if 0 <= index < len(options))

    # 优先解析「A. 选项全文」这类带选项前缀的答案，不能继续扫描全文里的字母
    # （如题干/选项文本中的“活动B”会被误判成多选）。
    label = re.match(
        r"^(?:[\(（]\s*([A-Ha-h])\s*[\)）]|([A-Ha-h])\s*[.．、\)）:：])\s*(.*)$",
        text,
        re.S,
    )
    if label:
        letter = (label.group(1) or label.group(2) or "").upper()
        rest = (label.group(3) or "").strip()
        result = _indexes_from_letters(letter)
        if rest and re.fullmatch(
            r"[A-Ha-h](?:\s*[,，、;；/|]?\s*[A-Ha-h])*[.。]?", rest
        ):
            result = sorted(set(result) | set(_indexes_from_letters(rest)))
        if result:
            return result

    # 纯字母答案：A / B / AB / A、C / a（大小写均可，但避免把英文单词当选项）。
    compact = re.sub(r"[\s,，、;；/|·.。]+", "", text)
    if re.fullmatch(r"[A-H]{1,8}", compact) or (
        len(compact) <= 2 and re.fullmatch(r"[a-h]+", compact)
    ):
        result = _indexes_from_letters(compact)
        if result:
            return result

    # 「选 B」「选择 A、C」等明确表述。
    for match in re.finditer(r"(?:应?选|选择)\s*[：:]?\s*([A-Ha-h]{1,8})", text):
        result = _indexes_from_letters(match.group(1))
        if result:
            return result

    normalized = re.sub(r"\s+", "", text)
    if normalized:
        for index, option in enumerate(options):
            if normalized == re.sub(r"\s+", "", str(option)):
                return [index]
    return []


def _match_option_text(value: str, options: list[str]) -> int | None:
    normalized = re.sub(r"\s+", "", str(value or ""))
    if not normalized:
        return None
    for index, option in enumerate(options):
        option_text = re.sub(r"\s+", "", str(option))
        if option_text and normalized == option_text:
            return index
    for index, option in enumerate(options):
        option_text = re.sub(r"\s+", "", str(option))
        if len(option_text) >= 2 and normalized.startswith(option_text):
            return index
    return None


def _parse_back(
    back: str, options: list[str], question: str
) -> tuple[str, dict[str, Any], str, str]:
    """返回 (题型, answer_json, 解析, 原始答案文本)。"""
    lines = [line.strip() for line in back.splitlines() if line.strip()]
    answer_value = ""
    explanation_lines: list[str] = []
    other_lines: list[str] = []
    for line in lines:
        explanation_match = _EXPLANATION_RE.match(line)
        if explanation_match:
            explanation_lines.append(explanation_match.group(1).strip())
            continue
        if line.startswith("来源："):
            continue
        answer_match = _ANSWER_RE.match(line)
        if answer_match and not answer_value:
            answer_value = answer_match.group(1).strip()
            continue
        other_lines.append(line)

    answer_line_index = -1
    if not answer_value and options:
        for index, line in enumerate(other_lines):
            if _answer_indexes(line, options) or _match_option_text(line, options) is not None:
                answer_value = line
                answer_line_index = index
                break
    if not answer_value and not options:
        for index, line in enumerate(other_lines):
            if _boolean_index(line) is not None:
                answer_value = line
                answer_line_index = index
                break

    explanation_parts = explanation_lines + [
        line for index, line in enumerate(other_lines) if index != answer_line_index
    ]
    explanation = "\n".join(part for part in explanation_parts if part).strip()

    cloze_answers = [match.group(1).strip() for match in _CLOZE_RE.finditer(question)]
    if cloze_answers:
        return (
            "fill_blank",
            {"accepted_answers": [answer for answer in cloze_answers if answer]},
            explanation,
            " / ".join(cloze_answers),
        )

    bool_index = _boolean_index(answer_value) if answer_value else None
    if not options and bool_index is not None:
        return "true_false", {"correct_index": bool_index}, explanation, answer_value

    if options:
        indexes = _answer_indexes(answer_value, options)
        if not indexes and answer_value:
            matched = _match_option_text(answer_value, options)
            if matched is not None:
                indexes = [matched]
        if not indexes and not answer_value:
            for line in other_lines:
                matched = _match_option_text(line, options)
                if matched is not None:
                    indexes = [matched]
                    answer_value = line
                    break
        if not indexes and len(options) == 2 and bool_index is not None:
            indexes = [bool_index]
        if not indexes and len(options) == 2:
            indexes = [0]
        if indexes:
            lowered = {option.strip().lower() for option in options}
            if len(options) == 2 and tuple(option.strip() for option in options) in TRUE_FALSE_OPTIONS:
                qtype = "true_false"
            elif len(options) == 2 and lowered in {("正确", "错误"), ("true", "false")}:
                qtype = "true_false"
            elif len(indexes) > 1:
                qtype = "multiple_choice"
            else:
                qtype = "single_choice"
            if qtype == "multiple_choice":
                return qtype, {"correct_indexes": indexes}, explanation, answer_value
            return qtype, {"correct_index": indexes[0]}, explanation, answer_value

    if _BLANK_RE.search(question):
        accepted = [answer_value] if answer_value else []
        if not accepted and other_lines:
            accepted = [other_lines[0]]
        return (
            "fill_blank",
            {"accepted_answers": [item for item in accepted if item]},
            explanation,
            answer_value,
        )

    reference = answer_value or back.strip()
    return (
        "short_answer",
        {"reference_answer": reference, "key_points": []},
        explanation,
        answer_value,
    )


def reparse_stored_anki_card(
    question_text: str, answer_json: dict[str, Any] | None, explanation: str
) -> dict[str, Any] | None:
    """尝试用最新解析规则修复已入库的短答题（选项未被旧版识别的情况）。"""
    question_lines = [line.strip() for line in str(question_text or "").splitlines() if line.strip()]
    if not question_lines:
        return None
    options, remaining = _extract_options(question_lines)
    stem = "\n".join(remaining).strip() or str(question_text or "").strip()

    reference = str((answer_json or {}).get("reference_answer") or "")
    back_parts: list[str] = []
    seen: set[str] = set()
    for part in (reference, explanation or ""):
        for line in str(part or "").splitlines():
            cleaned = line.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                back_parts.append(cleaned)
    back_text = "\n".join(back_parts)
    if not options:
        back_options, back_remaining = _extract_options(back_parts)
        if back_options:
            options = back_options
            back_text = "\n".join(back_remaining)
    if not options and _boolean_index(back_parts[0] if back_parts else "") is None:
        return None
    qtype, answer_data, new_explanation, _ = _parse_back(back_text, options, stem)
    if qtype == "true_false" and not options:
        options = ["正确", "错误"]
    if qtype == "short_answer" and not options:
        return None
    return {
        "question": stem,
        "options": options,
        "question_type": qtype,
        "answer_json": answer_data,
        "explanation": new_explanation,
    }

def _media_basename(src: str) -> str:
    raw = unquote(src.split("?", 1)[0].split("#", 1)[0]).replace("\\", "/")
    return raw.rsplit("/", 1)[-1]


def _media_lookup(media_names: dict[str, str]) -> dict[str, str]:
    """原始文件名 / 去扩展名文件名 -> zip 内索引。"""
    lookup: dict[str, str] = {}
    for index, name in media_names.items():
        lookup.setdefault(name.strip(), index)
        lookup.setdefault(Path(name).name, index)
    return lookup


def parse_apkg(payload: bytes) -> ParsedDeck:
    if not payload:
        raise AnkiImportError("牌组文件为空")
    if len(payload) > MAX_APKG_BYTES:
        raise AnkiImportError("牌组文件超过 300 MB 上限")
    try:
        archive = zipfile.ZipFile(BytesIO(payload))
    except zipfile.BadZipFile as exc:
        raise AnkiImportError("不是有效的 .apkg 牌组文件") from exc

    with archive:
        names = set(archive.namelist())
        collection = next((name for name in COLLECTION_NAMES if name in names), None)
        if collection is None:
            if "collection.anki21b" in names:
                raise AnkiImportError(
                    "该牌组使用新版 Anki 压缩格式，请在 Anki 导出时勾选"
                    "「支持旧版 Anki 版本」后重试"
                )
            raise AnkiImportError("牌组中缺少 collection.anki2 集合文件")
        if archive.getinfo(collection).file_size > MAX_APKG_BYTES:
            raise AnkiImportError("牌组集合解压后超过 300 MB 上限")
        collection_bytes = archive.read(collection)
        media_names: dict[str, str] = {}
        if "media" in names:
            try:
                raw_media = json.loads(archive.read("media").decode("utf-8") or "{}")
                if isinstance(raw_media, dict):
                    media_names = {
                        str(index): str(name)
                        for index, name in raw_media.items()
                        if str(name).strip()
                    }
            except (ValueError, UnicodeDecodeError):
                media_names = {}

        with tempfile.TemporaryDirectory(prefix="kiwi-anki-import-") as tmp:
            path = Path(tmp) / "collection.db"
            path.write_bytes(collection_bytes)
            cards = _read_collection(path, media_names)

    if not cards.cards and not cards.skipped:
        raise AnkiImportError("牌组中没有可导入的卡片")
    return cards


def _read_collection(path: Path, media_names: dict[str, str]) -> ParsedDeck:
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise AnkiImportError("牌组集合无法打开，可能已损坏") from exc
    cards: list[ParsedCard] = []
    skipped = 0
    try:
        try:
            model_meta_by_id: dict[str, tuple[int, list[str]]] = {}
            row = connection.execute("SELECT models FROM col LIMIT 1").fetchone()
            if row and row[0]:
                try:
                    models = json.loads(row[0])
                    if isinstance(models, dict):
                        for model_id, model in models.items():
                            if not isinstance(model, dict):
                                continue
                            field_names = [
                                str(field.get("name") or "")
                                for field in (model.get("flds") or [])
                                if isinstance(field, dict)
                            ]
                            model_meta_by_id[str(model_id)] = (
                                int(model.get("type") or 0),
                                field_names,
                            )
                except (ValueError, TypeError):
                    model_meta_by_id = {}
            deck_names: dict[str, str] = {}
            row = connection.execute("SELECT decks FROM col LIMIT 1").fetchone()
            if row and row[0]:
                try:
                    decks = json.loads(row[0])
                    if isinstance(decks, dict):
                        deck_names = {
                            str(deck_id): str(deck.get("name") or "").strip()
                            for deck_id, deck in decks.items()
                            if isinstance(deck, dict)
                        }
                except (ValueError, TypeError):
                    deck_names = {}

            deck_by_note: dict[str, str] = {}
            for nid, did in connection.execute("SELECT nid, did FROM cards"):
                deck_by_note.setdefault(str(nid), deck_names.get(str(did), ""))

            for nid, flds, tags_raw, mid in connection.execute(
                "SELECT id, flds, tags, mid FROM notes"
            ):
                if len(cards) >= MAX_NOTES:
                    skipped += 1
                    continue
                model_type, field_names = model_meta_by_id.get(
                    str(mid), (0, [])
                )
                card = _parse_note(
                    str(nid),
                    str(flds or ""),
                    str(tags_raw or ""),
                    str(mid or ""),
                    deck_by_note.get(str(nid), ""),
                    model_type,
                    field_names,
                )
                if card is None:
                    skipped += 1
                else:
                    cards.append(card)
        except sqlite3.Error as exc:
            raise AnkiImportError("牌组集合格式无法识别，可能已损坏") from exc
    finally:
        connection.close()
    return ParsedDeck(cards=cards, media_names=media_names, skipped=skipped)


def _parse_note(
    note_id: str,
    flds: str,
    tags_raw: str,
    model_id: str,
    deck_raw: str,
    model_type: int,
    field_names: list[str] | None = None,
) -> ParsedCard | None:
    fields = flds.split("\x1f")
    if not fields or not fields[0].strip():
        return None
    parsed_fields = [_html_text(raw) for raw in fields]
    front_text, front_media = parsed_fields[0]
    if not front_text.strip():
        return None

    tags = _clean_tags(tags_raw)
    deck_name = normalize_deck_name(deck_raw)
    is_cloze = model_type == 1 or "{{c" in fields[0]
    question_text = front_text
    if is_cloze:
        question_text = _CLOZE_RE.sub("____", front_text)

    media = [
        src for _, media_list in parsed_fields for src, _ in media_list if src
    ]
    for sound in _SOUND_RE.findall(flds):
        media.append(sound)

    option_fields = [] if is_cloze else _option_field_indexes(field_names)
    option_field_indexes = {index for _, index in option_fields}
    field_options: list[str] = []
    for _, index in option_fields:
        text = parsed_fields[index][0] if index < len(parsed_fields) else ""
        value = " ".join(line.strip() for line in text.splitlines() if line.strip())
        field_options.append(value)

    back_parts = [
        text
        for index, (text, _) in enumerate(parsed_fields)
        if index > 0 and index not in option_field_indexes and text.strip()
    ]
    back_text = "\n".join(back_parts)

    front_lines = [line.strip() for line in question_text.splitlines() if line.strip()]
    if is_cloze:
        options: list[str] = []
        question_lines = front_lines
    else:
        options, front_remaining = _extract_options(front_lines)
        if not options and field_options:
            options = field_options
        if not options:
            back_lines = [
                line.strip() for line in back_text.splitlines() if line.strip()
            ]
            back_options, back_remaining = _extract_options(back_lines)
            if back_options:
                options = back_options
                back_text = "\n".join(back_remaining)
        question_lines = front_remaining
    question = "\n".join(question_lines).strip() or question_text.strip()
    if not question:
        return None

    question_type, answer_json, explanation, _ = _parse_back(
        back_text, options, front_text if is_cloze else question
    )
    if question_type == "true_false" and not options:
        options = ["正确", "错误"]
    question_json: dict[str, Any] = {
        "question": question,
        "options": options,
        "explanation": explanation,
        "anki_tags": tags,
        "deck": deck_name,
        "anki_note_id": note_id,
    }
    return ParsedCard(
        deck=deck_name,
        question=question,
        options=options,
        question_type=question_type,
        question_json=question_json,
        answer_json=answer_json,
        difficulty=_difficulty(tags),
        tags=tags,
        media=media,
    )

def _safe_filename(value: str, fallback: str) -> str:
    name = Path(value.replace("\\", "/")).name.strip()
    name = re.sub(r"[\x00-\x1f/:*?\"<>|]+", "_", name).strip("._ ")
    if not name:
        return fallback
    if len(name) > 120:
        stem, suffix = Path(name).stem[:90], Path(name).suffix[:20]
        name = f"{stem}{suffix}"
    return name


async def _store_media(
    payload: bytes,
    media_names: dict[str, str],
    used: set[str],
    kb_id: uuid.UUID,
) -> tuple[dict[str, dict[str, str]], int]:
    """把被题目引用的媒体写入对象存储，返回引用名 -> 媒体描述。"""
    lookup = _media_lookup(media_names)
    if not used:
        return {}, 0
    token = uuid.uuid4().hex[:12]
    store = get_object_store()
    stored: dict[str, dict[str, str]] = {}
    entry_by_index: dict[str, dict[str, str]] = {}
    used_names: set[str] = set()
    written = 0
    total = 0
    image_suffixes = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp"}
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        for src in sorted(used):
            index = lookup.get(_media_basename(src)) or lookup.get(src.strip())
            if index is None or index not in media_names:
                continue
            if index in entry_by_index:
                stored[src] = entry_by_index[index]
                continue
            try:
                info = archive.getinfo(index)
            except KeyError:
                continue
            if info.file_size > MAX_MEDIA_FILE_BYTES:
                continue
            total += info.file_size
            if total > MAX_MEDIA_TOTAL_BYTES:
                break
            content = archive.read(index)
            original = media_names[index]
            name = _safe_filename(original, f"media-{index}")
            candidate = name
            suffix = Path(name).suffix
            counter = 2
            while candidate in used_names:
                candidate = f"{Path(name).stem}-{counter}{suffix}"
                counter += 1
            used_names.add(candidate)
            await store.save_bytes(
                f"media/{kb_id}/anki-{token}/{candidate}",
                content,
                content_type=(
                    "image/svg+xml"
                    if suffix.lower() == ".svg"
                    else f"image/{suffix.lstrip('.').lower()}"
                    if suffix.lower() in image_suffixes
                    else "application/octet-stream"
                ),
            )
            url = store.media_url(f"media/{kb_id}/anki-{token}/{candidate}")
            entry = {
                "url": url,
                "name": original,
                "kind": "image" if Path(original).suffix.lower() in image_suffixes else "file",
            }
            entry_by_index[index] = entry
            stored[src] = entry
            written += 1
    return stored, written


def _fingerprint(kb_id: uuid.UUID, card: ParsedCard) -> str:
    raw = json.dumps(
        {
            "deck": card.deck,
            "question": card.question,
            "options": card.options,
            "answer": card.answer_json,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(f"anki:{kb_id}:{raw}".encode("utf-8")).hexdigest()


def _question_key(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


async def import_anki_package(
    session: AsyncSession,
    kb_id: uuid.UUID,
    payload: bytes,
) -> AnkiImportResult:
    parsed = parse_apkg(payload)
    if not parsed.cards:
        raise AnkiImportError("牌组中没有可导入的卡片")

    used_media = {src for card in parsed.cards for src in card.media}
    media_by_src, media_count = await _store_media(
        payload, parsed.media_names, used_media, kb_id
    )

    fingerprints: dict[str, ParsedCard] = {}
    for card in parsed.cards:
        fingerprints.setdefault(_fingerprint(kb_id, card), card)

    existing_rows = (
        (
            await session.execute(
                select(StudyQuestion).where(
                    StudyQuestion.kb_id == kb_id,
                    StudyQuestion.question_json["deck"].astext.isnot(None),
                    StudyQuestion.question_json["deck"].astext != "",
                )
            )
        )
        .scalars()
        .all()
    )
    by_fingerprint = {row.fingerprint: row for row in existing_rows}
    # 不同牌组文件可能复用同一 Anki note id（第三方导出的牌组常见），
    # 重导入更新必须限定在同一牌组内，否则会把别的牌组卡片改到当前牌组。
    by_deck_note_id: dict[tuple[str, str], StudyQuestion] = {}
    by_deck_question: dict[tuple[str, str], StudyQuestion] = {}
    for row in existing_rows:
        qj = row.question_json or {}
        deck = str(qj.get("deck") or "")
        note_id = str(qj.get("anki_note_id") or "")
        if deck and note_id:
            by_deck_note_id.setdefault((deck, note_id), row)
        question_key = _question_key(str(qj.get("question") or ""))
        if deck and question_key:
            by_deck_question.setdefault((deck, question_key), row)

    imported = 0
    updated = 0
    decks: list[str] = []
    for fingerprint, card in fingerprints.items():
        if fingerprint in by_fingerprint:
            continue
        question_json = dict(card.question_json)
        refs = [
            media_by_src[src]
            for src in dict.fromkeys(card.media)
            if src in media_by_src
        ]
        if refs:
            question_json["media"] = refs
        note_id = str(card.question_json.get("anki_note_id") or "")
        target = (
            by_deck_note_id.get((card.deck, note_id))
            if note_id
            else None
        )
        if target is None:
            target = by_deck_question.get((card.deck, _question_key(card.question)))
        if target is not None:
            # 重新导入同一牌组时原地更新题型与选项（保留已有个体 FSRS 进度）。
            old_qj = dict(target.question_json or {})
            if "anki_fsrs" in old_qj:
                question_json["anki_fsrs"] = old_qj["anki_fsrs"]
            old_fp = target.fingerprint
            target.fingerprint = fingerprint
            target.question_type = card.question_type
            target.question_json = question_json
            target.answer_json = card.answer_json
            target.difficulty = card.difficulty
            target.cache_status = "active"
            by_fingerprint.pop(old_fp, None)
            by_fingerprint[fingerprint] = target
            updated += 1
        else:
            row = StudyQuestion(
                kb_id=kb_id,
                fingerprint=fingerprint,
                question_type=card.question_type,
                question_json=question_json,
                body_json={},
                answer_json=card.answer_json,
                difficulty=card.difficulty,
                confidence_level="unverified",
                cache_status="active",
            )
            session.add(row)
            by_fingerprint[fingerprint] = row
            imported += 1
        if card.deck not in decks:
            decks.append(card.deck)
    await session.commit()
    return AnkiImportResult(
        imported=imported,
        skipped=len(parsed.cards) - imported - updated + parsed.skipped,
        media_files=media_count,
        decks=decks,
        updated=updated,
    )
