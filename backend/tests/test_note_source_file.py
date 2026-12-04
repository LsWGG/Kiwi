"""导入 PDF 原始文件：中文文件名不能导致响应头编码错误，并支持 Range。"""

from __future__ import annotations

import uuid

from app.db.models import Note
from app.services.object_store import ObjectStat

PDF = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n"


class _FakeStore:
    def local_path(self, key: str):
        return None

    async def stat(self, key: str):
        return ObjectStat(
            key=key,
            size=len(PDF),
            content_type="application/pdf",
            etag="test-etag",
        )

    def open(self, key: str, start: int = 0, end: int | None = None):
        data = PDF[start : end + 1 if end is not None else None]

        async def stream():
            yield data

        return stream()


async def test_pdf_source_file_chinese_name_and_range(
    client, kb, db, monkeypatch
):
    note_id = uuid.uuid4()
    note = Note(
        id=note_id,
        kb_id=uuid.UUID(kb["id"]),
        title="《本体论纲》",
        kind="import",
        body_md="",
        status="active",
        props_json={},
    )
    db.add(note)
    await db.commit()

    uploaded = await client.post(
        f"/api/attachments?kb_id={kb['id']}&note_id={note_id}&any_type=true",
        files={"file": ("《本体论纲》.pdf", PDF, "application/pdf")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]

    note.props_json = {
        "import": {
            "filename": "《本体论纲》.pdf",
            "attachment_id": attachment_id,
        }
    }
    await db.commit()

    monkeypatch.setattr(
        "app.routers.notes_revisions.get_object_store", lambda: _FakeStore()
    )

    url = f"/api/notes/{note_id}/source-file?kb_id={kb['id']}"
    response = await client.get(url)
    assert response.status_code == 200, response.text
    disposition = response.headers["content-disposition"]
    assert "filename*=UTF-8''" in disposition
    # 响应头必须能按 latin-1 编码（Starlette 的约束）。
    disposition.encode("latin-1")
    assert response.headers["accept-ranges"] == "bytes"
    assert int(response.headers["content-length"]) == len(PDF)
    assert response.content == PDF

    partial = await client.get(url, headers={"Range": "bytes=0-3"})
    assert partial.status_code == 206, partial.text
    assert partial.content == PDF[:4]
    assert partial.headers["content-range"] == f"bytes 0-3/{len(PDF)}"
