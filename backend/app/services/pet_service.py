"""桌面宠物库：多宠物管理、动作编排、SVG 资源与导入导出。

不新增数据库表：宠物库配置保存在 ``data_dir/desktop-pet.json``；导入 / 上传的
SVG 经安全清洗后写入对象存储 ``media/pet/``，通过统一 ``/media`` 路由读取。
宠物包（zip）结构与主题插件一致：``pet.json`` + 可选 ``README.md`` + ``assets/``。
"""

from __future__ import annotations

import copy
import io
import json
import os
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.services.object_store import ObjectStoreError, get_object_store

PET_TRIGGERS = ("idle", "click", "drag", "auto", "idle_long", "study", "arrive")
PET_ANIMATIONS = (
    "none",
    "float",
    "bounce",
    "sway",
    "hop",
    "spin",
    "pulse",
    "shake",
    "sleep",
    "wander",
    "stretch",
)
TRIGGER_LABELS = {
    "idle": "待机",
    "click": "点击",
    "drag": "拖动",
    "auto": "随机自动",
    "idle_long": "长时间无操作",
    "study": "学习模式",
    "arrive": "进入页面",
}
ANIMATION_LABELS = {
    "none": "静止",
    "float": "漂浮",
    "bounce": "弹跳",
    "sway": "摇摆",
    "hop": "蹦跳",
    "spin": "转圈",
    "pulse": "呼吸",
    "shake": "抖动",
    "sleep": "打盹",
    "wander": "漫步",
    "stretch": "伸懒腰",
}

MAX_SVG_BYTES = 512 * 1024
MAX_PACKAGE_BYTES = 8 * 1024 * 1024
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ACTIONS = 24
MAX_LINES = 12
MIN_SIZE = 64
MAX_SIZE = 320
DEFAULT_NAME = "小猕猴桃"
DEFAULT_SIZE = 120
DEFAULT_DURATION_MS = 1600
MIN_DURATION_MS = 600
MAX_DURATION_MS = 8000
BUILTIN_PET_ID = "builtin-kiwi"
BUILTIN_PET_KEY = "kiwi"

_ACTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
_PET_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")

_FORBIDDEN_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "audio",
    "video",
    "canvas",
    "handler",
    "listener",
}
_SAFE_IMAGE_PREFIXES = (
    "data:image/png",
    "data:image/jpeg",
    "data:image/jpg",
    "data:image/gif",
    "data:image/webp",
)
_URL_RE = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE | re.DOTALL)


class PetError(ValueError):
    """宠物配置 / 上传文件不合法时抛出。"""


class PetConflictError(PetError):
    """导入的宠物标识已存在且未选择覆盖。"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_actions() -> list[dict[str, Any]]:
    return [
        {
            "id": "idle",
            "name": "安静待机",
            "trigger": "idle",
            "animation": "float",
            "lines": [],
            "weight": 1,
            "enabled": True,
            "duration_ms": DEFAULT_DURATION_MS,
            "svg": None,
        },
        {
            "id": "greet",
            "name": "打招呼",
            "trigger": "click",
            "animation": "bounce",
            "lines": [
                "今天也要加油呀～",
                "嗨，我在这里！",
                "别担心，我会一直陪着你。",
                "要不要休息一下，喝口水？",
                "又见面啦，今天想学点什么？",
            ],
            "weight": 1,
            "enabled": True,
            "duration_ms": 1600,
            "svg": None,
        },
        {
            "id": "drag",
            "name": "被拎起来",
            "trigger": "drag",
            "animation": "sway",
            "lines": ["哇，要带我去哪里？", "轻一点，我有点晕…"],
            "weight": 1,
            "enabled": True,
            "duration_ms": 1200,
            "svg": None,
        },
        {
            "id": "arrive",
            "name": "欢迎回来",
            "trigger": "arrive",
            "animation": "hop",
            "lines": ["欢迎回来，今天也要好好学习哦！", "我在这儿等你很久啦～"],
            "weight": 1,
            "enabled": True,
            "duration_ms": 1800,
            "svg": None,
        },
        {
            "id": "study",
            "name": "学习陪伴",
            "trigger": "study",
            "animation": "pulse",
            "lines": [
                "专注学习的样子真好看！",
                "累了就歇一会儿，我帮你看着进度。",
                "今天的目标完成了吗？",
            ],
            "weight": 1,
            "enabled": True,
            "duration_ms": 2200,
            "svg": None,
        },
        {
            "id": "stretch",
            "name": "伸懒腰",
            "trigger": "auto",
            "animation": "stretch",
            "lines": ["伸个懒腰～", "呼——休息一下"],
            "weight": 2,
            "enabled": True,
            "duration_ms": 1800,
            "svg": None,
        },
        {
            "id": "peek",
            "name": "东张西望",
            "trigger": "auto",
            "animation": "sway",
            "lines": ["咦，那边有什么？", "看看你在忙什么～"],
            "weight": 2,
            "enabled": True,
            "duration_ms": 1600,
            "svg": None,
        },
        {
            "id": "spin",
            "name": "转个圈",
            "trigger": "auto",
            "animation": "spin",
            "lines": ["转个圈给你看！"],
            "weight": 1,
            "enabled": True,
            "duration_ms": 1400,
            "svg": None,
        },
        {
            "id": "walk",
            "name": "四处走走",
            "trigger": "auto",
            "animation": "wander",
            "lines": ["四处走走～"],
            "weight": 1,
            "enabled": True,
            "duration_ms": 2200,
            "svg": None,
        },
        {
            "id": "nap",
            "name": "打个盹",
            "trigger": "idle_long",
            "animation": "sleep",
            "lines": ["Zzz… 我打个盹儿。", "有点困了，一起休息一下吧…"],
            "weight": 1,
            "enabled": True,
            "duration_ms": 3200,
            "svg": None,
        },
    ]


def _default_pet() -> dict[str, Any]:
    return {
        "id": BUILTIN_PET_ID,
        "key": BUILTIN_PET_KEY,
        "name": DEFAULT_NAME,
        "description": "Kiwi 内置桌面宠物：一颗住在果心里的毛茸茸小猕猴桃。",
        "author": "Kiwi",
        "version": "1.0.0",
        "builtin": True,
        "size": DEFAULT_SIZE,
        "smart": True,
        "actions": _default_actions(),
    }


def config_path() -> Path:
    return settings.data_dir / "desktop-pet.json"


def _normalize_svg(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    url = raw.get("url")
    if not isinstance(url, str) or not url.startswith("/media/pet/"):
        return None
    try:
        size = int(raw.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return {
        "url": url,
        "filename": str(raw.get("filename") or "")[:200],
        "size": max(0, size),
        "updated_at": str(raw.get("updated_at") or ""),
    }


def _normalize_action(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    action_id = str(raw.get("id") or "").strip()
    if not _ACTION_ID_RE.match(action_id):
        action_id = f"act-{uuid.uuid4().hex[:10]}"
    name = str(raw.get("name") or "").strip()[:40] or "动作"
    trigger = str(raw.get("trigger") or "auto")
    if trigger not in PET_TRIGGERS:
        trigger = "auto"
    animation = str(raw.get("animation") or "bounce")
    if animation not in PET_ANIMATIONS:
        animation = "bounce"
    lines: list[str] = []
    for item in raw.get("lines") or []:
        if not isinstance(item, (str, int, float)):
            continue
        text = str(item).strip()[:200]
        if text:
            lines.append(text)
        if len(lines) >= MAX_LINES:
            break
    try:
        weight = int(raw.get("weight") or 1)
    except (TypeError, ValueError):
        weight = 1
    weight = max(1, min(10, weight))
    try:
        duration = int(raw.get("duration_ms") or DEFAULT_DURATION_MS)
    except (TypeError, ValueError):
        duration = DEFAULT_DURATION_MS
    duration = max(MIN_DURATION_MS, min(MAX_DURATION_MS, duration))
    return {
        "id": action_id,
        "name": name,
        "trigger": trigger,
        "animation": animation,
        "lines": lines,
        "weight": weight,
        "enabled": raw.get("enabled") is not False,
        "duration_ms": duration,
        "svg": _normalize_svg(raw.get("svg")),
    }


def _normalize_actions(raw: Any, *, fallback_defaults: bool) -> list[dict[str, Any]]:
    if raw is None:
        return _default_actions() if fallback_defaults else []
    if not isinstance(raw, list):
        return _default_actions() if fallback_defaults else []
    actions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw[:MAX_ACTIONS]:
        action = _normalize_action(item)
        if action is None or action["id"] in seen:
            continue
        seen.add(action["id"])
        actions.append(action)
    return actions


def _normalize_pet(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    pet_id = str(raw.get("id") or "").strip()
    if not pet_id:
        pet_id = uuid.uuid4().hex[:12]
    key = str(raw.get("key") or "").strip().lower()
    if not _PET_KEY_RE.match(key):
        key = f"pet-{pet_id[:10]}" if pet_id != BUILTIN_PET_ID else BUILTIN_PET_KEY
    name = str(raw.get("name") or "").strip()[:40]
    if not name:
        name = "未命名宠物"
    pet = {
        "id": pet_id,
        "key": key,
        "name": name,
        "description": str(raw.get("description") or "")[:600],
        "author": str(raw.get("author") or "")[:80],
        "version": str(raw.get("version") or "1.0.0")[:32],
        "builtin": False,
        "size": DEFAULT_SIZE,
        "smart": True,
        "actions": [],
    }
    try:
        pet["size"] = max(MIN_SIZE, min(MAX_SIZE, int(raw.get("size") or DEFAULT_SIZE)))
    except (TypeError, ValueError):
        pet["size"] = DEFAULT_SIZE
    if isinstance(raw.get("smart"), bool):
        pet["smart"] = raw["smart"]
    if "actions" in raw:
        pet["actions"] = _normalize_actions(raw.get("actions"), fallback_defaults=False)
    return pet


def _normalize_library(raw: Any) -> dict[str, Any]:
    defaults = {"active_id": None, "pets": [_default_pet()]}
    if not isinstance(raw, dict) or "pets" not in raw:
        return defaults
    pets: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_keys: set[str] = set()
    for item in raw.get("pets") or []:
        pet = _normalize_pet(item)
        if pet is None or pet["id"] in seen_ids or pet["key"] in seen_keys:
            continue
        seen_ids.add(pet["id"])
        seen_keys.add(pet["key"])
        pets.append(pet)
    if BUILTIN_PET_KEY not in seen_keys:
        builtin = _default_pet()
        pets.insert(0, builtin)
        seen_ids.add(builtin["id"])
    else:
        for pet in pets:
            if pet["key"] == BUILTIN_PET_KEY:
                pet["id"] = BUILTIN_PET_ID
                pet["builtin"] = True
    active_id = str(raw.get("active_id") or "").strip() or None
    if active_id not in {pet["id"] for pet in pets}:
        active_id = None
    return {"active_id": active_id, "pets": pets}


def load_library() -> dict[str, Any]:
    path = config_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return _normalize_library({})
    if not isinstance(raw, dict):
        return _normalize_library({})
    # 兼容早期单宠物结构：转为一只自定义宠物并保留动作。
    if "pets" not in raw and "actions" in raw:
        actions = raw.get("actions")
        legacy = {
            "id": "legacy-pet",
            "key": "custom-legacy",
            "name": raw.get("name") or DEFAULT_NAME,
            "description": "从早期单宠物配置迁移",
            "author": "",
            "version": "1.0.0",
            "builtin": False,
            "size": raw.get("size") or DEFAULT_SIZE,
            "smart": raw.get("smart", True),
            "actions": actions,
        }
        raw = {
            "active_id": legacy["id"] if raw.get("enabled") else None,
            "pets": [_default_pet(), legacy],
        }
    return _normalize_library(raw)


def save_library(library: dict[str, Any]) -> dict[str, Any]:
    library = _normalize_library(library)
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(
        json.dumps(library, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)
    return library


def _find_pet(library: dict[str, Any], pet_id: str) -> dict[str, Any]:
    pet = next((item for item in library["pets"] if item["id"] == pet_id), None)
    if pet is None:
        raise PetError("宠物不存在")
    return pet


def _svg_key(url: str) -> str | None:
    if not url.startswith("/media/pet/"):
        return None
    return "media/" + url[len("/media/") :]


async def _delete_svg_url(url: str) -> None:
    key = _svg_key(url)
    if not key:
        return
    try:
        await get_object_store().delete(key)
    except Exception:  # noqa: BLE001 - 清理失败不影响配置保存
        pass


def _pet_svg_urls(pet: dict[str, Any]) -> list[str]:
    return [
        str(action["svg"]["url"])
        for action in pet.get("actions") or []
        if isinstance(action.get("svg"), dict) and action["svg"].get("url")
    ]


async def set_active(pet_id: str | None) -> dict[str, Any]:
    library = load_library()
    if pet_id is None or pet_id == "":
        library["active_id"] = None
        return save_library(library)
    _find_pet(library, pet_id)
    library["active_id"] = pet_id
    return save_library(library)


async def create_pet(name: str | None = None, copy_from: str | None = None) -> dict[str, Any]:
    library = load_library()
    source = None
    if copy_from:
        source = _find_pet(library, copy_from)
    else:
        source = next(
            (pet for pet in library["pets"] if pet["id"] == BUILTIN_PET_ID),
            library["pets"][0],
        )
    pet_id = uuid.uuid4().hex[:12]
    actions = []
    for action in copy.deepcopy(source.get("actions") or _default_actions()):
        action["svg"] = None
        actions.append(action)
    pet = _normalize_pet(
        {
            "id": pet_id,
            "key": f"custom-{pet_id[:10]}",
            "name": (name or "新宠物")[:40],
            "description": f"基于「{source['name']}」创建"[:600],
            "author": "",
            "version": "1.0.0",
            "builtin": False,
            "size": source.get("size") or DEFAULT_SIZE,
            "smart": source.get("smart", True),
            "actions": actions,
        }
    )
    assert pet is not None
    library["pets"].append(pet)
    return save_library(library)


async def update_pet(
    pet_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    author: str | None = None,
    version: str | None = None,
    size: int | None = None,
    smart: bool | None = None,
    actions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    library = load_library()
    pet = _find_pet(library, pet_id)
    if name is not None:
        value = name.strip()
        if not value:
            raise PetError("宠物名称不能为空")
        if len(value) > 40:
            raise PetError("宠物名称不能超过 40 个字符")
        pet["name"] = value
    if description is not None:
        pet["description"] = description.strip()[:600]
    if author is not None:
        pet["author"] = author.strip()[:80]
    if version is not None:
        pet["version"] = version.strip()[:32] or "1.0.0"
    if smart is not None:
        pet["smart"] = bool(smart)
    if size is not None:
        try:
            number = int(size)
        except (TypeError, ValueError) as exc:
            raise PetError("宠物大小无效") from exc
        if number < MIN_SIZE or number > MAX_SIZE:
            raise PetError(f"宠物大小需在 {MIN_SIZE}–{MAX_SIZE} 之间")
        pet["size"] = number
    removed_urls: list[str] = []
    if actions is not None:
        if len(actions) > MAX_ACTIONS:
            raise PetError(f"最多添加 {MAX_ACTIONS} 个动作")
        old_by_id = {item["id"]: item for item in pet.get("actions") or []}
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw_action in actions:
            action = _normalize_action(raw_action)
            if action is None or action["id"] in seen:
                continue
            seen.add(action["id"])
            old = old_by_id.get(action["id"])
            action["svg"] = copy.deepcopy(old.get("svg")) if old else None
            normalized.append(action)
        for old_id, old in old_by_id.items():
            if old_id not in seen and old.get("svg"):
                removed_urls.append(str(old["svg"].get("url") or ""))
        pet["actions"] = normalized
    library["active_id"] = (
        pet_id if library.get("active_id") == pet_id else library.get("active_id")
    )
    saved = save_library(library)
    for url in removed_urls:
        await _delete_svg_url(url)
    return saved


async def delete_pet(pet_id: str) -> dict[str, Any]:
    library = load_library()
    pet = _find_pet(library, pet_id)
    if pet.get("builtin") or pet["id"] == BUILTIN_PET_ID:
        raise PetError("内置宠物不可删除")
    old_urls = _pet_svg_urls(pet)
    library["pets"] = [item for item in library["pets"] if item["id"] != pet_id]
    if library.get("active_id") == pet_id:
        library["active_id"] = None
    saved = save_library(library)
    for url in old_urls:
        await _delete_svg_url(url)
    return saved


async def reset_pet_actions(pet_id: str) -> dict[str, Any]:
    library = load_library()
    pet = _find_pet(library, pet_id)
    removed = _pet_svg_urls(pet)
    pet["actions"] = _default_actions()
    saved = save_library(library)
    for url in removed:
        await _delete_svg_url(url)
    return saved


async def save_action_svg(
    pet_id: str, action_id: str, filename: str, payload: bytes
) -> dict[str, Any]:
    library = load_library()
    pet = _find_pet(library, pet_id)
    action = next(
        (item for item in pet.get("actions") or [] if item["id"] == action_id),
        None,
    )
    if action is None:
        raise PetError("动作不存在")
    original = (filename or "pet.svg").strip()
    if not original.lower().endswith(".svg"):
        raise PetError("仅支持 .svg 矢量图文件")
    sanitized = sanitize_svg(payload)
    store = get_object_store()
    key = f"media/pet/{pet_id}/{action_id}-{uuid.uuid4().hex[:10]}.svg"
    try:
        await store.save_bytes(key, sanitized, content_type="image/svg+xml")
    except ObjectStoreError as exc:
        raise PetError(f"保存 SVG 失败：{exc}") from exc
    old = action.get("svg")
    action["svg"] = {
        "url": store.media_url(key),
        "filename": original[:200],
        "size": len(sanitized),
        "updated_at": _now_iso(),
    }
    saved = save_library(library)
    if old and old.get("url") and old["url"] != action["svg"]["url"]:
        await _delete_svg_url(str(old["url"]))
    return saved


async def remove_action_svg(
    pet_id: str, action_id: str
) -> dict[str, Any]:
    library = load_library()
    pet = _find_pet(library, pet_id)
    action = next(
        (item for item in pet.get("actions") or [] if item["id"] == action_id),
        None,
    )
    if action is None:
        raise PetError("动作不存在")
    old = action.get("svg")
    action["svg"] = None
    saved = save_library(library)
    if old and old.get("url"):
        await _delete_svg_url(str(old["url"]))
    return saved


# ---------------------------------------------------------------- 导入导出


def _export_manifest(pet: dict[str, Any]) -> dict[str, Any]:
    return {
        "manifest_version": 1,
        "kind": "pet",
        "key": pet["key"],
        "name": pet["name"],
        "version": pet["version"] or "1.0.0",
        "description": pet.get("description") or "",
        "author": pet.get("author") or "",
        "size": pet.get("size") or DEFAULT_SIZE,
        "smart": pet.get("smart", True),
        "actions": [
            {
                key: value
                for key, value in {
                    "id": action["id"],
                    "name": action["name"],
                    "trigger": action["trigger"],
                    "animation": action["animation"],
                    "lines": action.get("lines") or [],
                    "weight": action.get("weight") or 1,
                    "enabled": action.get("enabled", True),
                    "duration_ms": action.get("duration_ms") or DEFAULT_DURATION_MS,
                    "svg": "pending",
                }.items()
                if key != "svg"
            }
            for action in pet.get("actions") or []
        ],
    }


async def export_pet_zip(pet_id: str) -> tuple[str, bytes]:
    library = load_library()
    pet = _find_pet(library, pet_id)
    store = get_object_store()
    manifest = _export_manifest(pet)
    assets: dict[str, bytes] = {}
    for manifest_action, action in zip(manifest["actions"], pet.get("actions") or []):
        svg = action.get("svg")
        if not isinstance(svg, dict) or not svg.get("url"):
            continue
        key = _svg_key(str(svg["url"]))
        if not key:
            continue
        try:
            raw = await store.read_bytes(key)
        except Exception:  # noqa: BLE001 - 缺失资源不阻塞导出
            continue
        arcname = f"assets/{action['id']}.svg"
        assets[arcname] = raw
        manifest_action["svg"] = arcname
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "pet.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
        )
        lines = [
            f"# {pet['name']}",
            "",
            pet.get("description") or "",
            "",
            f"- 标识：`{pet['key']}`",
            f"- 版本：`{pet['version']}`",
            f"- 作者：{pet.get('author') or '—'}",
            f"- 动作数：{len(manifest['actions'])}",
            "",
            "## 动作",
            "",
        ]
        for action in manifest["actions"]:
            lines.append(
                f"- `{action['id']}` {action['name']} · 触发 {action['trigger']} · 动画 {action['animation']}"
            )
        lines.append("")
        archive.writestr("README.md", "\n".join(lines))
        for arcname, raw in assets.items():
            archive.writestr(arcname, raw)
    filename = f"{pet['key']}-{pet['version'] or '1.0.0'}.zip"
    return filename, buffer.getvalue()


def _find_manifest(archive: zipfile.ZipFile) -> tuple[str, str]:
    names = archive.namelist()
    if "pet.json" in names:
        return "pet.json", ""
    candidates = [name for name in names if name.endswith("/pet.json")]
    if len(candidates) == 1 and candidates[0].count("/") == 1:
        prefix = candidates[0][: -len("pet.json")]
        return candidates[0], prefix
    raise PetError("宠物包中缺少 pet.json")


def _manifest_action(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise PetError(f"第 {index + 1} 个动作格式无效")
    action_id = str(raw.get("id") or "").strip()
    if not _ACTION_ID_RE.match(action_id):
        raise PetError(
            f"动作 id 不合法：{action_id or '(空)'}，需为 1-40 位字母 / 数字 / _ / -"
        )
    name = str(raw.get("name") or "").strip()
    if not name:
        raise PetError(f"动作 {action_id} 缺少 name")
    trigger = str(raw.get("trigger") or "auto")
    if trigger not in PET_TRIGGERS:
        raise PetError(f"动作 {action_id} 的 trigger 无效：{trigger}")
    animation = str(raw.get("animation") or "bounce")
    if animation not in PET_ANIMATIONS:
        raise PetError(f"动作 {action_id} 的 animation 无效：{animation}")
    return _normalize_action({**raw, "id": action_id, "trigger": trigger, "animation": animation}) or {}


async def import_pet_zip(payload: bytes, *, overwrite: bool = False) -> dict[str, Any]:
    if not payload:
        raise PetError("宠物包为空")
    if len(payload) > MAX_PACKAGE_BYTES:
        raise PetError("宠物包不能超过 8 MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile as exc:
        raise PetError("不是有效的宠物包 zip 文件") from exc
    uploaded_keys: list[str] = []
    store = get_object_store()
    try:
        with archive:
            manifest_name, prefix = _find_manifest(archive)
            info = archive.getinfo(manifest_name)
            if info.file_size > MAX_MANIFEST_BYTES:
                raise PetError("pet.json 超过 1 MB")
            try:
                manifest = json.loads(archive.read(manifest_name).decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                raise PetError("pet.json 不是有效的 JSON") from exc
            if not isinstance(manifest, dict):
                raise PetError("pet.json 格式无效")
            if manifest.get("kind") != "pet":
                raise PetError("这不是桌面宠物包：pet.json 的 kind 必须为 pet")
            key = str(manifest.get("key") or "").strip().lower()
            if not _PET_KEY_RE.match(key):
                raise PetError("key 需为 2-64 位小写字母 / 数字 / -")
            if key == BUILTIN_PET_KEY:
                raise PetError("内置宠物标识 kiwi 不可被覆盖")
            name = str(manifest.get("name") or "").strip()
            if not name:
                raise PetError("pet.json 缺少 name")
            raw_actions = manifest.get("actions")
            if not isinstance(raw_actions, list) or not raw_actions:
                raise PetError("pet.json 至少需要配置一个动作")
            if len(raw_actions) > MAX_ACTIONS:
                raise PetError(f"动作数量不能超过 {MAX_ACTIONS}")
            actions: list[dict[str, Any]] = []
            seen_ids: set[str] = set()
            for index, raw_action in enumerate(raw_actions):
                action = _manifest_action(raw_action, index)
                if action["id"] in seen_ids:
                    raise PetError(f"动作 id 重复：{action['id']}")
                seen_ids.add(action["id"])
                actions.append(action)
            asset_paths: list[tuple[dict[str, Any], str, str]] = []
            names = set(archive.namelist())
            for raw_action, action in zip(raw_actions, actions):
                svg_ref = raw_action.get("svg")
                if svg_ref in (None, ""):
                    continue
                if not isinstance(svg_ref, str):
                    raise PetError(f"动作 {action['id']} 的 svg 必须是相对路径")
                relative = svg_ref.replace("\\", "/").lstrip("/")
                if ".." in Path(relative).parts or not relative.startswith("assets/"):
                    raise PetError(f"动作 {action['id']} 的 svg 路径必须是 assets/ 下相对路径")
                arcname = prefix + relative
                if arcname not in names:
                    raise PetError(f"宠物包缺少 SVG 资源：{relative}")
                asset_info = archive.getinfo(arcname)
                if asset_info.file_size > MAX_SVG_BYTES:
                    raise PetError(f"SVG {relative} 超过 512 KB")
                raw_svg = archive.read(arcname)
                sanitized = sanitize_svg(raw_svg)
                asset_paths.append((action, relative, sanitized))  # type: ignore[arg-type]
            for action, relative, sanitized_bytes in asset_paths:
                action["svg"] = {
                    "url": "",
                    "filename": Path(relative).name[:200],
                    "size": len(sanitized_bytes),
                    "updated_at": _now_iso(),
                }
            del asset_paths  # replaced below with raw payload handling
    except PetError:
        raise
    except (KeyError, zipfile.BadZipFile) as exc:
        raise PetError("宠物包格式无法识别") from exc

    # 重新读取 zip 执行资源落盘（上面已完成结构与 SVG 校验）。
    library = load_library()
    existing = next((item for item in library["pets"] if item["key"] == key), None)
    if existing is not None and not overwrite:
        raise PetConflictError(f"已存在相同标识的宠物「{existing['name']}」，可选择覆盖导入")
    if existing is not None and existing.get("builtin"):
        raise PetError("内置宠物不可被覆盖")
    pet_id = existing["id"] if existing is not None else uuid.uuid4().hex[:12]
    old_urls = _pet_svg_urls(existing) if existing is not None else []
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            manifest_name, prefix = _find_manifest(archive)
            manifest = json.loads(archive.read(manifest_name).decode("utf-8"))
            raw_actions = manifest.get("actions") or []
            for raw_action, action in zip(raw_actions, actions):
                svg_ref = raw_action.get("svg")
                if svg_ref in (None, ""):
                    action["svg"] = None
                    continue
                relative = str(svg_ref).replace("\\", "/").lstrip("/")
                arcname = prefix + relative
                sanitized = sanitize_svg(archive.read(arcname))
                obj_key = f"media/pet/{pet_id}/{action['id']}-{uuid.uuid4().hex[:10]}.svg"
                await store.save_bytes(obj_key, sanitized, content_type="image/svg+xml")
                uploaded_keys.append(obj_key)
                action["svg"] = {
                    "url": store.media_url(obj_key),
                    "filename": Path(relative).name[:200],
                    "size": len(sanitized),
                    "updated_at": _now_iso(),
                }
    except PetError:
        for obj_key in uploaded_keys:
            try:
                await store.delete(obj_key)
            except Exception:  # noqa: BLE001
                pass
        raise
    except Exception as exc:  # noqa: BLE001
        for obj_key in uploaded_keys:
            try:
                await store.delete(obj_key)
            except Exception:  # noqa: BLE001
                pass
        raise PetError(f"读取宠物包失败：{exc}") from exc

    pet = _normalize_pet(
        {
            "id": pet_id,
            "key": key,
            "name": name[:40],
            "description": str(manifest.get("description") or "")[:600],
            "author": str(manifest.get("author") or "")[:80],
            "version": str(manifest.get("version") or "1.0.0")[:32],
            "builtin": False,
            "size": manifest.get("size") or DEFAULT_SIZE,
            "smart": manifest.get("smart", True),
            "actions": actions,
        }
    )
    assert pet is not None
    if existing is not None:
        library["pets"] = [
            pet if item["id"] == existing["id"] else item for item in library["pets"]
        ]
    else:
        library["pets"].append(pet)
    saved = save_library(library)
    for url in old_urls:
        await _delete_svg_url(url)
    return saved


# ---------------------------------------------------------------- SVG 清洗


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _safe_css(value: str) -> str:
    cleaned = re.sub(r"@import[^;]*;?", "", value, flags=re.IGNORECASE)
    cleaned = re.sub(r"expression\s*\(", "(", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"javascript\s*:|vbscript\s*:|data\s*:\s*text/html",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )

    def replace_url(match: re.Match[str]) -> str:
        target = (match.group(2) or "").strip().lower()
        if target.startswith("#") or target.startswith(_SAFE_IMAGE_PREFIXES):
            return match.group(0)
        return "none"

    return _URL_RE.sub(replace_url, cleaned)


def _safe_href(value: str) -> str | None:
    target = value.strip()
    lower = target.lower()
    if lower.startswith("#") or lower.startswith(_SAFE_IMAGE_PREFIXES):
        return target
    return None


def sanitize_svg(raw: bytes) -> bytes:
    """把上传的 SVG 清洗成无脚本、无外链的安全矢量图。"""
    if not raw:
        raise PetError("SVG 文件为空")
    if len(raw) > MAX_SVG_BYTES:
        raise PetError("SVG 文件不能超过 512 KB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PetError("SVG 文件需使用 UTF-8 编码") from exc
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.IGNORECASE):
        raise PetError("SVG 不支持 DTD / 实体声明")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise PetError("不是有效的 SVG 文件") from exc
    if _local_name(root.tag) != "svg":
        raise PetError("文件根节点必须是 <svg>")

    def walk(element: ET.Element) -> None:
        for key in list(element.attrib):
            attr = _local_name(key)
            value = element.attrib.get(key, "")
            if attr.startswith("on"):
                del element.attrib[key]
                continue
            if attr == "href":
                safe = _safe_href(value)
                if safe is None:
                    del element.attrib[key]
                else:
                    element.attrib[key] = safe
                continue
            if (
                attr == "style"
                or "url(" in value
                or "expression" in value
                or "javascript" in value.lower()
            ):
                cleaned = _safe_css(value)
                if cleaned != value:
                    element.attrib[key] = cleaned
        if _local_name(element.tag) == "style" and element.text:
            element.text = _safe_css(element.text)
        for child in list(element):
            if _local_name(child.tag) in _FORBIDDEN_TAGS:
                element.remove(child)
                continue
            walk(child)

    walk(root)
    try:
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    except ValueError:
        pass
    cleaned_bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if b"xmlns=" not in cleaned_bytes[:200]:
        cleaned_bytes = cleaned_bytes.replace(
            b"<svg", b'<svg xmlns="http://www.w3.org/2000/svg"', 1
        )
    return cleaned_bytes
