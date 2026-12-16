"""
Telegram IQ Quiz Bot - AI Được Lì Xì
Chạy:  venv/bin/python telegram_iq_bot.py

Lệnh trong group:
  /start  - bắt đầu (hoặc tiếp tục) trò chơi
  /pause  - tạm dừng (giữ bảng điểm)
  /reset  - reset bảng điểm
  /end    - kết thúc, show bảng điểm và xoá dữ liệu điểm
  /score  - xem bảng điểm hiện tại
"""
import asyncio
import html
import json
import logging
import os
import random
import re
import time
import unicodedata
from pathlib import Path
from typing import Dict, Any, Optional, List

import httpx
from dotenv import load_dotenv
from groq import Groq

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
GROQ_KEYS = [k for k in (os.getenv("GROQ_API_KEY_CHAT_BOT", "").strip(), os.getenv("GROQ_API_KEY", "").strip()) if k]
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip()
ROUND_SECONDS = int(os.getenv("IQ_ROUND_SECONDS", "60"))
GRACE_AFTER_CORRECT = int(os.getenv("IQ_GRACE_AFTER_CORRECT", "10"))  # chờ thêm sau người đúng đầu tiên
NEXT_QUESTION_DELAY = int(os.getenv("IQ_NEXT_DELAY", "5"))
SCORES_FILE = BASE_DIR / "telegram_scores.json"

API = f"https://api.telegram.org/bot{BOT_TOKEN}"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("iq_bot")

FALLBACK = [
    {"question": "Số tiếp theo của dãy: 2, 4, 8, 16, ... ?", "answers": ["32", "ba mươi hai"],
     "explanation": "Mỗi số gấp đôi số trước: 16 × 2 = 32."},
    {"question": "Thủ đô của Việt Nam là gì?", "answers": ["Hà Nội", "Ha Noi", "Hanoi"],
     "explanation": "Hà Nội là thủ đô của Việt Nam."},
    {"question": "Bố của Nam có 3 người con: Tý, Sửu và ... ?", "answers": ["Nam"],
     "explanation": "Đề bài nói 'Bố của Nam' nên người con thứ ba chính là Nam."},
    {"question": "Một tuần có bao nhiêu giờ?", "answers": ["168"],
     "explanation": "7 ngày × 24 giờ = 168 giờ."},
    {"question": "Số tiếp theo: 1, 1, 2, 3, 5, 8, ... ?", "answers": ["13", "mười ba"],
     "explanation": "Dãy Fibonacci: 5 + 8 = 13."},
]

TOPICS = [
    "dãy số logic", "toán đố tính nhẩm", "câu đố mẹo chữ nghĩa tiếng Việt", "suy luận quan hệ gia đình",
    "địa lý thế giới (thủ đô, quốc gia)", "con vật", "đồng hồ & thời gian", "hình học đơn giản (đếm cạnh, góc)",
    "câu đố dân gian Việt Nam", "logic suy luận ngắn", "khoa học phổ thông", "lịch sử Việt Nam (tên nhân vật)",
]


# ----------------------------- helpers -----------------------------
def normalize(text: str) -> str:
    """Chữ hoa/thường, có dấu/không dấu, dấu câu đều coi như nhau."""
    text = (text or "").strip().lower().replace("đ", "d")
    text = unicodedata.normalize("NFD", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def display_name(user: Dict[str, Any]) -> str:
    name = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
    if user.get("username"):
        name = f"{name} (@{user['username']})" if name else f"@{user['username']}"
    return name or str(user.get("id"))


def calc_points(elapsed: float) -> int:
    """Tính điểm theo thời gian trả lời (giây):
    <= 10s: +4đ | 11-20s: +3đ | 21-40s: +2đ | >= 41s: +1đ
    """
    if elapsed <= 10:
        return 4
    if elapsed <= 20:
        return 3
    if elapsed <= 40:
        return 2
    return 1


def load_scores() -> Dict[str, Dict[str, Dict[str, Any]]]:
    try:
        return json.loads(SCORES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_scores(data):
    SCORES_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ----------------------------- AI -----------------------------
DOUBT_PATTERNS = re.compile(
    r"\b(chờ đã|khoan đã|à không|lỗi dịch|nhầm|sửa lại|wait|actually|đính chính)\b",
    re.IGNORECASE,
)


class QuestionGenerator:
    def __init__(self):
        self.clients = [Groq(api_key=k) for k in GROQ_KEYS]

    def _prompt(self, topic: str, history: List[str]) -> str:
        avoid = "\n".join(f"- {q}" for q in history[-30:]) or "(chưa có)"
        return f"""Tạo 1 câu hỏi IQ / đố vui bằng tiếng Việt, chủ đề: {topic}.

YÊU CẦU NGHIÊM NGẶT:
1. Giải nháp từng bước trong trường "reasoning" TRƯỚC để tìm ra kết quả chắc chắn 100%, không mâu thuẫn.
2. Đáp án cuối cùng ("answers") PHẢI khớp tuyệt đối với kết quả cuối cùng trong "reasoning" và "explanation".
3. Đáp án NGẮN, DUY NHẤT, CHÍNH XÁC: một con số, một tên riêng, hoặc 1-3 từ. KHÔNG làm câu trắc nghiệm.
4. "answers" liệt kê các biến thể hợp lệ của CÙNG MỘT ĐÁP ÁN ĐÚNG (ví dụ: ["Thứ Tư", "Thứ 4", "Thu 4"], hoặc ["32", "ba mươi hai"]). Phần tử đầu tiên là cách viết đẹp chuẩn nhất để hiển thị.
5. "explanation": 1-2 câu giải thích sạch sẽ, mạch lạc, khẳng định rõ đáp án đúng. TUYỆT ĐỐI KHÔNG chứa nháp suy nghĩ kiểu "Chờ đã...", "Khoan...", "Lỗi dịch...".
6. Độ khó vừa phải, giải được trong 60 giây. KHÔNG lặp lại các câu sau:
{avoid}

Trả về JSON đúng thứ tự các trường sau:
{{
  "question": "...",
  "reasoning": "nháp kiểm tra logic từng bước để chốt đáp án đúng duy nhất",
  "explanation": "lời giải thích ngắn gọn, rõ ràng hiển thị cho người chơi (phải nhắc tới đáp án đúng)",
  "answers": ["Đáp án chuẩn", "biến thể 2", "..."]
}}"""

    @staticmethod
    def _is_consistent(data: Dict[str, Any]) -> bool:
        """Kiểm tra đáp án và lời giải thích có khớp nhau và không bị lọt văn phong tự sửa lưng."""
        explanation = str(data.get("explanation") or "").strip()
        answers = data.get("answers") or []
        if not explanation or not answers:
            return False
        if DOUBT_PATTERNS.search(explanation):
            return False
        norm_expl = f" {normalize(explanation)} "
        norm_answers = [normalize(a) for a in answers if normalize(a)]
        if not norm_answers:
            return False
        # Ít nhất một biến thể của đáp án phải xuất hiện trong lời giải thích
        return any(f" {na} " in norm_expl for na in norm_answers)

    def _verify_and_fix(self, client: Groq, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Dùng bước kiểm định nhanh ở temperature=0 nếu câu hỏi có dấu hiệu lệch đáp án / giải thích."""
        check_prompt = f"""Kiểm tra và sửa lại câu hỏi đố vui sau cho ĐÚNG LOGIC 100% và ĐỒNG NHẤT giữa đáp án với lời giải thích:
Câu hỏi: {data.get("question")}
Đáp án hiện tại: {data.get("answers")}
Giải thích hiện tại: {data.get("explanation")}

Yêu cầu:
- Tự giải lại câu hỏi thật kỹ.
- Đảm bảo "answers[0]" là đáp án đúng chính xác với câu hỏi, và "explanation" giải thích sạch sẽ (1-2 câu, không có từ 'Chờ đã', 'Lỗi dịch', 'Nhầm'...), trong "explanation" có nêu rõ đáp án đúng đó.
- "answers" chứa các cách gõ tương đương của đáp án đúng đó (chữ/số/không dấu).
Trả về JSON: {{"question": "...", "explanation": "...", "answers": ["...", "..."]}}"""
        try:
            res = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[
                    {"role": "system", "content": "Bạn là giám khảo thẩm định đề thi toán & IQ nghiêm ngặt. Chỉ trả về JSON."},
                    {"role": "user", "content": check_prompt},
                ],
                temperature=0.1,
                response_format={"type": "json_object"},
            )
            raw = res.choices[0].message.content or ""
            raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S)
            m = re.search(r"\{.*\}", raw, re.S)
            fixed = json.loads(m.group(0)) if m else None
            if fixed and fixed.get("question") and fixed.get("answers") and fixed.get("explanation"):
                ans_list = fixed["answers"] if isinstance(fixed["answers"], list) else [fixed["answers"]]
                fixed["answers"] = [str(a).strip() for a in ans_list if str(a).strip()]
                if fixed["answers"] and self._is_consistent(fixed):
                    return fixed
        except Exception as e:
            log.warning("Verify Groq lỗi: %s", e)
        return None

    def _call(self, prompt: str) -> Optional[Dict[str, Any]]:
        for client in self.clients:
            for _attempt in range(2):
                try:
                    res = client.chat.completions.create(
                        model=GROQ_MODEL,
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    "Bạn là chuyên gia ra đề IQ chính xác tuyệt đối. "
                                    "Luôn tính nháp trong 'reasoning' trước rồi mới chốt 'explanation' và 'answers' khớp nhau 100%. "
                                    "Chỉ trả về JSON hợp lệ."
                                ),
                            },
                            {"role": "user", "content": prompt},
                        ],
                        temperature=0.4,
                        response_format={"type": "json_object"},
                    )
                    raw = res.choices[0].message.content or ""
                    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S)
                    m = re.search(r"\{.*\}", raw, re.S)
                    data = json.loads(m.group(0)) if m else None
                    if data and data.get("question") and data.get("answers"):
                        answers = data["answers"] if isinstance(data["answers"], list) else [data["answers"]]
                        data["answers"] = [str(a).strip() for a in answers if str(a).strip()]
                        data.setdefault("explanation", "")
                        if not data["answers"]:
                            continue
                        if self._is_consistent(data):
                            return data
                        # Nếu lời giải thích mâu thuẫn với đáp án -> cho AI thẩm định & sửa lại ở temp=0.1
                        log.info("Phát hiện đáp án & giải thích lệch nhau, đang tự thẩm định lại...")
                        fixed = self._verify_and_fix(client, data)
                        if fixed:
                            return fixed
                except Exception as e:
                    log.warning("Groq lỗi: %s", e)
                    break
        return None

    async def generate(self, history: List[str]) -> Dict[str, Any]:
        data = None
        if self.clients:
            data = await asyncio.to_thread(self._call, self._prompt(random.choice(TOPICS), history))
        if not data:
            pool = [q for q in FALLBACK if q["question"] not in history] or FALLBACK
            data = dict(random.choice(pool))
        return data


# ----------------------------- Game -----------------------------
class ChatGame:
    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.chat_type = "group"
        self.expected_players = 0
        self.max_answers = 0
        self.running = False
        self.task: Optional[asyncio.Task] = None
        self.question: Optional[Dict[str, Any]] = None
        self.round_started_at: float = 0.0
        self.accepted: set = set()
        self.answered: set = set()       # user đã trả lời câu hiện tại (1 lần / người)
        self.correct: List[str] = []     # danh sách hiển thị người đúng kèm điểm & giây
        self.first_correct = asyncio.Event()
        self.all_answered = asyncio.Event()
        self.history: List[str] = []


class IQBot:
    def __init__(self):
        self.http = httpx.AsyncClient(timeout=70)
        self.gen = QuestionGenerator()
        self.games: Dict[int, ChatGame] = {}
        self.scores = load_scores()  # {chat_id: {user_id: {"name", "score"}}}

    async def send(self, chat_id: int, text: str, thread_id: Optional[int] = None):
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if thread_id:
            payload["message_thread_id"] = thread_id
        try:
            await self.http.post(f"{API}/sendMessage", json=payload)
        except Exception as e:
            log.error("sendMessage lỗi: %s", e)

    async def get_expected_players(self, chat_id: int, chat_type: str) -> int:
        if chat_type == "private":
            return 1
        try:
            r = await self.http.get(f"{API}/getChatMemberCount", params={"chat_id": chat_id})
            data = r.json()
            if data.get("ok") and isinstance(data.get("result"), int):
                return max(1, data["result"] - 1)
        except Exception:
            pass
        return 0

    def game(self, chat_id: int) -> ChatGame:
        if chat_id not in self.games:
            self.games[chat_id] = ChatGame(chat_id)
        return self.games[chat_id]

    def scoreboard(self, chat_id: int, title="🏆 <b>BẢNG ĐIỂM</b>") -> str:
        board = self.scores.get(str(chat_id), {})
        if not board:
            return f"{title}\n(chưa có ai ghi điểm)"
        rows = sorted(board.values(), key=lambda x: -x["score"])
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'{i + 1}.'} {html.escape(r['name'])}: <b>{r['score']}</b>"
                 for i, r in enumerate(rows)]
        return title + "\n" + "\n".join(lines)

    # ---------- game loop ----------
    async def run_game(self, g: ChatGame, thread_id):
        try:
            while g.running:
                q = await self.gen.generate(g.history)
                if not g.running:
                    break
                auto_players = await self.get_expected_players(g.chat_id, g.chat_type)
                g.expected_players = g.max_answers if g.max_answers > 0 else auto_players
                g.question = q
                g.accepted = {normalize(a) for a in q["answers"]}
                g.answered, g.correct = set(), []
                g.first_correct = asyncio.Event()
                g.all_answered = asyncio.Event()
                g.history.append(q["question"])
                max_note = f" • Tối đa <b>{g.max_answers}</b> lượt trả lời" if g.max_answers > 0 else ""
                await self.send(g.chat_id,
                                f"🧠 <b>CÂU HỎI IQ #{len(g.history)}</b>\n\n{html.escape(q['question'])}\n\n"
                                f"⏱ {ROUND_SECONDS} giây • Mỗi người chỉ được trả lời <b>1 lần</b>{max_note}!\n"
                                f"🎯 Điểm tốc độ: ≤10s (+4đ) • ≤20s (+3đ) • ≤40s (+2đ) • >40s (+1đ)", thread_id)
                g.round_started_at = time.time()

                loop = asyncio.get_running_loop()
                deadline = loop.time() + ROUND_SECONDS
                t_first = asyncio.create_task(g.first_correct.wait())
                t_all = asyncio.create_task(g.all_answered.wait())
                try:
                    done, _ = await asyncio.wait({t_first, t_all}, timeout=ROUND_SECONDS, return_when=asyncio.FIRST_COMPLETED)
                    if t_first in done and not g.all_answered.is_set():
                        # có người đúng và vẫn còn người chưa trả lời -> chờ thêm thời gian ân hạn hoặc đến khi tất cả trả lời
                        grace = max(0, min(GRACE_AFTER_CORRECT, deadline - loop.time()))
                        if grace > 0:
                            await asyncio.wait({t_all}, timeout=grace)
                finally:
                    t_first.cancel()
                    t_all.cancel()

                q, correct, everyone_done = g.question, list(g.correct), g.all_answered.is_set()
                g.question = None
                if not g.running and not correct:
                    break
                ans = html.escape(q["answers"][0])
                expl = html.escape(q.get("explanation", ""))
                board = self.scoreboard(g.chat_id)
                if correct:
                    names = "\n".join(f"✅ {html.escape(n)}" for n in correct)
                    msg = f"🎉 <b>ĐÁP ÁN:</b> {ans}\n💡 {expl}\n\n<b>Trả lời đúng:</b>\n{names}\n\n{board}"
                elif everyone_done:
                    if g.chat_type == "private":
                        reason = "Chưa chính xác!"
                    elif g.max_answers > 0:
                        reason = f"Đã đủ {g.max_answers} người trả lời nhưng chưa ai đúng!"
                    else:
                        reason = "Tất cả thành viên đã trả lời nhưng chưa ai đúng!"
                    msg = f"❌ <b>{reason}</b>\n\n✅ <b>ĐÁP ÁN:</b> {ans}\n💡 {expl}\n\n{board}"
                else:
                    msg = f"⌛ <b>Hết giờ! Không ai trả lời đúng.</b>\n\n✅ <b>ĐÁP ÁN:</b> {ans}\n💡 {expl}\n\n{board}"
                await self.send(g.chat_id, msg, thread_id)
                if g.running:
                    await asyncio.sleep(NEXT_QUESTION_DELAY)
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.exception("Game loop lỗi: %s", e)
            g.running = False

    def stop_game(self, g: ChatGame):
        g.running = False
        g.question = None
        if g.task and not g.task.done():
            g.task.cancel()
        g.task = None

    # ---------- handlers ----------
    async def handle(self, msg: Dict[str, Any]):
        text = (msg.get("text") or "").strip()
        user = msg.get("from") or {}
        if not text or user.get("is_bot"):
            return
        chat = msg["chat"]
        chat_id = chat["id"]
        thread_id = msg.get("message_thread_id") if msg.get("is_topic_message") else None
        g = self.game(chat_id)
        g.chat_type = chat.get("type", "group")

        if text.startswith("/"):
            cmd = text.split()[0].split("@")[0].lower()
            if cmd == "/start":
                if g.running:
                    return await self.send(chat_id, "🎮 Trò chơi đang chạy rồi!", thread_id)
                g.running = True
                await self.send(chat_id, "🚀 <b>BẮT ĐẦU ĐỐ VUI IQ!</b>\nGõ đáp án trực tiếp vào chat "
                                         "(không phân biệt hoa/thường, có dấu/không dấu).", thread_id)
                g.task = asyncio.create_task(self.run_game(g, thread_id))
            elif cmd == "/pause":
                self.stop_game(g)
                await self.send(chat_id, "⏸ <b>Đã tạm dừng.</b> Bấm /start để chơi tiếp.\n\n"
                                + self.scoreboard(chat_id), thread_id)
            elif cmd == "/reset":
                self.scores.pop(str(chat_id), None)
                save_scores(self.scores)
                await self.send(chat_id, "🔄 <b>Đã reset bảng điểm.</b>", thread_id)
            elif cmd == "/end":
                self.stop_game(g)
                board = self.scoreboard(chat_id, "🏁 <b>KẾT THÚC TRÒ CHƠI - BẢNG ĐIỂM CUỐI</b>")
                self.scores.pop(str(chat_id), None)
                save_scores(self.scores)
                g.history.clear()
                await self.send(chat_id, board + "\n\n🧹 Dữ liệu bảng điểm đã được xoá.", thread_id)
            elif cmd == "/score":
                await self.send(chat_id, self.scoreboard(chat_id), thread_id)
            elif cmd == "/max":
                parts = text.split()
                if len(parts) < 2:
                    status = f"<b>{g.max_answers}</b> người" if g.max_answers > 0 else "<b>Tự động</b> (theo số thành viên)"
                    await self.send(chat_id, f"⚙️ Giới hạn trả lời hiện tại: {status}\n"
                                             f"👉 Đổi giới hạn: <code>/max 5</code> (hoặc <code>/max 0</code> để về tự động).", thread_id)
                elif parts[1].isdigit():
                    val = int(parts[1])
                    g.max_answers = max(0, val)
                    if g.question:
                        auto_p = await self.get_expected_players(chat_id, g.chat_type)
                        g.expected_players = g.max_answers if g.max_answers > 0 else auto_p
                        if g.expected_players > 0 and len(g.answered) >= g.expected_players:
                            g.all_answered.set()
                    if g.max_answers == 0:
                        await self.send(chat_id, "⚙️ Đã đặt lại giới hạn trả lời về <b>Tự động</b> (theo sĩ số nhóm).", thread_id)
                    else:
                        await self.send(chat_id, f"⚙️ Đã cài đặt: đủ <b>{g.max_answers} người trả lời</b> sẽ chốt đáp án ngay!", thread_id)
                else:
                    await self.send(chat_id, "⚠️ Cú pháp: <code>/max {số_người}</code> (ví dụ: <code>/max 5</code>, dùng <code>/max 0</code> để bỏ giới hạn).", thread_id)
            return

        # ---- trả lời ----
        if not g.running or not g.question:
            return
        uid = str(user["id"])
        if uid in g.answered:
            return  # mỗi người chỉ 1 lần
        g.answered.add(uid)
        if normalize(text) in g.accepted:
            elapsed = max(0.0, time.time() - (g.round_started_at or time.time()))
            pts = calc_points(elapsed)
            name = display_name(user)
            g.correct.append(f"{name} (+{pts}đ - {int(round(elapsed))}s)")
            board = self.scores.setdefault(str(chat_id), {})
            entry = board.setdefault(uid, {"name": name, "score": 0})
            entry["name"], entry["score"] = name, entry["score"] + pts
            save_scores(self.scores)
            g.first_correct.set()
        if g.expected_players > 0 and len(g.answered) >= g.expected_players:
            g.all_answered.set()

    async def poll(self):
        if not BOT_TOKEN:
            raise SystemExit("❌ Thiếu TELEGRAM_BOT_TOKEN trong .env")
        await self.http.post(f"{API}/deleteWebhook")
        await self.http.post(f"{API}/setMyCommands", json={"commands": [
            {"command": "start", "description": "Bắt đầu trò chơi"},
            {"command": "pause", "description": "Tạm dừng"},
            {"command": "max", "description": "Giới hạn số người trả lời (/max 5)"},
            {"command": "score", "description": "Xem bảng điểm"},
            {"command": "reset", "description": "Reset bảng điểm"},
            {"command": "end", "description": "Kết thúc & show bảng điểm"},
        ]})
        log.info("🤖 IQ bot đang chạy (model=%s)...", GROQ_MODEL)
        offset = 0
        while True:
            try:
                r = await self.http.get(f"{API}/getUpdates",
                                        params={"offset": offset, "timeout": 50, "allowed_updates": '["message"]'})
                for upd in r.json().get("result", []):
                    offset = upd["update_id"] + 1
                    if "message" in upd:
                        asyncio.create_task(self.handle(upd["message"]))
            except Exception as e:
                log.warning("Polling lỗi: %s", e)
                await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(IQBot().poll())
