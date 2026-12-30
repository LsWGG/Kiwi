"""学习模式路由：画像 / 冷启动 / 模板 / 训练 / 仿真考试 / 计划 / 图谱 / 批注。"""

import re
import uuid
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    KnowledgeBase,
    LearningAnnotation,
    LearningTopic,
    Note,
    StudyAttempt,
    StudyQuestion,
    StudySession,
    WikiPage,
)
from app.db.session import get_session
from app.repositories import (
    ExamTemplateRepo,
    LearningAnnotationRepo,
    StudyAttemptRepo,
    StudyProfileRepo,
    StudyReviewRepo,
    StudySessionRepo,
)
from app.schemas.study import (
    ActiveSessionOut,
    AnkiCardOut,
    AnkiDeckOut,
    AnkiDeckRenameIn,
    AnkiImportOut,
    AnnotationIn,
    AnnotationOut,
    AnnotationUpdate,
    AnswerIn,
    AnswerOut,
    ExamTemplateIn,
    ExamTemplateOut,
    FinishOut,
    LearnGraphOut,
    LearningTopicOut,
    MasteryOut,
    MistakeAggregateOut,
    MistakeGroupOut,
    MistakeListOut,
    MistakeOut,
    MockExamAnswerIn,
    MockExamDetail,
    MockExamGenerateIn,
    MockExamReport,
    MockExamSummary,
    OnboardingCompleteIn,
    OnboardingTurnIn,
    OnboardingTurnOut,
    PlanAdjustIn,
    QuestionFeedbackIn,
    QuestionFeedbackOut,
    QuestionOut,
    ReviewDueOut,
    ReviewItemOut,
    SessionHistoryItemOut,
    SessionSlotOut,
    SessionStartOut,
    StudyPlanOut,
    StudyProfileIn,
    StudyProfileOut,
    TopicNoteOut,
    WeeklyReportOut,
)
from app.services import mock_exam as mock_service
from app.services import study_queue
from app.services.anki_decks import (
    AnkiDeckError,
    count_anki_cards,
    delete_anki_card,
    delete_anki_deck,
    list_anki_cards,
    list_anki_decks,
    rename_anki_deck,
    repair_stored_anki_cards,
)
from app.services.anki_export import (
    QUESTION_TYPE_LABELS,
    build_anki_package,
    question_to_card,
    sanitize_deck_segment,
)
from app.services.anki_import import AnkiImportError, import_anki_package
from app.services.desktop_guard import require_online_feature
from app.services.object_store import get_object_store, normalize_key
from app.services.study_engine import (
    WEAK_THRESHOLD,
    StudyEngineError,
    _page_for_question,
    _question_out,
    adjust_study_plan,
    aggregate_mistakes,
    build_weak_topic_drill,
    finish_session,
    generate_drill_question,
    generate_variant,
    get_learn_graph,
    get_mastery,
    get_or_create_session_question,
    get_session_history,
    get_session_slots,
    get_study_plan,
    grade_and_record,
    initialize_anki_session_queue,
    initialize_fixed_session_queue,
    initialize_session_queue,
    list_exam_templates,
    list_mistake_question_ids,
    list_mistakes,
    sync_learning_topics,
)
from app.services.study_onboarding import complete_onboarding, onboarding_turn
from app.services.study_report import build_weekly_report
from app.services.web_research import research_question


async def _require_learning_enabled(
    kb_id: uuid.UUID | None = None,
    session: AsyncSession = Depends(get_session),
) -> None:
    """知识库可关闭学习模式；关闭后拒绝学习接口，避免前端误入。"""
    if kb_id is None:
        return
    kb = await session.get(KnowledgeBase, kb_id)
    if kb is not None and not kb.learning_enabled:
        raise HTTPException(403, "该知识库未开启学习模式，仅用于记录与检索")


router = APIRouter(
    prefix="/api/study", tags=["study"], dependencies=[Depends(_require_learning_enabled)]
)


# ---------- 画像 ----------
@router.get("/profile", response_model=StudyProfileOut | None)
async def get_profile(
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    return await StudyProfileRepo(session).get_by_kb(kb_id)


@router.put("/profile", response_model=StudyProfileOut)
async def put_profile(
    payload: StudyProfileIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    repo = StudyProfileRepo(session)
    profile = await repo.get_or_create(kb_id)
    profile.goal_type = payload.goal_type
    profile.level_prior = payload.level_prior
    profile.daily_minutes = payload.daily_minutes
    profile.topics_focus = list(payload.topics_focus)
    profile.exam_template_id = payload.exam_template_id
    profile.target_date = payload.target_date
    profile.preferred_mode = payload.preferred_mode
    profile.weak_areas = list(payload.weak_areas)
    if payload.profile_json:
        # 合并而不是覆盖：避免编辑画像时丢掉冷启动对话 / 阶段策略。
        profile.profile_json = {**(profile.profile_json or {}), **payload.profile_json}
    if payload.onboarded is not None:
        profile.onboarded = payload.onboarded
    profile.status = "active"
    await session.flush()
    await session.commit()
    await session.refresh(profile)
    return profile


# ---------- 冷启动 ----------
@router.post("/onboarding/turn", response_model=OnboardingTurnOut)
async def onboarding_turn_api(
    payload: OnboardingTurnIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await onboarding_turn(session, kb_id, payload)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/onboarding/complete", response_model=StudyProfileOut)
async def onboarding_complete_api(
    payload: OnboardingCompleteIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await complete_onboarding(session, kb_id, payload)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


# ---------- 考试场景模板 ----------
@router.get("/exam-templates", response_model=list[ExamTemplateOut])
async def exam_templates(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await list_exam_templates(session, kb_id)


def _validate_template_sections(payload: ExamTemplateIn) -> None:
    if not payload.question_types:
        raise HTTPException(400, "至少需要配置一种题型。")
    from app.services.study_engine import QUESTION_TYPE_LABELS

    for item in payload.question_types:
        if not isinstance(item, dict):
            raise HTTPException(400, "题型配置必须是对象。")
        if item.get("type") not in QUESTION_TYPE_LABELS:
            raise HTTPException(400, f"未知题型：{item.get('type')}")
        if int(item.get("count", 0)) < 0 or float(item.get("score", 0)) < 0:
            raise HTTPException(400, "题型数量与分值不能为负。")


@router.post("/exam-templates", response_model=ExamTemplateOut, status_code=201)
async def create_exam_template(
    payload: ExamTemplateIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    _validate_template_sections(payload)
    code = (payload.code or "").strip()
    if not code:
        code = f"custom_{uuid.uuid4().hex[:8]}"
    existing = await ExamTemplateRepo(session).list_for_kb(kb_id)
    if any(t.kb_id == kb_id and t.code == code for t in existing):
        raise HTTPException(400, "模板 code 已存在，请换一个。")
    from app.db.models import ExamTemplate

    row = ExamTemplate(
        kb_id=kb_id,
        name=payload.name,
        code=code,
        description=payload.description,
        is_builtin=False,
        question_types_json=payload.question_types,
        scoring_rules_json=payload.scoring_rules,
        passing_criteria_json=payload.passing_criteria,
        duration_minutes=payload.duration_minutes,
        difficulty_distribution=payload.difficulty_distribution,
        coverage_domains=payload.coverage_domains,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@router.patch("/exam-templates/{template_id}", response_model=ExamTemplateOut)
async def update_exam_template(
    template_id: uuid.UUID,
    payload: ExamTemplateIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    _validate_template_sections(payload)
    row = await ExamTemplateRepo(session).get_for_kb(kb_id, template_id)
    if row is None:
        raise HTTPException(404, "模板不存在。")
    if row.is_builtin:
        raise HTTPException(400, "内置模板不可修改，请复制后自定义。")
    row.name = payload.name
    row.description = payload.description
    row.question_types_json = payload.question_types
    row.scoring_rules_json = payload.scoring_rules
    row.passing_criteria_json = payload.passing_criteria
    row.duration_minutes = payload.duration_minutes
    row.difficulty_distribution = payload.difficulty_distribution
    row.coverage_domains = payload.coverage_domains
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/exam-templates/{template_id}", status_code=204)
async def delete_exam_template(
    template_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    row = await ExamTemplateRepo(session).get_for_kb(kb_id, template_id)
    if row is None:
        raise HTTPException(404, "模板不存在。")
    if row.is_builtin:
        raise HTTPException(400, "内置模板不可删除。")
    await session.delete(row)
    await session.commit()
    return Response(status_code=204)


# ---------- 训练会话 ----------
@router.post("/sessions", response_model=SessionStartOut)
async def start_session(
    kb_id: uuid.UUID,
    mode: str = Query(default="drill", pattern="^(drill|review|anki|mistakes)$"),
    question_type: str | None = Query(default=None),
    topic_slug: str | None = Query(default=None),
    deck: str | None = Query(default=None),
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    session: AsyncSession = Depends(get_session),
):
    if mode == "mistakes":
        ids = await list_mistake_question_ids(
            session,
            kb_id,
            question_type=question_type,
            topic_slug=topic_slug,
            deck=deck,
            date=date,
        )
        if not ids:
            raise HTTPException(400, "当前筛选条件下没有可练习的错题")
        sess = await StudySessionRepo(session).create(kb_id, "mistakes")
        await session.commit()
        try:
            question = await initialize_fixed_session_queue(
                sess.id, kb_id, ids, mode="mistakes"
            )
        except StudyEngineError as e:
            await session.delete(sess)
            await session.commit()
            raise HTTPException(400, str(e)) from e
        return SessionStartOut(
            session_id=sess.id,
            mode="mistakes",
            size=len(ids),
            question=question,
        )
    if mode == "anki":
        name = (deck or topic_slug or "").strip()
        if not name:
            raise HTTPException(400, "请选择要练习的 Anki 牌组")
        if len(name) > 120:
            raise HTTPException(400, "牌组名过长，暂不支持练习")
        total = await count_anki_cards(session, kb_id, name)
        if total <= 0:
            raise HTTPException(404, "牌组不存在或已无卡片")
        sess = await StudySessionRepo(session).create(
            kb_id, "anki", topic_slug=name
        )
        await session.commit()
        try:
            question = await initialize_anki_session_queue(sess.id, kb_id, name)
        except StudyEngineError as e:
            await session.delete(sess)
            await session.commit()
            raise HTTPException(400, str(e)) from e
        return SessionStartOut(
            session_id=sess.id,
            mode="anki",
            size=total,
            question=question,
            deck=name,
        )
    try:
        question = await generate_drill_question(kb_id, mode, question_type, topic_slug)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    sess = await StudySessionRepo(session).create(
        kb_id, mode, topic_slug=topic_slug, last_question_id=question.id
    )
    await session.commit()
    await initialize_session_queue(
        sess.id, mode=mode, size=10, first_question_id=question.id
    )
    return SessionStartOut(session_id=sess.id, mode=mode, question=question)


@router.post("/sessions/weak", response_model=SessionStartOut)
async def start_weak_session(
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """从学习计划/整卷报告直接针对薄弱点开始训练。"""
    try:
        question = await build_weak_topic_drill(kb_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    sess = await StudySessionRepo(session).create(
        kb_id, "drill", last_question_id=question.id
    )
    await session.commit()
    await initialize_session_queue(
        sess.id, mode="drill", size=10, first_question_id=question.id
    )
    return SessionStartOut(session_id=sess.id, mode="drill", question=question)


@router.get("/sessions/{session_id}/history", response_model=list[SessionHistoryItemOut])
async def session_history(
    session_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """答题卡回看：返回会话内已作答题目与判分结果。"""
    try:
        items = await get_session_history(session_id, kb_id)
    except StudyEngineError as e:
        raise HTTPException(404, str(e)) from e
    return [
        SessionHistoryItemOut(index=index, question=question, result=result)
        for index, (question, result) in enumerate(items, start=1)
    ]


@router.get("/sessions/active", response_model=ActiveSessionOut | None)
async def active_session(
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    sess = await StudySessionRepo(session).get_latest_active(kb_id)
    if sess is None:
        return None
    if (sess.mode or "") == "anki":
        await repair_stored_anki_cards(session, kb_id)
    correct, total = await StudyAttemptRepo(session).counts_for_session(sess.id)
    pending = None
    if sess.last_question_id is not None:
        answered = (
            await session.execute(
                select(StudyAttempt.id).where(
                    StudyAttempt.session_id == sess.id,
                    StudyAttempt.question_id == sess.last_question_id,
                )
            )
        ).scalar_one_or_none()
        if answered is None:
            q = await session.get(StudyQuestion, sess.last_question_id)
            if q is not None:
                page = await _page_for_question(session, q)
                pending = _question_out(
                    q,
                    page.slug if page else None,
                    page.title if page else None,
                )
    is_anki = (sess.mode or "") == "anki"
    deck = sess.topic_slug if is_anki else None
    queue = await study_queue.load(sess.id)
    size = int(queue.get("size") or 10) if queue else 10
    if is_anki and deck:
        cards = await count_anki_cards(session, kb_id, deck)
        if cards > 0:
            size = cards
    return ActiveSessionOut(
        session_id=sess.id,
        mode=sess.mode or "drill",
        answered_count=total,
        correct_count=correct,
        size=size,
        question=pending,
        deck=deck,
    )


@router.get("/sessions/{session_id}/slots", response_model=list[SessionSlotOut])
async def session_slots(
    session_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """答题卡题位：返回全部题位的题目 ID 与题型（未生成题位为空）。"""
    try:
        return await get_session_slots(session_id, kb_id)
    except StudyEngineError as e:
        raise HTTPException(404, str(e)) from e


@router.post("/sessions/{session_id}/questions", response_model=QuestionOut)
async def next_question(
    session_id: uuid.UUID,
    question_type: str | None = Query(default=None),
    position: int | None = Query(default=None, ge=1),
    session: AsyncSession = Depends(get_session),
):
    """按顺序取下一题，或按答题卡题号定位（必要时按顺序补齐题位）。"""
    try:
        return await get_or_create_session_question(
            session_id, position=position, question_type=question_type
        )
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e

@router.post("/sessions/{session_id}/answer", response_model=AnswerOut)
async def answer(
    session_id: uuid.UUID,
    payload: AnswerIn,
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await grade_and_record(
            session_id,
            payload.question_id,
            payload.selected_index,
            payload.time_ms,
            payload.selected_indexes,
            payload.text,
        )
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    sess = await session.get(StudySession, session_id)
    if sess is not None and sess.last_question_id == payload.question_id:
        sess.last_question_id = None
        await session.commit()
    return result


@router.post("/sessions/{session_id}/finish", response_model=FinishOut)
async def finish(session_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    try:
        return await finish_session(session_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


# ---------- 题目附加动作 ----------
@router.post("/questions/{question_id}/variant", response_model=QuestionOut)
async def question_variant(
    question_id: uuid.UUID,
    kb_id: uuid.UUID,
    question_type: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await generate_variant(kb_id, question_id, question_type)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/questions/{question_id}/feedback", response_model=QuestionFeedbackOut)
async def question_feedback(
    question_id: uuid.UUID,
    payload: QuestionFeedbackIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    q = await session.get(StudyQuestion, question_id)
    if q is None or q.kb_id != kb_id:
        raise HTTPException(404, "题目不存在。")
    qj = dict(q.question_json or {})
    feedback = list(qj.get("feedback") or [])
    feedback.append(
        {
            "kind": payload.kind,
            "detail": payload.detail,
            "at": datetime.now(timezone.utc).isoformat(),
        }
    )
    qj["feedback"] = feedback
    q.question_json = qj
    q.cache_status = "invalid"
    if payload.kind == "source":
        # 桌面版不联网核查；直接拒绝，避免记录一条「已验证」的误导状态。
        require_online_feature("study_web_search")
        await research_question(session, kb_id, q)
    await session.commit()
    return QuestionFeedbackOut(
        ok=True,
        cache_invalidated=True,
        message="已记录反馈，题目缓存已失效，下次会重新生成。",
    )


@router.post("/questions/{question_id}/verify", response_model=QuestionOut)
async def question_verify(
    question_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    require_online_feature("study_web_search")
    q = await session.get(StudyQuestion, question_id)
    if q is None or q.kb_id != kb_id:
        raise HTTPException(404, "题目不存在。")
    await research_question(session, kb_id, q)
    page = await _page_for_question(session, q)
    await session.commit()
    from app.services.study_engine import _question_out

    return _question_out(q, page.slug if page else None, page.title if page else None)


# ---------- 仿真考试 ----------
@router.post("/mock-exams", response_model=MockExamSummary, status_code=201)
async def create_mock_exam_api(
    payload: MockExamGenerateIn,
    kb_id: uuid.UUID,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    try:
        exam = await mock_service.create_mock_exam(session, kb_id, payload)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    background.add_task(mock_service.generate_mock_exam_task, exam.id)
    return exam


@router.get("/mock-exams", response_model=list[MockExamSummary])
async def list_mock_exams_api(
    kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    return await mock_service.list_mock_exams(session, kb_id)


@router.get("/mock-exams/{exam_id}", response_model=MockExamDetail)
async def mock_exam_detail(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    try:
        detail = await mock_service.get_mock_exam_detail(session, kb_id, exam_id)
    except Exception as e:
        raise HTTPException(404, f"试卷不存在：{e}") from e
    if detail.status == "grading":
        background.add_task(mock_service.grade_mock_exam_task, exam_id)
    return detail


@router.post("/mock-exams/{exam_id}/start", response_model=MockExamSummary)
async def start_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await mock_service.start_mock_exam(session, kb_id, exam_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/mock-exams/{exam_id}/pause", response_model=MockExamSummary)
async def pause_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """切出学习模式时暂停计时（README 4.6）。"""
    return await mock_service.pause_mock_exam(session, kb_id, exam_id)


@router.post("/mock-exams/{exam_id}/resume", response_model=MockExamSummary)
async def resume_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """回到学习模式时继续计时。"""
    return await mock_service.resume_mock_exam(session, kb_id, exam_id)


@router.patch("/mock-exams/{exam_id}/items/{item_id}")
async def save_mock_answer_api(
    exam_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MockExamAnswerIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        await mock_service.save_mock_answer(
            session,
            kb_id,
            exam_id,
            item_id,
            payload.selected_index,
            payload.selected_indexes,
            payload.text,
            payload.time_spent_seconds,
        )
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@router.post("/mock-exams/{exam_id}/submit", response_model=MockExamSummary)
async def submit_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    try:
        exam = await mock_service.submit_mock_exam(session, kb_id, exam_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    if exam.status == "grading":
        background.add_task(mock_service.grade_mock_exam_task, exam.id)
    return exam


@router.get("/mock-exams/{exam_id}/report", response_model=MockExamReport)
async def mock_exam_report(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await mock_service.get_mock_exam_report(session, kb_id, exam_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/mock-exams/{exam_id}/retry", response_model=MockExamSummary)
async def retry_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    try:
        exam = await mock_service.retry_mock_exam(session, kb_id, exam_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    background.add_task(mock_service.generate_mock_exam_task, exam.id)
    return exam


@router.post("/mock-exams/{exam_id}/retake", response_model=MockExamSummary)
async def retake_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
):
    try:
        exam = await mock_service.retake_mock_exam(session, kb_id, exam_id)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e
    background.add_task(mock_service.generate_mock_exam_task, exam.id)
    return exam


@router.delete("/mock-exams/{exam_id}", status_code=204)
async def delete_mock_exam_api(
    exam_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        await mock_service.delete_mock_exam(session, kb_id, exam_id)
    except Exception as e:
        raise HTTPException(400, f"删除失败：{e}") from e
    return Response(status_code=204)


# ---------- 错题本 / 复习 / 掌握度 ----------
@router.get("/mistakes", response_model=MistakeListOut)
async def mistakes(
    kb_id: uuid.UUID,
    question_type: str | None = Query(default=None),
    topic_slug: str | None = Query(default=None),
    deck: str | None = Query(default=None),
    date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    limit: int = Query(default=100, ge=1, le=300),
    session: AsyncSession = Depends(get_session),
):
    items, total = await list_mistakes(
        session, kb_id, question_type, topic_slug, limit, deck=deck, date=date
    )
    return MistakeListOut(total=total, items=[MistakeOut(**i) for i in items])


@router.get("/mistakes/aggregate", response_model=MistakeAggregateOut)
async def mistakes_aggregate(
    kb_id: uuid.UUID,
    group_by: str = Query(default="deck", pattern="^(deck|date)$"),
    question_type: str | None = Query(default=None),
    topic_slug: str | None = Query(default=None),
    session: AsyncSession = Depends(get_session),
):
    """错题聚合查询：按 Anki 牌组或日期汇总错题数量与题型分布。"""
    total, groups = await aggregate_mistakes(
        session, kb_id, group_by, question_type, topic_slug
    )
    return MistakeAggregateOut(
        group_by=group_by,
        total=total,
        items=[MistakeGroupOut(**group) for group in groups],
    )


@router.get("/reviews/due", response_model=ReviewDueOut)
async def due_reviews(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    now = datetime.now(timezone.utc)
    repo = StudyReviewRepo(session)
    rows = await repo.list_due(kb_id, now)
    profile = await StudyProfileRepo(session).get_by_kb(kb_id)
    mastery_map = dict(profile.mastery or {}) if profile else {}
    topic_rows = (
        await session.execute(
            select(LearningTopic).where(LearningTopic.kb_id == kb_id)
        )
    ).scalars().all()
    topic_map = {t.slug: t for t in topic_rows}
    items = [
        ReviewItemOut(
            slug=review.slug,
            title=topic_map[review.slug].title if review.slug in topic_map else (page.title if page else review.slug),
            mastery=round(float(mastery_map.get(review.slug, 0.0)), 4),
            due_at=review.due_at,
            interval_days=review.interval_days,
            repetitions=review.repetitions,
            domain=(topic_map[review.slug].domain or "") if review.slug in topic_map else "",
            content_updated=bool(topic_map[review.slug].content_updated) if review.slug in topic_map else False,
        )
        for review, page in rows
    ]
    next_due = None if items else await repo.next_due_at(kb_id, now)
    return ReviewDueOut(total=len(items), items=items, next_due_at=next_due)


@router.get("/export/anki")
async def export_anki(
    kb_id: uuid.UUID,
    group_by: str = Query(default="none", pattern="^(none|type|topic)$"),
    session: AsyncSession = Depends(get_session),
):
    """把知识库题库导出为 Anki `.apkg`。

    ``group_by`` 控制牌组映射：``none`` 单牌组、``type`` 按题型、
    ``topic`` 按知识点拆分。只导出仍在缓存中启用的题目。
    """
    kb = await session.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(404, "知识库不存在")
    questions = (
        (
            await session.execute(
                select(StudyQuestion)
                .where(
                    StudyQuestion.kb_id == kb_id,
                    StudyQuestion.cache_status == "active",
                )
                .order_by(StudyQuestion.topic_slug, StudyQuestion.question_type)
            )
        )
        .scalars()
        .all()
    )
    if not questions:
        raise HTTPException(
            404, "题库还没有可导出的题目，请先完成一次训练或仿真考试"
        )

    pages = (
        (await session.execute(select(WikiPage).where(WikiPage.kb_id == kb_id)))
        .scalars()
        .all()
    )
    title_by_id = {page.id: page.title for page in pages}
    title_by_slug = {page.slug: page.title for page in pages}
    deck_root = f"Kiwi::{sanitize_deck_segment(kb.name or '学习')}"

    store = get_object_store()
    media: dict[str, bytes] = {}
    cards = []
    for question in questions:
        question_json = question.question_json or {}
        cite_slug = str(question.topic_slug or question_json.get("cite_slug") or "")
        cite_title = (
            title_by_id.get(question.wiki_page_id)
            or title_by_slug.get(cite_slug)
            or ""
        )
        if group_by == "type":
            label = QUESTION_TYPE_LABELS.get(question.question_type, "其它")
            deck = f"{deck_root}::{sanitize_deck_segment(label)}"
        elif group_by == "topic":
            deck = (
                f"{deck_root}::"
                f"{sanitize_deck_segment(cite_title or cite_slug or '未分类')}"
            )
        else:
            deck = deck_root
        card = question_to_card(
            question_id=question.id,
            question_type=question.question_type,
            question_json=question_json,
            answer_json=question.answer_json or {},
            difficulty=question.difficulty,
            deck=deck,
            cite_title=cite_title,
            topic_tag=cite_slug,
            extra_tags=[str(tag) for tag in question_json.get("anki_tags") or []],
        )
        # 导入时保留的媒体（图片 / 附件）重新打包进牌组，保证往返不丢文件。
        images: list[str] = []
        for ref in question_json.get("media") or []:
            url = str(ref.get("url") or "") if isinstance(ref, dict) else ""
            if not url.startswith("/media/"):
                continue
            relative = unquote(url[len("/media/") :])
            key = f"media/{normalize_key(relative)}"
            stat = await store.stat(key)
            if stat is None or stat.size > 25 * 1024 * 1024:
                continue
            name = f"{question.id.hex[:8]}-{Path(relative).name}"
            media[name] = await store.read_bytes(key)
            images.append(f'<div class="kiwi-media"><img src="{escape(name)}" alt=""></div>')
        card.front_html += "".join(images)
        cards.append(card)

    package = build_anki_package(cards, deck_root, media=media)
    safe_name = re.sub(r"[/\\]+", "_", kb.name or "kiwi").strip() or "kiwi"
    filename = quote(f"{safe_name}-Anki.apkg")
    return Response(
        content=package,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Kiwi-Anki-Count": str(len(cards)),
        },
    )


@router.post("/import/anki", response_model=AnkiImportOut)
async def import_anki(
    kb_id: uuid.UUID,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
):
    """导入 Anki `.apkg` / `.colpkg`：识别题型、牌组、标签与媒体。

    重复导入同一牌组会按题目指纹跳过，不产生重复题目。
    """
    filename = (file.filename or "").lower()
    if not filename.endswith((".apkg", ".colpkg")):
        raise HTTPException(400, "请选择 .apkg 或 .colpkg 牌组文件")
    payload = await file.read()
    try:
        result = await import_anki_package(session, kb_id, payload)
    except AnkiImportError as e:
        raise HTTPException(400, str(e)) from e
    return AnkiImportOut(
        imported=result.imported,
        skipped=result.skipped,
        media_files=result.media_files,
        decks=result.decks,
        updated=result.updated,
    )


# ---------- Anki 牌组管理与练习 ----------
@router.get("/anki/decks", response_model=list[AnkiDeckOut])
async def anki_decks(
    kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)
):
    """列出当前知识库已导入的 Anki 牌组与题型分布。"""
    return await list_anki_decks(session, kb_id)


@router.get("/anki/decks/cards", response_model=list[AnkiCardOut])
async def anki_deck_cards(
    kb_id: uuid.UUID,
    deck: str = Query(min_length=1, max_length=200),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_session),
):
    """查看某个导入牌组内的卡片。"""
    try:
        return await list_anki_cards(session, kb_id, deck, limit=limit, offset=offset)
    except AnkiDeckError as e:
        raise HTTPException(404, str(e)) from e


@router.patch("/anki/decks")
async def anki_deck_rename(
    kb_id: uuid.UUID,
    payload: AnkiDeckRenameIn,
    session: AsyncSession = Depends(get_session),
):
    """重命名导入的牌组（同步更新本组中的卡片）。"""
    try:
        updated = await rename_anki_deck(session, kb_id, payload.deck, payload.name)
    except AnkiDeckError as e:
        raise HTTPException(400, str(e)) from e
    return {"deck": payload.name.strip(), "updated": updated}


@router.delete("/anki/decks")
async def anki_deck_delete(
    kb_id: uuid.UUID,
    deck: str = Query(min_length=1, max_length=200),
    session: AsyncSession = Depends(get_session),
):
    """删除导入的牌组及其全部卡片。"""
    deleted = await delete_anki_deck(session, kb_id, deck)
    return {"deck": deck.strip(), "deleted": deleted}


@router.delete("/anki/cards/{question_id}")
async def anki_card_delete(
    question_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """删除导入牌组中的单张卡片。"""
    try:
        deck = await delete_anki_card(session, kb_id, question_id)
    except AnkiDeckError as e:
        raise HTTPException(404, str(e)) from e
    return {"id": str(question_id), "deck": deck, "deleted": 1}


@router.get("/report/weekly", response_model=WeeklyReportOut)
async def weekly_report(
    kb_id: uuid.UUID,
    days: int = Query(default=7, ge=1, le=30),
    session: AsyncSession = Depends(get_session),
):
    """每周学习报告：答题量 / 正确率 / 薄弱知识点与留存曲线。"""
    return await build_weekly_report(session, kb_id, days=days)


@router.get("/mastery", response_model=MasteryOut)
async def mastery(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await get_mastery(session, kb_id)


@router.get("/topics", response_model=list[LearningTopicOut])
async def topics(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    """知识点列表：供笔记「关联知识点」块挑选。"""
    rows = await sync_learning_topics(session, kb_id)
    profile = await StudyProfileRepo(session).get_by_kb(kb_id)
    mastery_map = dict(profile.mastery or {}) if profile else {}
    await session.commit()
    items = [
        LearningTopicOut(
            id=topic.id,
            slug=topic.slug,
            title=topic.title,
            domain=topic.domain or "",
            mastery=round(float(mastery_map.get(topic.slug, topic.mastery_score or 0.0)), 4),
            weak=(
                topic.slug in mastery_map
                and float(mastery_map.get(topic.slug, 0.0)) < WEAK_THRESHOLD
            ),
            wiki_page_id=topic.wiki_page_id,
        )
        for topic in rows
        if topic.active
    ]
    items.sort(key=lambda item: item.mastery)
    return items


TOPIC_MARKER_RE = re.compile(r"#kiwi-topic-[0-9a-fA-F-]{36}")
MAX_TOPIC_NOTE_CHARS = 2000


def _topic_note_excerpt(body_md: str, marker: str) -> str:
    """从笔记 Markdown 中提取包含知识点标记的引用块正文。"""
    blocks = re.split(r"\n\s*\n", body_md or "")
    parts: list[str] = []
    for block in blocks:
        if marker not in block:
            continue
        lines: list[str] = []
        for raw in block.splitlines():
            line = raw[1:].lstrip() if raw.startswith(">") else raw
            if not line.strip():
                lines.append("")
                continue
            if line.startswith("[!TIP]"):
                continue
            if marker in line:
                continue
            lines.append(line)
        text = "\n".join(lines).strip()
        if text:
            parts.append(text)
    return "\n\n".join(parts)[:MAX_TOPIC_NOTE_CHARS]


async def _load_topic_notes(
    session: AsyncSession, kb_id: uuid.UUID, topic: LearningTopic
) -> list[TopicNoteOut]:
    marker = f"#kiwi-topic-{topic.id}"
    rows = (
        (
            await session.execute(
                select(Note)
                .where(Note.kb_id == kb_id, Note.body_md.contains(marker))
                .order_by(Note.updated_at.desc())
                .limit(100)
            )
        )
        .scalars()
        .all()
    )
    return [
        TopicNoteOut(
            note_id=note.id,
            title=note.title or "无标题笔记",
            excerpt=_topic_note_excerpt(note.body_md or "", marker),
            updated_at=note.updated_at,
        )
        for note in rows
        if TOPIC_MARKER_RE.search(note.body_md or "")
    ]


# 训练题只携带 topic_slug，按 slug 提供同一份「我的笔记」。
# 必须声明在 /topics/{topic_id}/notes 之前，避免被 UUID 路径抢先匹配。
@router.get("/topics/by-slug/{topic_slug}/notes", response_model=list[TopicNoteOut])
async def topic_notes_by_slug(
    topic_slug: str,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    topic = (
        await session.execute(
            select(LearningTopic).where(
                LearningTopic.kb_id == kb_id, LearningTopic.slug == topic_slug
            )
        )
    ).scalars().first()
    if topic is None:
        raise HTTPException(404, "知识点不存在。")
    return await _load_topic_notes(session, kb_id, topic)


@router.get("/topics/{topic_id}/notes", response_model=list[TopicNoteOut])
async def topic_notes(
    topic_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    """知识点关联的学习笔记：复习时作为「我的笔记」引用。"""
    topic = await session.get(LearningTopic, topic_id)
    if topic is None or topic.kb_id != kb_id:
        raise HTTPException(404, "知识点不存在。")
    return await _load_topic_notes(session, kb_id, topic)


@router.get("/graph", response_model=LearnGraphOut)
async def learn_graph(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await get_learn_graph(session, kb_id)


@router.get("/plan", response_model=StudyPlanOut)
async def study_plan(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    return await get_study_plan(session, kb_id)


@router.patch("/plan", response_model=StudyPlanOut)
async def adjust_plan(
    kb_id: uuid.UUID,
    payload: PlanAdjustIn,
    session: AsyncSession = Depends(get_session),
):
    try:
        return await adjust_study_plan(session, kb_id, payload)
    except StudyEngineError as e:
        raise HTTPException(400, str(e)) from e


# ---------- 个人批注 ----------
@router.get("/annotations", response_model=list[AnnotationOut])
async def annotations(
    kb_id: uuid.UUID,
    target_type: str | None = Query(default=None, pattern="^(wiki|note|question)$"),
    target_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    session: AsyncSession = Depends(get_session),
):
    repo = LearningAnnotationRepo(session)
    if target_type and target_id:
        rows = await repo.list_for_target(kb_id, target_type, target_id)
    else:
        stmt = select(LearningAnnotation).where(LearningAnnotation.kb_id == kb_id)
        if target_type:
            stmt = stmt.where(LearningAnnotation.target_type == target_type)
        if target_id:
            stmt = stmt.where(LearningAnnotation.target_id == target_id)
        stmt = stmt.order_by(LearningAnnotation.created_at.desc()).limit(limit)
        rows = list((await session.execute(stmt)).scalars().all())
    return rows


async def _validate_annotation_target(
    session: AsyncSession,
    kb_id: uuid.UUID,
    target_type: str,
    target_id: uuid.UUID,
) -> None:
    if target_type == "wiki":
        page = await session.get(WikiPage, target_id)
        if page is None or page.kb_id != kb_id:
            raise HTTPException(404, "Wiki 页面不存在。")
    elif target_type == "note":
        note = await session.get(Note, target_id)
        if note is None or note.kb_id != kb_id:
            raise HTTPException(404, "笔记不存在。")
    elif target_type == "question":
        q = await session.get(StudyQuestion, target_id)
        if q is None or q.kb_id != kb_id:
            raise HTTPException(404, "题目不存在。")


@router.post("/annotations", response_model=AnnotationOut, status_code=201)
async def create_annotation(
    payload: AnnotationIn,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    await _validate_annotation_target(
        session, kb_id, payload.target_type, payload.target_id
    )
    row = LearningAnnotation(
        kb_id=kb_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        content_md=payload.content_md,
        quote=payload.quote,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@router.patch("/annotations/{annotation_id}", response_model=AnnotationOut)
async def update_annotation(
    annotation_id: uuid.UUID,
    payload: AnnotationUpdate,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        row = await LearningAnnotationRepo(session).get(kb_id, annotation_id)
    except Exception as e:
        raise HTTPException(404, "批注不存在。") from e
    row.content_md = payload.content_md
    await session.commit()
    await session.refresh(row)
    return row


@router.delete("/annotations/{annotation_id}", status_code=204)
async def delete_annotation(
    annotation_id: uuid.UUID,
    kb_id: uuid.UUID,
    session: AsyncSession = Depends(get_session),
):
    try:
        row = await LearningAnnotationRepo(session).get(kb_id, annotation_id)
    except Exception as e:
        raise HTTPException(404, "批注不存在。") from e
    await session.delete(row)
    await session.commit()
    return Response(status_code=204)


# ---------- 知识库学习状态（供 KB 概览展示） ----------
@router.get("/status")
async def study_status(kb_id: uuid.UUID, session: AsyncSession = Depends(get_session)):
    profile = await StudyProfileRepo(session).get_by_kb(kb_id)
    from sqlalchemy import func

    page_count = int(
        (
            await session.execute(
                select(func.count(WikiPage.id)).where(WikiPage.kb_id == kb_id)
            )
        ).scalar_one()
        or 0
    )
    reviews = await StudyReviewRepo(session).list_due(kb_id, datetime.now(timezone.utc))
    mastery = dict(profile.mastery or {}) if profile else {}
    kb = await session.get(KnowledgeBase, kb_id)
    return {
        "kb_id": str(kb_id),
        "kb_name": kb.name if kb else "",
        "onboarded": bool(profile.onboarded) if profile else False,
        "goal_type": profile.goal_type if profile else None,
        "daily_minutes": profile.daily_minutes if profile else None,
        "target_date": profile.target_date.isoformat() if profile and profile.target_date else None,
        "page_count": page_count,
        "attempted_topics": len(mastery),
        "due_reviews": len(reviews),
        "mastered_topics": sum(1 for v in mastery.values() if float(v) >= 0.7),
    }
