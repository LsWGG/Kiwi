"""续写模式：跳过规划 / 检索，把半截回答交给模型继续。"""

from __future__ import annotations

import types

from app.routers import chat
from app.schemas.chat import ChatRequest


async def test_continue_mode_skips_planning_and_retrieval(monkeypatch):
    data = ChatRequest(
        messages=[
            {"role": "user", "content": "这周我干嘛了？"},
            {"role": "assistant", "content": "本周主要完成了"},
            {"role": "user", "content": "请继续"},
        ],
        continue_mode=True,
        agent=False,
    )

    async def fake_scope(session, scope):
        return []

    async def fake_resolve_llm(session, kb_id, llm_config_id):
        cfg = types.SimpleNamespace(
            model_name="mock-model",
            base_url="http://mock",
            extra_params={},
        )
        return cfg, ""

    def fake_client(*args, **kwargs):
        return types.SimpleNamespace()

    async def fail_plan(*args, **kwargs):
        raise AssertionError("continue_mode 不应进入检索规划")

    monkeypatch.setattr(chat, "_resolve_scope", fake_scope)
    monkeypatch.setattr(chat, "resolve_llm", fake_resolve_llm)
    monkeypatch.setattr(chat.llm_factory, "get_client", fake_client)
    monkeypatch.setattr(chat, "_plan_request", fail_plan)

    stages: list[tuple] = []
    prepared = await chat._prepare_chat(
        None, data, "请继续", "auto", lambda *event: stages.append(event)
    )

    assert prepared.citations == []
    assert prepared.model_name == "mock-model"
    system = prepared.openai_msgs[0]
    assert system["role"] == "system"
    assert "续写" in system["content"]
    assert any(
        item["role"] == "assistant" and "本周主要完成了" in item["content"]
        for item in prepared.openai_msgs
    )
    assert any(
        item["role"] == "user" and "继续" in item["content"]
        for item in prepared.openai_msgs
    )
    assert any(stage[0] == "generate" for stage in stages)
