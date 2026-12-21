"""学习模式阶段策略：论文类综合题放到最后阶段，尊重用户对话中的安排。"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

from app.services import study_engine, study_onboarding


def _template():
    return SimpleNamespace(
        question_types_json=[
            {"type": "single_choice", "count": 75},
            {"type": "case_analysis", "count": 3},
            {"type": "essay", "count": 1},
        ]
    )


def _profile(days: int | None, strategy: dict | None = None, mastery=None):
    target = date.today() + timedelta(days=days) if days is not None else None
    return SimpleNamespace(
        target_date=target,
        profile_json={"strategy": strategy} if strategy is not None else {},
        mastery=mastery or {},
    )


async def test_record_profile_tool_records_strategy():
    import uuid

    template = SimpleNamespace(id=uuid.uuid4(), code="ruankao_gao")
    executor, state, meta = study_onboarding._make_recorder([template])
    args = study_onboarding.RecordLearningProfileArgs.model_validate(
        {
            "goal_type": "exam",
            "exam_template_code": "ruankao_gao",
            "strategy": {
                "defer_types": ["essay"],
                "start_days_before_exam": 60,
                "notes": "先不要考我论文，临考试最后两月再考我论文",
            },
            "done": False,
        }
    ).model_dump(mode="json", exclude_unset=True)
    result = await executor(None, None, "record_learning_profile", args)
    assert result["ok"] is True
    assert state["goal_type"] == "exam"
    assert state["exam_template_id"] == str(template.id)
    assert state["strategy"]["defer_types"] == ["essay"]
    assert state["strategy"]["start_days_before_exam"] == 60
    assert meta["done"] is False


def test_allowed_question_types_defers_essay_until_final_stage():
    template = _template()
    far = _profile(150, {"defer_types": ["essay"], "start_days_before_exam": 60})
    near = _profile(30, {"defer_types": ["essay"], "start_days_before_exam": 60})
    assert "essay" not in study_engine.allowed_question_types(far, template, 0.9)
    assert "essay" in study_engine.allowed_question_types(near, template, 0.2)


def test_default_strategy_uses_mastery_or_final_days():
    template = _template()
    far_low = _profile(150)
    far_high = _profile(150, mastery={
        "a": 0.9, "b": 0.8, "c": 0.1,
    })
    near = _profile(20)
    assert "essay" not in study_engine.allowed_question_types(far_low, template, 0.1)
    assert "essay" in study_engine.allowed_question_types(far_high, template, 0.8)
    assert "essay" in study_engine.allowed_question_types(near, template, 0.1)


def test_pick_question_type_respects_allowed_types():
    template = _template()
    schedule = study_engine._type_schedule(template)
    essay_slot = schedule.index("essay")
    assert study_engine.pick_question_type(template, essay_slot) == "essay"
    picked = study_engine.pick_question_type(
        template,
        essay_slot,
        allowed=["single_choice", "case_analysis"],
    )
    assert picked in {"single_choice", "case_analysis"}


async def test_onboarding_agent_loop_records_strategy(monkeypatch):
    import json
    import uuid

    from app.schemas.study import OnboardingMessage, OnboardingTurnIn

    class _Completions:
        def __init__(self):
            self.calls = 0

        async def create(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                payload = {
                    "thought": "先记录用户说的阶段策略",
                    "plan": [],
                    "action": {
                        "tool": "record_learning_profile",
                        "args": {
                            "strategy": {
                                "defer_types": ["essay"],
                                "start_days_before_exam": 60,
                                "notes": "先不要考我论文，临考试最后两月再考我论文",
                            }
                        },
                        "summary": "记录阶段策略",
                    },
                    "answer": None,
                }
            else:
                payload = {
                    "thought": "确认已记录",
                    "plan": [],
                    "action": None,
                    "answer": "已记下：论文放到考前 60 天再练。",
                }
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(payload, ensure_ascii=False)
                        ),
                        finish_reason="stop",
                    )
                ]
            )

    completions = _Completions()
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=completions)
    )

    async def fake_resolve(db, kb):
        return SimpleNamespace(model_name="fake-model"), client

    async def fake_fallbacks(db, kb, cfg):
        return []

    monkeypatch.setattr(study_onboarding, "resolve_study_client", fake_resolve)
    monkeypatch.setattr(study_onboarding, "study_fallback_models", fake_fallbacks)
    kb = SimpleNamespace(id=uuid.uuid4(), name="软考高项", llm_config_id=None)
    payload = OnboardingTurnIn(
        messages=[
            OnboardingMessage(
                role="user", content="先不要考我论文，临考试最后两月再考我论文"
            )
        ],
        draft={},
    )

    reply, patch, done, missing = await study_onboarding._run_onboarding_agent(
        None, kb, 10, 2, [], {}, payload
    )

    assert "已记下" in reply
    assert patch["strategy"]["defer_types"] == ["essay"]
    assert patch["strategy"]["start_days_before_exam"] == 60
    assert done is False
    assert missing == []
    assert completions.calls == 2
