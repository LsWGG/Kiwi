"""线上 OCR 请求：max_tokens 默认值与超限后的自动降档重试。"""

from __future__ import annotations

import json

import pytest

from app.services import ocr_service


class _Response:
    def __init__(self, status_code: int, body: dict | str):
        self.status_code = status_code
        self._body = body
        self.text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)

    def json(self):
        return self._body if isinstance(self._body, dict) else json.loads(self._body)


def _cfg() -> ocr_service.OcrConfig:
    return ocr_service.OcrConfig(
        enabled=True,
        api_base="https://ocr.test/v1",
        api_key="test-key",
        api_model="deepseek-ocr",
    )


def test_ocr_default_max_tokens_is_safe(monkeypatch):
    calls: list[dict] = []

    def fake_send(endpoint, payload, headers, timeout):
        calls.append(payload)
        return _Response(
            200,
            {"choices": [{"message": {"content": "识别正文"}, "finish_reason": "stop"}]},
        )

    monkeypatch.setattr(ocr_service, "_send_ocr_request", fake_send)
    assert ocr_service.ocr_image_bytes(b"img", config=_cfg()) == "识别正文"
    assert [payload["max_tokens"] for payload in calls] == [4096]


def test_ocr_retries_with_lower_max_tokens_on_context_limit(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(ocr_service, "OCR_MAX_TOKENS", 8192)
    responses = [
        _Response(
            400,
            '{"code":20015,"message":"max_tokens (8192) have exceeded max_seq_len (8192) limit."}',
        ),
        _Response(
            200,
            {"choices": [{"message": {"content": "第二页正文"}, "finish_reason": "stop"}]},
        ),
    ]

    def fake_send(endpoint, payload, headers, timeout):
        calls.append(payload)
        return responses[len(calls) - 1]

    monkeypatch.setattr(ocr_service, "_send_ocr_request", fake_send)
    assert ocr_service.ocr_image_bytes(b"img", config=_cfg()) == "第二页正文"
    assert [payload["max_tokens"] for payload in calls] == [8192, 4096]


def test_ocr_raises_when_max_tokens_error_keeps_failing(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(ocr_service, "OCR_MAX_TOKENS", 1024)

    def fake_send(endpoint, payload, headers, timeout):
        calls.append(payload)
        return _Response(
            400,
            '{"code":20015,"message":"max_tokens (1024) have exceeded max_seq_len (1024) limit."}',
        )

    monkeypatch.setattr(ocr_service, "_send_ocr_request", fake_send)
    with pytest.raises(ocr_service.OcrError, match="OCR 接口返回 400"):
        ocr_service.ocr_image_bytes(b"img", config=_cfg())
    assert [payload["max_tokens"] for payload in calls] == [1024, 512]
