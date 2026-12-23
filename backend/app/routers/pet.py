"""桌面宠物：多宠物库管理、动作编排、SVG 资源、导入导出与开发套件。"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response

from app.schemas.pet import (
    PetActiveIn,
    PetCreateIn,
    PetLibraryOut,
    PetUpdateIn,
)
from app.services import pet_service
from app.services.pet_service import (
    MAX_PACKAGE_BYTES,
    MAX_SVG_BYTES,
    PetConflictError,
    PetError,
)

logger = logging.getLogger("kiwi.pet")

router = APIRouter(prefix="/api/pet", tags=["pet"])

DEV_KIT_ROOT = Path(__file__).resolve().parents[1] / "resources" / "plugin_dev_kit"
PET_DEV_KIT_FILES = (
    "PET_SPEC.md",
    "skill/kiwi-pet/SKILL.md",
    "examples/pets/README.md",
    "examples/pets/kiwi-demo/pet.json",
    "examples/pets/kiwi-demo/README.md",
    "examples/pets/kiwi-demo/assets/idle.svg",
    "examples/pets/kiwi-demo/assets/greet.svg",
)


def _out(library: dict) -> PetLibraryOut:
    return PetLibraryOut.model_validate(library)


@router.get("/config", response_model=PetLibraryOut)
async def get_pet_library():
    return _out(pet_service.load_library())


@router.put("/active", response_model=PetLibraryOut)
async def set_active_pet(payload: PetActiveIn):
    try:
        library = await pet_service.set_active(payload.pet_id)
    except PetError as e:
        raise HTTPException(404, str(e)) from e
    return _out(library)


@router.post("/pets", response_model=PetLibraryOut, status_code=201)
async def create_pet(payload: PetCreateIn | None = None):
    try:
        library = await pet_service.create_pet(
            name=payload.name if payload else None,
            copy_from=payload.copy_from if payload else None,
        )
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.put("/pets/{pet_id}", response_model=PetLibraryOut)
async def update_pet(pet_id: str, payload: PetUpdateIn):
    try:
        library = await pet_service.update_pet(
            pet_id,
            name=payload.name,
            description=payload.description,
            author=payload.author,
            version=payload.version,
            size=payload.size,
            smart=payload.smart,
            actions=(
                [item.model_dump() for item in payload.actions]
                if payload.actions is not None
                else None
            ),
        )
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.delete("/pets/{pet_id}", response_model=PetLibraryOut)
async def delete_pet(pet_id: str):
    try:
        library = await pet_service.delete_pet(pet_id)
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.post("/pets/{pet_id}/reset", response_model=PetLibraryOut)
async def reset_pet_actions(pet_id: str):
    try:
        library = await pet_service.reset_pet_actions(pet_id)
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.post("/pets/{pet_id}/actions/{action_id}/svg", response_model=PetLibraryOut)
async def upload_action_svg(
    pet_id: str, action_id: str, file: UploadFile = File(...)
):
    raw = await file.read(MAX_SVG_BYTES + 1)
    if len(raw) > MAX_SVG_BYTES:
        raise HTTPException(400, "SVG 文件不能超过 512 KB")
    try:
        library = await pet_service.save_action_svg(
            pet_id, action_id, file.filename or "", raw
        )
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.delete(
    "/pets/{pet_id}/actions/{action_id}/svg", response_model=PetLibraryOut
)
async def delete_action_svg(pet_id: str, action_id: str):
    try:
        library = await pet_service.remove_action_svg(pet_id, action_id)
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.post("/import", response_model=PetLibraryOut)
async def import_pet(
    overwrite: bool = Query(False),
    file: UploadFile = File(...),
):
    """导入宠物包（zip：pet.json + 可选 README.md 与 assets/*.svg）。"""
    payload = await file.read(MAX_PACKAGE_BYTES + 1)
    if len(payload) > MAX_PACKAGE_BYTES:
        raise HTTPException(400, "宠物包不能超过 8 MB")
    try:
        library = await pet_service.import_pet_zip(payload, overwrite=overwrite)
    except PetConflictError as e:
        raise HTTPException(409, str(e)) from e
    except PetError as e:
        raise HTTPException(400, str(e)) from e
    return _out(library)


@router.get("/pets/{pet_id}/export", response_model=None)
async def export_pet(pet_id: str):
    try:
        filename, content = await pet_service.export_pet_zip(pet_id)
    except PetError as e:
        raise HTTPException(404, str(e)) from e
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-cache",
        },
    )


@router.get("/spec", response_model=None)
async def pet_spec():
    path = DEV_KIT_ROOT / "PET_SPEC.md"
    if not path.is_file():
        raise HTTPException(500, "桌面宠物开发规范资源缺失")
    return Response(
        content=path.read_bytes(),
        media_type="text/markdown; charset=utf-8",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/dev-kit", response_model=None)
async def pet_dev_kit():
    """下载桌面宠物开发套件：规范、示例宠物与 AI skill。"""
    missing = [
        relative for relative in PET_DEV_KIT_FILES if not (DEV_KIT_ROOT / relative).is_file()
    ]
    if missing:
        logger.error("桌面宠物开发套件资源缺失：%s", ", ".join(missing))
        raise HTTPException(
            500,
            "桌面宠物开发套件资源缺失，请确认后端镜像包含 app/resources/plugin_dev_kit。",
        )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative in PET_DEV_KIT_FILES:
            path = DEV_KIT_ROOT / relative
            archive.write(path, arcname=f"kiwi-pet-dev-kit/{relative}")
        archive.writestr(
            "kiwi-pet-dev-kit/AI_PROMPT.md",
            "# AI 桌面宠物开发提示词\n\n"
            "请先阅读 skill/kiwi-pet/SKILL.md 与 PET_SPEC.md，再参考 "
            "examples/pets/kiwi-demo/。输出一个可压缩为 zip 的 Kiwi 桌面宠物包：\n"
            "- 根目录 pet.json（manifest_version / kind=pet / key / name / version / "
            "actions 等）\n"
            "- assets/*.svg 矢量图（每个动作可引用一张 SVG，透明背景、正方形 viewBox，"
            "单张不超过 512 KB，不要包含脚本、事件属性或外链）\n"
            "- 可选 README.md\n\n"
            "不要固化动作：可自由设计 idle / click / drag / auto / idle_long / study / "
            "arrive 触发的多个动作，并为每个动作配置动画、台词、权重与时长。"
            "导入前可在 Kiwi「设置 → 桌面宠物」点击「导入宠物」，或调用 "
            "`POST /api/pet/import` 校验。\n",
        )
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="kiwi-pet-dev-kit.zip"',
            "Cache-Control": "no-cache",
        },
    )
