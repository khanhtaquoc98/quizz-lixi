"""
Public External API: Question-Quizz cho hệ thống bên ngoài sử dụng.
Hỗ trợ cả 2 chế độ:
  - type="multiple_choice" (mặc định): Câu hỏi trắc nghiệm 4 đáp án A, B, C, D (theo độ tuổi `age`).
  - type="short_answer" (hoặc "iq"): Câu hỏi IQ trả lời ngắn tự điền (kèm danh sách đáp án chấp nhận & chuẩn hoá).

Hỗ trợ gọi bằng cả GET và POST:
  GET  /api/external/question-quizz?type=multiple_choice&age=18&count=1
  GET  /api/external/question-quizz?type=short_answer&topic=...&count=1
  POST /api/external/question-quizz
"""
import asyncio
import os
import random
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.quiz import QuestionOption
from app.services.ai_generator import ai_service
from telegram_iq_bot import FALLBACK, TOPICS, QuestionGenerator, normalize

router = APIRouter(tags=["External Question-Quizz API"])

EXTERNAL_API_KEY = os.getenv("EXTERNAL_QUIZ_API_KEY", "").strip()

iq_generator = QuestionGenerator()


# ----------------------------- Schemas -----------------------------
QuizType = Literal["multiple_choice", "short_answer", "iq"]


class ExternalQuestionItem(BaseModel):
    id: str = Field(..., description="Mã định danh câu hỏi (UUID ngắn)")
    type: Literal["multiple_choice", "short_answer"] = Field(
        ..., description="Loại câu hỏi: trắc nghiệm 4 lựa chọn hoặc trả lời ngắn"
    )
    age: Optional[int] = Field(None, description="Độ tuổi mục tiêu (áp dụng cho multiple_choice)")
    age_label: Optional[str] = Field(None, description="Nhãn độ tuổi (VD: 18+, 10 Tuổi)")
    topic: Optional[str] = Field(None, description="Chủ đề câu hỏi")
    question: str = Field(..., description="Nội dung câu hỏi")
    options: List[QuestionOption] = Field(
        default_factory=list,
        description="Danh sách lựa chọn A/B/C/D (rỗng nếu là short_answer)",
    )
    answer: str = Field(
        ...,
        description="Đáp án chuẩn (A/B/C/D với multiple_choice, hoặc đáp án hiển thị chuẩn với short_answer)",
    )
    answer_text: str = Field(..., description="Nội dung chữ đầy đủ của đáp án đúng")
    accepted_answers: List[str] = Field(
        default_factory=list,
        description="Danh sách mọi biến thể đáp án được chấp nhận (có dấu, không dấu, chữ/số)",
    )
    normalized_answers: List[str] = Field(
        default_factory=list,
        description="Danh sách đáp án đã chuẩn hoá (chữ thường, bỏ dấu, bỏ ký tự đặc biệt) để bên ngoài so khớp nhanh",
    )
    explanation: str = Field("", description="Lời giải thích đáp án")
    fun_fact: Optional[str] = Field(None, description="Thông tin thú vị mở rộng (nếu có)")


class ExternalQuizRequest(BaseModel):
    type: QuizType = Field(
        default="multiple_choice",
        description="multiple_choice (trắc nghiệm A/B/C/D) hoặc short_answer / iq (trả lời ngắn)",
    )
    age: int = Field(default=18, ge=3, le=120, description="Độ tuổi (3 -> 60+), dùng cho multiple_choice")
    count: int = Field(default=1, ge=1, le=10, description="Số lượng câu hỏi cần lấy (1 -> 10)")
    topic: Optional[str] = Field(default=None, description="Chủ đề tuỳ chọn cho câu hỏi IQ / short_answer")
    exclude_questions: List[str] = Field(
        default_factory=list,
        description="Danh sách câu hỏi cũ muốn tránh trùng lặp",
    )


class ExternalQuizMeta(BaseModel):
    count: int
    type: Literal["multiple_choice", "short_answer"]
    generated_at: str


class ExternalQuizResponse(BaseModel):
    success: bool = True
    meta: ExternalQuizMeta
    data: List[ExternalQuestionItem]


# ----------------------------- Helpers -----------------------------
def _check_api_key(x_api_key: Optional[str], api_key_query: Optional[str]):
    """Nếu trên server có cấu hình EXTERNAL_QUIZ_API_KEY thì yêu cầu xác thực, nếu để trống thì mở public."""
    if not EXTERNAL_API_KEY:
        return
    provided = (x_api_key or api_key_query or "").strip()
    if provided != EXTERNAL_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing API key (X-API-Key)")


async def _gen_one_multiple_choice(age: int) -> ExternalQuestionItem:
    q = await ai_service.generate_quiz(age=age)
    ans_key = q.answer.strip().upper()
    ans_text = next((opt.text for opt in q.options if opt.key.upper() == ans_key), ans_key)
    accepted = [ans_key, ans_text]
    norm_list = sorted({normalize(x) for x in accepted if normalize(x)})
    return ExternalQuestionItem(
        id=q.id,
        type="multiple_choice",
        age=q.age,
        age_label=q.age_label,
        topic=None,
        question=q.question,
        options=q.options,
        answer=ans_key,
        answer_text=ans_text,
        accepted_answers=accepted,
        normalized_answers=norm_list,
        explanation=q.explanation,
        fun_fact=q.fun_fact,
    )


async def _gen_one_short_answer(topic: Optional[str], history: List[str]) -> ExternalQuestionItem:
    chosen_topic = (topic or "").strip() or random.choice(TOPICS)
    data: Optional[Dict[str, Any]] = None
    if iq_generator.clients:
        prompt = iq_generator._prompt(chosen_topic, history)
        data = await asyncio.to_thread(iq_generator._call, prompt)
    if not data:
        pool = [item for item in FALLBACK if item["question"] not in history] or FALLBACK
        data = dict(random.choice(pool))

    answers = [str(a).strip() for a in (data.get("answers") or []) if str(a).strip()]
    primary = answers[0] if answers else ""
    norm_list = sorted({normalize(a) for a in answers if normalize(a)})
    return ExternalQuestionItem(
        id=str(uuid.uuid4())[:8],
        type="short_answer",
        age=None,
        age_label=None,
        topic=chosen_topic,
        question=data["question"],
        options=[],
        answer=primary,
        answer_text=primary,
        accepted_answers=answers,
        normalized_answers=norm_list,
        explanation=data.get("explanation", ""),
        fun_fact=None,
    )


async def _build_quiz_response(req: ExternalQuizRequest) -> ExternalQuizResponse:
    canonical_type: Literal["multiple_choice", "short_answer"] = (
        "short_answer" if req.type in ("short_answer", "iq") else "multiple_choice"
    )
    items: List[ExternalQuestionItem] = []
    history = list(req.exclude_questions or [])

    for _ in range(req.count):
        if canonical_type == "multiple_choice":
            item = await _gen_one_multiple_choice(req.age)
        else:
            item = await _gen_one_short_answer(req.topic, history)
            history.append(item.question)
        items.append(item)

    return ExternalQuizResponse(
        success=True,
        meta=ExternalQuizMeta(
            count=len(items),
            type=canonical_type,
            generated_at=datetime.now(timezone.utc).isoformat(),
        ),
        data=items,
    )


# ----------------------------- Endpoints -----------------------------
@router.get("/api/external/question-quizz", response_model=ExternalQuizResponse)
@router.get("/api/question-quizz", response_model=ExternalQuizResponse)
async def get_question_quizz(
    type: QuizType = Query(
        default="multiple_choice",
        description="Loại câu hỏi: multiple_choice | short_answer | iq",
    ),
    age: int = Query(default=18, ge=3, le=120, description="Độ tuổi (3..120) cho multiple_choice"),
    count: int = Query(default=1, ge=1, le=10, description="Số câu hỏi muốn lấy (1..10)"),
    topic: Optional[str] = Query(default=None, description="Chủ đề tuỳ chọn cho câu hỏi IQ / short_answer"),
    api_key: Optional[str] = Query(default=None, description="API Key (nếu server bật EXTERNAL_QUIZ_API_KEY)"),
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    _check_api_key(x_api_key, api_key)
    req = ExternalQuizRequest(type=type, age=age, count=count, topic=topic)
    return await _build_quiz_response(req)


@router.post("/api/external/question-quizz", response_model=ExternalQuizResponse)
@router.post("/api/question-quizz", response_model=ExternalQuizResponse)
async def post_question_quizz(
    req: ExternalQuizRequest,
    api_key: Optional[str] = Query(default=None),
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
):
    _check_api_key(x_api_key, api_key)
    return await _build_quiz_response(req)


@router.get("/api/external/question-quizz/topics")
async def list_quiz_topics():
    """Trả về danh sách chủ đề IQ gợi ý và danh sách nhóm tuổi hỗ trợ."""
    from app.services.question_bank import EXACT_AGES
    return {
        "success": True,
        "data": {
            "iq_topics": TOPICS,
            "ages": EXACT_AGES,
        },
    }
