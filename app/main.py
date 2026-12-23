import hashlib
import traceback
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.responses import HTMLResponse, Response, PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.config import settings
from app.models.quiz import (
    GenerateQuizRequest,
    QuizQuestion,
    SubmitAnswerRequest,
    SubmitAnswerResponse,
)
from app.services.question_bank import EXACT_AGES, get_age_info
from app.services.ai_generator import ai_service
from app.services.game_config import get_config

app = FastAPI(
    title="Ai Được Lì Xì",
    description="Ứng dụng đố vui trí tuệ AI chọn theo tuổi cụ thể từ 3 tuổi đến Đại học, nhận lì xì 50k (đúng) hoặc 5k (sai).",
    version="2.0.0"
)

from app.telegram_webhook import router as telegram_router
from app.external_quiz_api import router as external_quiz_router
from app.game_api import router as game_router
app.include_router(telegram_router)
app.include_router(external_quiz_router)
app.include_router(game_router)

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    err_trace = traceback.format_exc()
    print(f"FASTAPI ERROR on {request.url.path}:\n{err_trace}")
    return PlainTextResponse(f"FastAPI Exception:\n{err_trace}", status_code=500)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def vercel_path_middleware(request: Request, call_next):
    try:
        target_path = request.query_params.get("__path")
        if target_path is not None:
            clean_path = "/" + target_path.lstrip("/")
            request.scope["path"] = clean_path
        elif request.scope.get("path") in ["/api/index.py", "/app/main.py"]:
            request.scope["path"] = "/"
    except Exception as e:
        print("[vercel_path_middleware] error:", e)
    return await call_next(request)

BASE_DIR = Path(__file__).resolve().parent
# Check both app/static and root static
static_dir = BASE_DIR / "static"
if not static_dir.exists():
    static_dir = BASE_DIR.parent / "static"

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

def get_asset_content(rel_path: str) -> str:
    for base in [BASE_DIR, BASE_DIR.parent]:
        f = base / "static" / rel_path
        if f.exists():
            try:
                return f.read_text(encoding="utf-8")
            except Exception:
                pass
    return ""

def asset_url(rel_path: str) -> str:
    """Gắn mã theo nội dung file để trình duyệt không dùng JS/CSS cũ sau khi deploy."""
    version = hashlib.md5(get_asset_content(rel_path).encode("utf-8")).hexdigest()[:8]
    return f"/static/{rel_path}?v={version}"

templates.env.globals["asset_url"] = asset_url

async def render_index(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "Ai Được Lì Xì",
            "exact_ages": EXACT_AGES,
            "game_config": (await get_config()).public(),
            "inline_css": get_asset_content("css/style.css"),
            "inline_js": get_asset_content("js/app.js")
        }
    )

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    return templates.TemplateResponse(request=request, name="admin.html", context={})

@app.get("/api/index.py", response_class=HTMLResponse)
@app.get("/app/main.py", response_class=HTMLResponse)
async def vercel_fallback(request: Request):
    return await render_index(request)

@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return await render_index(request)

@app.get("/api/ages")
async def get_ages():
    return {
        "success": True,
        "data": EXACT_AGES
    }

@app.post("/api/quiz/generate", response_model=QuizQuestion)
async def generate_quiz(req: GenerateQuizRequest):
    cfg = (await get_config()).quiz
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="Mode đố vui đang tắt")
    try:
        question = await ai_service.generate_quiz(age=req.age)
        question.reward_correct = cfg.reward_correct
        question.reward_wrong = cfg.reward_wrong
        return question
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lỗi tạo câu hỏi: {str(e)}")

@app.post("/api/quiz/submit", response_model=SubmitAnswerResponse)
async def submit_answer(req: SubmitAnswerRequest):
    is_correct = (req.selected_option.strip().upper() == req.correct_answer.strip().upper())
    
    # Mức thưởng lấy từ cấu hình admin (mặc định 50k nếu đúng / 5k nếu sai)
    cfg = (await get_config()).quiz
    reward = cfg.reward_correct if is_correct else cfg.reward_wrong
    reward_text = f"{reward:,}".replace(",", ".") + "đ"
    
    if is_correct:
        title = "🎉 CHÚC MỪNG BẠN ĐÃ ĐÚNG! 🧧"
        msg = f"Xuất sắc! Bạn đã chọn đúng đáp án {req.correct_answer} và nhận được {reward_text} Lì Xì!"
    else:
        title = "🌸 TIẾC QUÁ, CHƯA CHÍNH XÁC! 🧧"
        msg = f"Đáp án đúng là {req.correct_answer}. Bạn nhận được {reward_text} An Ủi nhé!"

    return SubmitAnswerResponse(
        is_correct=is_correct,
        correct_answer=req.correct_answer,
        selected_option=req.selected_option,
        explanation=req.explanation or "",
        reward_amount=reward,
        message=msg,
        congratulation_title=title
    )

class TTSRequest(BaseModel):
    text: str

@app.post("/api/quiz/tts")
async def text_to_speech(req: TTSRequest):
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text is required")
    try:
        import io
        from gtts import gTTS
        from fastapi.responses import Response
        fp = io.BytesIO()
        tts = gTTS(text=text, lang="vi", slow=False)
        tts.write_to_fp(fp)
        fp.seek(0)
        return Response(content=fp.read(), media_type="audio/mpeg")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"TTS error: {str(e)}")

