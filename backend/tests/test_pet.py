"""桌面宠物：多宠物库、动作编排、SVG 安全清洗、导入导出与开发套件。"""

from __future__ import annotations

import io
import json
import zipfile

from app.services import pet_service

DEMO_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">
  <defs><linearGradient id="g"><stop offset="0" stop-color="#9ccc65"/></linearGradient></defs>
  <script>alert('xss')</script>
  <rect width="200" height="200" fill="url(#g)" onclick="alert(1)"/>
  <a href="https://evil.example/x"><circle cx="100" cy="100" r="40" fill="#fff"/></a>
  <image href="https://evil.example/a.png" />
  <style>@import url(https://evil.example/a.css); .x { fill: url(https://evil.example/a.svg); }</style>
  <circle class="x" cx="80" cy="90" r="8" fill="#333" />
</svg>
"""


def _package_bytes(*, key: str = "test-pet", name: str = "测试宠物", svg: str = DEMO_SVG) -> bytes:
    manifest = {
        "manifest_version": 1,
        "kind": "pet",
        "key": key,
        "name": name,
        "version": "1.2.3",
        "description": "用于测试的宠物包",
        "author": "pytest",
        "size": 132,
        "smart": True,
        "actions": [
            {
                "id": "idle",
                "name": "待机",
                "trigger": "idle",
                "animation": "float",
                "lines": [],
                "weight": 1,
                "enabled": True,
                "duration_ms": 1600,
                "svg": "assets/idle.svg",
            },
            {
                "id": "hello",
                "name": "打招呼",
                "trigger": "click",
                "animation": "bounce",
                "lines": ["你好！"],
                "weight": 2,
                "enabled": True,
                "duration_ms": 1500,
            },
        ],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("test-pet/pet.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("test-pet/README.md", "# 测试宠物\n")
        archive.writestr("test-pet/assets/idle.svg", svg)
    return buffer.getvalue()


async def test_pet_library_svg_and_import_export(client, tmp_path, monkeypatch):
    monkeypatch.setattr(pet_service, "config_path", lambda: tmp_path / "desktop-pet.json")

    default = await client.get("/api/pet/config")
    assert default.status_code == 200, default.text
    library = default.json()
    assert library["active_id"] is None
    assert len(library["pets"]) == 1
    builtin = library["pets"][0]
    assert builtin["id"] == "builtin-kiwi"
    assert builtin["builtin"] is True
    assert len(builtin["actions"]) >= 5

    # 应用内置宠物 / 关闭。
    active = await client.put("/api/pet/active", json={"pet_id": "builtin-kiwi"})
    assert active.status_code == 200, active.text
    assert active.json()["active_id"] == "builtin-kiwi"
    closed = await client.put("/api/pet/active", json={"pet_id": None})
    assert closed.json()["active_id"] is None

    # 新建宠物并编排动作。
    created = await client.post("/api/pet/pets", json={"name": "小团子"})
    assert created.status_code == 201, created.text
    pets = created.json()["pets"]
    custom = next(pet for pet in pets if pet["name"] == "小团子")
    pet_id = custom["id"]
    try:
        actions = list(custom["actions"])
        actions.append(
            {
                "id": "custom-spin",
                "name": "惊喜转圈",
                "trigger": "auto",
                "animation": "spin",
                "lines": ["看我的绝招！"],
                "weight": 3,
                "enabled": True,
                "duration_ms": 1800,
            }
        )
        updated = await client.put(
            f"/api/pet/pets/{pet_id}",
            json={
                "description": "一只测试宠物",
                "author": "pytest",
                "version": "0.2.0",
                "size": 168,
                "actions": actions,
            },
        )
        assert updated.status_code == 200, updated.text
        pet = next(p for p in updated.json()["pets"] if p["id"] == pet_id)
        assert pet["description"] == "一只测试宠物"
        assert pet["size"] == 168
        assert any(action["id"] == "custom-spin" for action in pet["actions"])

        # 上传 SVG：服务端清洗脚本 / 外链 / 事件属性。
        upload_url = f"/api/pet/pets/{pet_id}/actions/custom-spin/svg"
        uploaded = await client.post(
            upload_url,
            files={"file": ("my-pet.svg", DEMO_SVG.encode("utf-8"), "image/svg+xml")},
        )
        assert uploaded.status_code == 200, uploaded.text
        pet = next(p for p in uploaded.json()["pets"] if p["id"] == pet_id)
        action = next(a for a in pet["actions"] if a["id"] == "custom-spin")
        slot = action["svg"]
        assert slot is not None
        assert slot["url"].startswith("/media/pet/")
        assert slot["filename"] == "my-pet.svg"
        assert slot["size"] > 0
        media = await client.get(slot["url"])
        assert media.status_code == 200
        body = media.text
        assert "<svg" in body
        assert "script" not in body.lower()
        assert "onclick" not in body.lower()
        assert "evil.example" not in body
        assert "@import" not in body
        assert "url(#g)" in body

        # 非 SVG / 损坏 / DTD 拒绝。
        assert (
            await client.post(
                upload_url,
                files={"file": ("pet.png", b"\x89PNG\r\n\x1a\n", "image/png")},
            )
        ).status_code == 400
        assert (
            await client.post(
                upload_url,
                files={"file": ("pet.svg", b"<svg><not-closed>", "image/svg+xml")},
            )
        ).status_code == 400
        assert (
            await client.post(
                upload_url,
                files={
                    "file": (
                        "pet.svg",
                        b'<!DOCTYPE svg [<!ENTITY x "y">]><svg>&x;</svg>',
                        "image/svg+xml",
                    )
                },
            )
        ).status_code == 400

        # 导出宠物包：含 pet.json / README / assets。
        exported = await client.get(f"/api/pet/pets/{pet_id}/export")
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("application/zip")
        with zipfile.ZipFile(io.BytesIO(exported.content)) as archive:
            names = set(archive.namelist())
            assert "pet.json" in names
            assert "README.md" in names
            assert "assets/custom-spin.svg" in names
            manifest = json.loads(archive.read("pet.json"))
            assert manifest["kind"] == "pet"
            assert manifest["key"] == pet["key"]
            assert manifest["name"] == "小团子"
            spin = next(a for a in manifest["actions"] if a["id"] == "custom-spin")
            assert spin["svg"] == "assets/custom-spin.svg"
            svg_text = archive.read("assets/custom-spin.svg").decode("utf-8")
            assert "script" not in svg_text.lower()

        # 导入新宠物；重复 key 默认冲突，overwrite=True 覆盖。
        imported = await client.post(
            "/api/pet/import",
            files={"file": ("test-pet.zip", _package_bytes(), "application/zip")},
        )
        assert imported.status_code == 200, imported.text
        imported_lib = imported.json()
        imported_pet = next(p for p in imported_lib["pets"] if p["key"] == "test-pet")
        assert imported_pet["name"] == "测试宠物"
        assert imported_pet["version"] == "1.2.3"
        idle = next(a for a in imported_pet["actions"] if a["id"] == "idle")
        assert idle["svg"]["url"].startswith("/media/pet/")
        imported_media = await client.get(idle["svg"]["url"])
        assert imported_media.status_code == 200
        assert "evil.example" not in imported_media.text

        conflict = await client.post(
            "/api/pet/import",
            files={
                "file": (
                    "test-pet.zip",
                    _package_bytes(name="改名宠物"),
                    "application/zip",
                )
            },
        )
        assert conflict.status_code == 409
        overwritten = await client.post(
            "/api/pet/import?overwrite=true",
            files={
                "file": (
                    "test-pet.zip",
                    _package_bytes(name="改名宠物"),
                    "application/zip",
                )
            },
        )
        assert overwritten.status_code == 200, overwritten.text
        names_after = {p["id"]: p["name"] for p in overwritten.json()["pets"]}
        assert names_after[imported_pet["id"]] == "改名宠物"

        # 非法 / 缺失资源 / 错误 kind 的宠物包。
        bad_kind = await client.post(
            "/api/pet/import",
            files={"file": ("bad.zip", b"not a zip", "application/zip")},
        )
        assert bad_kind.status_code == 400
        bad_manifest = io.BytesIO()
        with zipfile.ZipFile(bad_manifest, "w") as archive:
            archive.writestr("pet.json", json.dumps({"kind": "theme", "key": "x"}))
        invalid = await client.post(
            "/api/pet/import",
            files={"file": ("bad.zip", bad_manifest.getvalue(), "application/zip")},
        )
        assert invalid.status_code == 400

        # 预览通过激活；删除宠物后自动关闭。
        applied = await client.put("/api/pet/active", json={"pet_id": pet_id})
        assert applied.json()["active_id"] == pet_id
        removed = await client.delete(f"/api/pet/pets/{pet_id}")
        assert removed.status_code == 200, removed.text
        assert removed.json()["active_id"] is None
        assert not any(p["id"] == pet_id for p in removed.json()["pets"])
        removed_media = await client.get(slot["url"])
        assert removed_media.status_code == 404

        # 内置宠物不可删除。
        assert (await client.delete("/api/pet/pets/builtin-kiwi")).status_code == 400

        # 重置动作。
        reset = await client.post(f"/api/pet/pets/{imported_pet['id']}/reset")
        assert reset.status_code == 200, reset.text
        builtin = next(p for p in reset.json()["pets"] if p["id"] == "builtin-kiwi")
        assert builtin["actions"]
    finally:
        # 清理导入的测试宠物与上传资源。
        library_now = (await client.get("/api/pet/config")).json()
        for item in library_now["pets"]:
            if not item["builtin"]:
                await client.delete(f"/api/pet/pets/{item['id']}")

    dev_kit = await client.get("/api/pet/dev-kit")
    assert dev_kit.status_code == 200
    with zipfile.ZipFile(io.BytesIO(dev_kit.content)) as archive:
        names = set(archive.namelist())
        assert "kiwi-pet-dev-kit/PET_SPEC.md" in names
        assert "kiwi-pet-dev-kit/skill/kiwi-pet/SKILL.md" in names
        assert "kiwi-pet-dev-kit/examples/pets/kiwi-demo/pet.json" in names
    spec = await client.get("/api/pet/spec")
    assert spec.status_code == 200
    assert "pet.json" in spec.text
