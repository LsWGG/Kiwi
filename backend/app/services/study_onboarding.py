"""学习冷启动：agent harness loop 引导采集画像与阶段策略。

对话由 LLM 通过 record_learning_profile 工具记录；LLM 不可用时按固定脚本继续
提问，保证流程不中断。阶段策略由模型理解自然语言后写入结构化字段，不做关键词
硬编码解析。
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ExamTemplate, KnowledgeBase, Source, StudyProfile, WikiPage
from app.mcp import Toolbox, ToolDef, ToolError
from app.repositories import ExamTemplateRepo, StudyProfileRepo
from app.schemas.study import (
    OnboardingCompleteIn,
    OnboardingMessage,
    OnboardingTurnIn,
    OnboardingTurnOut,
    StudyProfileOut,
)
from app.services import agent_harness
from app.services.study_engine import (
    QUESTION_TYPE_LABELS,
    StudyEngineError,
    ensure_builtin_templates,
    resolve_study_client,
    study_fallback_models,
)

GOAL_LABELS = {"exam": "通过考试", "domain": "系统掌握领域", "explore": "兴趣探索"}

FALLBACK_QUESTIONS = [
    "你这次学习是为了通过某个考试，还是想系统掌握某个领域？如果是为了考试，考试名称是什么？",
    "你之前接触过这部分内容吗？做过真题或实际项目吗？大概处于什么水平（新手 / 有基础 / 进阶）？",
    "距离目标（考试或阶段目标）还有多久？每天大概能投入多少分钟？",
    "有没有哪些题型想放到最后阶段再练（比如论文、主观题）？大概希望考前多久开始？",
    "你觉得自己哪部分最没把握？可以列出几个知识点或章节。",
    "平时你更希望一题一题练（渐进式），还是直接做整套模拟卷（仿真）？也可以交给系统安排。",
]


class StudyStrategyPatch(BaseModel):
    defer_types: list[str] = Field(
        default_factory=list,
        description=(
            "放到最后阶段再练的题型 key 列表（如 ['essay']）。可用 key："
            + "、".join(QUESTION_TYPE_LABELS.keys())
        ),
    )
    start_days_before_exam: int | None = Field(
        default=None,
        ge=1,
        le=365,
        description="阶段策略：考前多少天开始这些题型；不传则按掌握度阈值",
    )
    notes: str = Field(default="", max_length=300, description="用户原话或补充说明")


class RecordLearningProfileArgs(BaseModel):
    goal_type: Literal["exam", "domain", "explore"] | None = Field(
        default=None, description="学习目标类型"
    )
    level_prior: Literal["beginner", "foundation", "advanced"] | None = Field(
        default=None, description="当前水平"
    )
    daily_minutes: int | None = Field(
        default=None, ge=5, le=600, description="每天可投入分钟数"
    )
    target_date: str | None = Field(
        default=None, description="目标日期 YYYY-MM-DD（考试或阶段目标）"
    )
    weak_areas: list[str] = Field(
        default_factory=list, max_length=30, description="用户自述的薄弱环节"
    )
    topics_focus: list[str] = Field(
        default_factory=list, max_length=30, description="希望优先学习的主题"
    )
    preferred_mode: Literal["auto", "drill", "mock"] | None = Field(
        default=None, description="训练偏好：auto / drill / mock"
    )
    exam_template_code: str | None = Field(
        default=None, description="可选考试模板 code，例如 ruankao_gao"
    )
    strategy: StudyStrategyPatch | None = Field(
        default=None,
        description="阶段策略：哪些题型放到最后、考前多久再开始、用户原话",
    )
    done: bool | None = Field(
        default=None, description="信息是否已经足够，可以生成画像"
    )
    missing: list[str] = Field(
        default_factory=list, max_length=10, description="仍然缺失的信息项"
    )


RECORD_TOOL_NAME = "record_learning_profile"


def _record_tool() -> ToolDef:
    return ToolDef(
        name=RECORD_TOOL_NAME,
        label="记录学习画像",
        description=(
            "记录用户明确说出的学习画像字段与阶段策略。只传本轮新识别或更新的字段；"
            "用户提出把某些题型放到最后、考前多久再开始等阶段偏好时，必须写入 strategy。"
        ),
        input_schema=RecordLearningProfileArgs.model_json_schema(),
        read_only=True,
        source="kiwi",
        requires_kb=False,
        args_model=RecordLearningProfileArgs,
        arg_labels={
            "goal_type": "学习目标",
            "level_prior": "当前水平",
            "daily_minutes": "每日时长",
            "target_date": "目标日期",
            "weak_areas": "薄弱环节",
            "topics_focus": "优先主题",
            "preferred_mode": "训练偏好",
            "exam_template_code": "考试模板",
            "strategy": "阶段策略",
            "done": "信息已足够",
            "missing": "缺失项",
        },
    )


def _apply_record_profile(
    state: dict[str, Any],
    meta: dict[str, Any],
    templates: list[ExamTemplate],
    args: dict[str, Any],
) -> dict[str, Any]:
    """把工具参数合并进画像补丁；参数已由 Toolbox 按 RecordLearningProfileArgs 校验。"""
    if "exam_template_code" in args and args["exam_template_code"]:
        code = str(args["exam_template_code"]).strip()
        match = next((item for item in templates if item.code == code), None)
        if match is None:
            available = "、".join(sorted({item.code for item in templates if item.code}))
            raise ToolError(f"未知考试模板 code：{code}；可选：{available or '（无）'}")
        state["exam_template_id"] = str(match.id)
    for key in (
        "goal_type",
        "level_prior",
        "daily_minutes",
        "topics_focus",
        "weak_areas",
        "preferred_mode",
    ):
        if key in args and args[key] is not None:
            state[key] = args[key]
    if "target_date" in args and args["target_date"] is not None:
        raw = str(args["target_date"]).strip()
        try:
            date.fromisoformat(raw)
        except ValueError as exc:
            raise ToolError("target_date 必须为 YYYY-MM-DD") from exc
        state["target_date"] = raw
    if "strategy" in args and isinstance(args["strategy"], dict):
        raw_strategy = args["strategy"]
        strategy: dict[str, Any] = dict(state.get("strategy") or {})
        if "defer_types" in raw_strategy:
            defer = [str(item) for item in (raw_strategy.get("defer_types") or [])]
            unknown = [item for item in defer if item not in QUESTION_TYPE_LABELS]
            if unknown:
                raise ToolError(
                    "未知题型 key："
                    + "、".join(unknown)
                    + "；可用："
                    + "、".join(QUESTION_TYPE_LABELS.keys())
                )
            strategy["defer_types"] = defer
        if "start_days_before_exam" in raw_strategy:
            days = raw_strategy.get("start_days_before_exam")
            if days is None:
                strategy.pop("start_days_before_exam", None)
            else:
                strategy["start_days_before_exam"] = int(days)
        if "notes" in raw_strategy:
            note = str(raw_strategy.get("notes") or "").strip()
            if note:
                previous = str(strategy.get("notes") or "").strip()
                if note not in previous:
                    strategy["notes"] = "；".join(
                        part for part in (previous, note) if part
                    )[:300]
        state["strategy"] = strategy
    if "done" in args and args["done"] is not None:
        meta["done"] = bool(args["done"])
    if "missing" in args and isinstance(args["missing"], list):
        meta["missing"] = [str(item) for item in args["missing"]][:10]
    return {
        "ok": True,
        "profile": state,
        "done": meta["done"],
        "missing": meta["missing"],
    }


def _make_recorder(templates: list[ExamTemplate]):
    state: dict[str, Any] = {}
    meta: dict[str, Any] = {"done": False, "missing": []}

    async def executor(
        session: AsyncSession | None,
        kb_id: uuid.UUID | None,
        tool: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        if tool != RECORD_TOOL_NAME:
            raise ToolError(f"未知工具：{tool}")
        return _apply_record_profile(state, meta, templates, args)

    return executor, state, meta


async def _kb_context(db: AsyncSession, kb_id: uuid.UUID) -> tuple[KnowledgeBase, int, int]:
    kb = await db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise StudyEngineError("知识库不存在。")
    page_count = int(
        (
            await db.execute(
                select(func.count(WikiPage.id)).where(WikiPage.kb_id == kb_id)
            )
        ).scalar_one()
        or 0
    )
    source_count = int(
        (
            await db.execute(select(func.count(Source.id)).where(Source.kb_id == kb_id))
        ).scalar_one()
        or 0
    )
    return kb, page_count, source_count


def _fallback_turn(messages: list[OnboardingMessage]) -> OnboardingTurnOut:
    user_turns = [m for m in messages if m.role == "user"]
    idx = len(user_turns)
    if idx >= len(FALLBACK_QUESTIONS):
        return OnboardingTurnOut(
            reply=(
                "信息已经足够。我会按你的目标生成画像：你也可以在右侧直接选择考试模板、"
                "目标日期和每日时长，然后开始第一组训练。"
            ),
            done=True,
            profile_patch={},
            missing=[],
        )
    reply = FALLBACK_QUESTIONS[idx]
    if idx == 0:
        reply = (
            "我们先花一分钟明确目标。你这次学习是为了通过某个考试，还是想系统掌握某个领域？"
            "如果是为了考试，考试名称是什么？"
        )
    return OnboardingTurnOut(reply=reply, done=False, profile_patch={}, missing=[])


async def _inherited_profile(db: AsyncSession, kb_id: uuid.UUID) -> dict:
    """已有画像、新增知识库时，继承目标/水平/时间与阶段策略，只补充本库范围。"""
    row = (
        await db.execute(
            select(StudyProfile)
            .where(StudyProfile.kb_id != kb_id, StudyProfile.onboarded.is_(True))
            .order_by(StudyProfile.updated_at.desc())
            .limit(1)
        )
    ).scalars().first()
    if row is None:
        return {}
    inherited = {
        "goal_type": row.goal_type,
        "level_prior": row.level_prior,
        "daily_minutes": row.daily_minutes,
        "preferred_mode": row.preferred_mode,
        "target_date": row.target_date.isoformat() if row.target_date else None,
    }
    strategy = (row.profile_json or {}).get("strategy")
    if isinstance(strategy, dict) and strategy:
        inherited["strategy"] = strategy
    return inherited


def _coach_prompt(
    kb: KnowledgeBase,
    page_count: int,
    source_count: int,
    templates: list[ExamTemplate],
    inherited: dict,
    messages: list[OnboardingMessage],
    draft: dict,
) -> str:
    template_hint = "\n".join(
        f"- {item.name}（code={item.code}，{'内置' if item.is_builtin else '自定义'}）"
        for item in templates
    )
    conversation = "\n".join(
        f"{'用户' if m.role == 'user' else '教练'}：{m.content}" for m in messages
    )
    schema = json.dumps(
        RecordLearningProfileArgs.model_json_schema(), ensure_ascii=False
    )
    inherited_block = (
        "该用户已有画像（继承）："
        + json.dumps(inherited, ensure_ascii=False)
        + "。本次只为新知识库补充本库的主题重点、薄弱环节与阶段偏好；"
        "不要重复追问已有画像中的目标、水平、每日时长。\n"
        if inherited
        else ""
    )
    return (
        "你是 Kiwi 的学习规划教练，正在做学习冷启动访谈。\n"
        "了解用户的学习目标、当前水平、每日时长、目标日期、薄弱环节、优先主题与阶段策略，"
        "并把信息写入学习画像。\n"
        f"知识库「{kb.name}」：{page_count} 个 Wiki 页面、{source_count} 篇素材。\n"
        f"可选考试模板：\n{template_hint}\n"
        + inherited_block
        + f"前端已采集的草稿：{json.dumps(draft or {}, ensure_ascii=False)}\n"
        + f"对话记录：\n{conversation}\n\n"
        "规则：\n"
        "1. 每当用户明确说出任何一个画像字段或阶段偏好，都必须先调用工具 "
        f"{RECORD_TOOL_NAME} 记录下来（可多次调用），再回复用户。\n"
        "2. 阶段策略允许用户用自由自然语言表达，例如某些题型/内容要放到最后、"
        "考前多久再开始、或等基础掌握后再练。不要用固定关键词去猜，而是理解用户意图后，"
        "写入 strategy.defer_types（题型 key："
        + "、".join(QUESTION_TYPE_LABELS.keys())
        + "）与 strategy.start_days_before_exam（单位天；如“最后两个月”=60、"
        "“考前一个月”=30、未指定则留空），并在 strategy.notes 保留用户原话。"
        "绝不能忽略、改成别的基础问题、或把用户点名的题型换成别的。\n"
        "3. 用户只是补充阶段偏好时，先确认已记下，不要重复追问已经回答过的问题；"
        "再追问真正缺失的下一项。\n"
        "4. 用户回复“跳过这个问题”时，视为该项暂无信息，继续下一个缺口。\n"
        "5. 信息足够时，在工具参数里设置 done=true，并在回答中总结画像与阶段安排"
        "（必须包含用户提出的策略）。\n"
        "6. 每轮最多追问一个最关键的缺口；回复简洁、中文。\n\n"
        "工具（JSON Schema）：\n"
        f'{{"name":"{RECORD_TOOL_NAME}","description":"记录用户明确说出的学习画像与阶段策略","input_schema":{schema}}}\n\n'
        "输出协议：只输出一个 JSON 对象，不要使用原生工具调用（如 <|DSML|>）或 XML。\n"
        '调用工具时：{"thought":"…","plan":["…"],"action":{"tool":"record_learning_profile","args":{…},"summary":"…"},"answer":null}\n'
        "记录完成后，下一轮再输出给用户的回复：{\"thought\":\"…\",\"action\":null,\"answer\":\"给用户的回复\"}\n"
        "需要调用工具时不要在同一个 JSON 里写 answer。"
    )


async def _run_onboarding_agent(
    db: AsyncSession,
    kb: KnowledgeBase,
    page_count: int,
    source_count: int,
    templates: list[ExamTemplate],
    inherited: dict,
    payload: OnboardingTurnIn,
) -> tuple[str, dict[str, Any], bool, list[str]]:
    cfg, client = await resolve_study_client(db, kb)
    executor, state, meta = _make_recorder(templates)
    toolbox = Toolbox([_record_tool()], builtin_executor=executor)
    prompt = _coach_prompt(
        kb, page_count, source_count, templates, inherited, payload.messages, payload.draft
    )
    messages: list[dict[str, Any]] = [{"role": "system", "content": prompt}]
    for item in payload.messages:
        messages.append({"role": item.role, "content": item.content})
    ctx = agent_harness.AgentContext(
        messages=messages,
        citations=[],
        intent="note",
        client=client,
        model_name=cfg.model_name,
        temperature=0.4,
        kb_id=kb.id,
        kb_ids=[kb.id],
        llm_config_id=None,
        model_override=None,
        scope_mode="kb",
        toolbox=toolbox,
        user_query=payload.messages[-1].content if payload.messages else "",
        completion_timeout=120.0,
        fallback_models=await study_fallback_models(db, kb, cfg),
    )
    chunks: list[str] = []
    error = ""
    async for event, data in agent_harness.run_agent(ctx, db):
        if event == "chunk":
            chunks.append(str(data.get("text") or ""))
        elif event == "error":
            error = str(data.get("message") or "冷启动对话失败")
    if error:
        raise StudyEngineError(error)
    reply = "".join(chunks).strip()
    if not reply:
        raise StudyEngineError("LLM 未返回追问内容。")
    return reply, state, bool(meta.get("done")), list(meta.get("missing") or [])


async def onboarding_turn(
    db: AsyncSession, kb_id: uuid.UUID, payload: OnboardingTurnIn
) -> OnboardingTurnOut:
    kb, page_count, source_count = await _kb_context(db, kb_id)
    await ensure_builtin_templates(db)
    templates = await ExamTemplateRepo(db).list_for_kb(kb_id)
    inherited = await _inherited_profile(db, kb_id)

    if not payload.messages:
        await db.commit()
        if inherited:
            goal_label = GOAL_LABELS.get(str(inherited.get("goal_type")), "领域掌握")
            return OnboardingTurnOut(
                reply=(
                    f"你已经有学习画像（{goal_label}，每日约 {inherited.get('daily_minutes')} 分钟），"
                    f"这次只为知识库「{kb.name}」补充本库的学习范围，不重复采集目标信息。\n\n"
                    f"这个知识库有 {page_count} 个 Wiki 页面、{source_count} 篇素材。"
                    "你希望优先学哪些主题？哪些部分最没把握？"
                    "如果某些题型（如论文、主观题）想放到最后再练，也可以直接告诉我。"
                ),
                done=False,
                profile_patch={**inherited, "topics_focus": [], "weak_areas": []},
                missing=["topics_focus", "weak_areas"],
            )
        return OnboardingTurnOut(
            reply=(
                f"开始前先了解一下你的目标。你的知识库「{kb.name}」里有 {page_count} 个 Wiki 页面、"
                f"{source_count} 篇原始素材，我会以这些内容为主要出题依据。\n\n"
                + FALLBACK_QUESTIONS[0]
            ),
            done=False,
            profile_patch={},
            missing=["goal_type", "level_prior", "daily_minutes"],
        )

    try:
        reply, patch, done, missing = await _run_onboarding_agent(
            db, kb, page_count, source_count, templates, inherited, payload
        )
        await db.commit()
        return OnboardingTurnOut(
            reply=reply,
            done=done,
            profile_patch=patch,
            missing=missing,
        )
    except StudyEngineError:
        await db.commit()
        return _fallback_turn(payload.messages)
    except Exception:  # noqa: BLE001 —— 工具/协议异常时也不阻断冷启动
        await db.commit()
        return _fallback_turn(payload.messages)


async def complete_onboarding(
    db: AsyncSession, kb_id: uuid.UUID, payload: OnboardingCompleteIn
) -> StudyProfileOut:
    profile = await StudyProfileRepo(db).get_or_create(kb_id)
    values = payload.profile
    profile.goal_type = values.goal_type
    profile.level_prior = values.level_prior
    profile.daily_minutes = values.daily_minutes
    profile.topics_focus = list(values.topics_focus)
    profile.weak_areas = list(values.weak_areas)
    profile.preferred_mode = values.preferred_mode
    profile.target_date = values.target_date
    profile.exam_template_id = values.exam_template_id
    profile.onboarded = True
    existing_json = dict(values.profile_json or {})
    profile.profile_json = {
        **(profile.profile_json or {}),
        **existing_json,
        "conversation": [m.model_dump() for m in payload.messages][-30:],
        "quick_start": payload.quick_start,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "initial_mastery_prior": {"beginner": 0.0, "foundation": 0.3, "advanced": 0.5}[
            values.level_prior
        ],
    }
    profile.status = "active"
    await db.flush()
    await db.commit()
    await db.refresh(profile)
    return StudyProfileOut.model_validate(profile)


async def default_profile_payload(kb_id: uuid.UUID) -> dict:
    """快速开始使用的默认画像（领域掌握型、无时间约束、渐进式）。"""
    return {
        "goal_type": "domain",
        "level_prior": "beginner",
        "daily_minutes": 30,
        "topics_focus": [],
        "exam_template_id": None,
        "target_date": None,
        "preferred_mode": "auto",
        "weak_areas": [],
        "onboarded": True,
        "profile_json": {"quick_start": True},
        "kb_id": str(kb_id),
    }


def profile_is_ready(profile: StudyProfile | None) -> bool:
    return profile is not None and bool(profile.onboarded)
