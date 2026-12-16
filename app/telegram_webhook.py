"""
Telegram IQ bot - chế độ WEBHOOK (chạy trên Vercel).
State + bảng điểm lưu ở Redis.

Endpoints:
  POST /api/telegram/webhook        <- Telegram gọi vào
  POST /api/telegram/tick           <- tự gọi nội bộ để chạy vòng câu hỏi / sang câu tiếp theo
  GET  /api/telegram/set-webhook    <- đăng ký webhook với Telegram (gọi 1 lần)
"""
import asyncio
import html
import json
import os
import time
import uuid
from typing import Any, Dict, Optional

import httpx
from fastapi import APIRouter, Request, HTTPException

from telegram_iq_bot import (
    normalize, display_name, calc_points, QuestionGenerator,
    ROUND_SECONDS, GRACE_AFTER_CORRECT, NEXT_QUESTION_DELAY,
)

router = APIRouter()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip()
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
REDIS_URL = (os.getenv("UPSTASH_REDIS_REST_URL") or os.getenv("KV_REST_API_URL") or "").strip().rstrip("/")
REDIS_TOKEN = (os.getenv("UPSTASH_REDIS_REST_TOKEN") or os.getenv("KV_REST_API_TOKEN") or "").strip()
REDIS_TCP_URL = (os.getenv("QUIZZ_REDIS_URL") or os.getenv("REDIS_URL") or "").strip()
TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

gen = QuestionGenerator()


# ----------------------------- Redis -----------------------------
async def redis(*cmd):
    if REDIS_TCP_URL:
        import redis.asyncio as aioredis
        client = aioredis.from_url(REDIS_TCP_URL, decode_responses=True)
        try:
            res = await client.execute_command(*[str(x) for x in cmd])
        finally:
            await client.aclose()
        if isinstance(res, dict):  # HGETALL -> list phẳng giống REST
            res = [x for kv in res.items() for x in kv]
        return res
    if not REDIS_URL:
        raise RuntimeError("Thiếu QUIZZ_REDIS_URL / UPSTASH_REDIS_REST_URL / KV_REST_API_URL")
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.post(REDIS_URL, json=[str(x) for x in cmd],
                         headers={"Authorization": f"Bearer {REDIS_TOKEN}"})
        return r.json().get("result")


async def get_state(chat_id) -> Dict[str, Any]:
    raw = await redis("GET", f"iq:{chat_id}:state")
    return json.loads(raw) if raw else {"running": False, "history": []}


async def set_state(chat_id, state):
    await redis("SET", f"iq:{chat_id}:state", json.dumps(state, ensure_ascii=False))


async def scoreboard(chat_id, title="🏆 <b>BẢNG ĐIỂM</b>") -> str:
    scores = await redis("HGETALL", f"iq:{chat_id}:scores") or []
    names = await redis("HGETALL", f"iq:{chat_id}:names") or []
    s = dict(zip(scores[::2], scores[1::2]))
    n = dict(zip(names[::2], names[1::2]))
    if not s:
        return f"{title}\n(chưa có ai ghi điểm)"
    rows = sorted(s.items(), key=lambda x: -int(x[1]))
    medals = ["🥇", "🥈", "🥉"]
    lines = [f"{medals[i] if i < 3 else f'{i + 1}.'} {html.escape(n.get(uid, uid))}: <b>{sc}</b>"
             for i, (uid, sc) in enumerate(rows)]
    return title + "\n" + "\n".join(lines)


async def clear_scores(chat_id):
    await redis("DEL", f"iq:{chat_id}:scores", f"iq:{chat_id}:names")


# ----------------------------- Telegram -----------------------------
async def send(chat_id, text, thread_id=None) -> Dict[str, Any]:
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if thread_id:
        payload["message_thread_id"] = thread_id
    async with httpx.AsyncClient(timeout=10) as c:
        r = await c.post(f"{TG_API}/sendMessage", json=payload)
        return r.json()


async def get_bot_info() -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{TG_API}/getMe")
            return r.json().get("result") or {}
    except Exception:
        return {}


async def get_expected_players(chat_id: int, chat_type: str) -> int:
    """Lấy số lượng người chơi tối đa (chat riêng = 1, group = tổng thành viên trừ bot hiện tại)."""
    if chat_type == "private":
        return 1
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get(f"{TG_API}/getChatMemberCount", params={"chat_id": chat_id})
            data = r.json()
            if data.get("ok") and isinstance(data.get("result"), int):
                return max(1, data["result"] - 1)  # trừ chính con bot này ra
    except Exception:
        pass
    return 0


def base_url(request: Request) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    return f"https://{host}"


async def fire_tick(base: str, chat_id, loop_id, delay: int = 0):
    """Gọi /tick không chờ kết quả (vòng chơi chạy trong function riêng)."""
    try:
        async with httpx.AsyncClient(timeout=2.5) as c:
            await c.post(f"{base}/api/telegram/tick",
                         json={"chat_id": chat_id, "loop_id": loop_id, "delay": delay},
                         headers={"X-Secret": SECRET})
    except httpx.TimeoutException:
        pass


async def finalize_round(
    chat_id: int,
    round_id: str,
    reason_mode: str,  # "all_answered" | "timeout" | "grace"
    base: str,
) -> bool:
    """
    Chốt vòng chơi một cách atomic (dùng Redis SET NX EX để đảm bảo chỉ chốt đúng 1 lần,
    dù được gọi tức thì từ webhook hay từ bộ đếm giờ /tick).
    """
    lock_key = f"iq:{chat_id}:r:{round_id}:closed"
    locked = await redis("SET", lock_key, "1", "NX", "EX", 600)
    if not locked:
        return False

    st = await get_state(chat_id)
    rnd = st.get("round")
    if not rnd or rnd.get("id") != round_id:
        return False

    loop_id = st.get("loop_id")
    running = bool(st.get("running"))
    thread_id = st.get("thread_id")
    chat_type = st.get("chat_type", "group")
    custom_max = int(st.get("max_answers") or 0)

    # Xoá round hiện tại khỏi state
    st.pop("round", None)
    await set_state(chat_id, st)

    ans_key = f"iq:{chat_id}:r:{round_id}:answered"
    cor_key = f"iq:{chat_id}:r:{round_id}:correct"
    correct = await redis("LRANGE", cor_key, 0, -1) or []
    await redis("DEL", ans_key, cor_key)

    ans = html.escape(rnd.get("answer_display", ""))
    expl = html.escape(rnd.get("explanation", ""))
    board = await scoreboard(chat_id)

    if correct:
        names = "\n".join(f"✅ {html.escape(n)}" for n in correct)
        msg = f"🎉 <b>ĐÁP ÁN:</b> {ans}\n💡 {expl}\n\n<b>Trả lời đúng:</b>\n{names}\n\n{board}"
    elif reason_mode == "all_answered":
        if chat_type == "private":
            reason = "Chưa chính xác!"
        elif custom_max > 0:
            reason = f"Đã đủ {custom_max} người trả lời nhưng chưa ai đúng!"
        else:
            reason = "Tất cả thành viên đã trả lời nhưng chưa ai đúng!"
        msg = f"❌ <b>{reason}</b>\n\n✅ <b>ĐÁP ÁN:</b> {ans}\n💡 {expl}\n\n{board}"
    else:
        msg = f"⌛ <b>Hết giờ! Không ai trả lời đúng.</b>\n\n✅ <b>ĐÁP ÁN:</b> {ans}\n💡 {expl}\n\n{board}"

    await send(chat_id, msg, thread_id)

    if running and loop_id:
        await fire_tick(base, chat_id, loop_id, delay=NEXT_QUESTION_DELAY)
    return True


# ----------------------------- Vòng chơi -----------------------------
@router.post("/api/telegram/tick")
async def tick(request: Request):
    if SECRET and request.headers.get("X-Secret") != SECRET:
        raise HTTPException(403)
    body = await request.json()
    chat_id, loop_id = body["chat_id"], body["loop_id"]
    delay = int(body.get("delay") or 0)

    if delay > 0:
        await asyncio.sleep(delay)

    st = await get_state(chat_id)
    if not st.get("running") or st.get("loop_id") != loop_id:
        return {"ok": True, "skip": True}
    # Nếu vẫn đang có 1 round chưa đóng thì không tạo câu hỏi đè lên
    if st.get("round"):
        return {"ok": True, "skip": "round_active"}

    thread_id = st.get("thread_id")
    chat_type = st.get("chat_type", "group")
    auto_players = await get_expected_players(chat_id, chat_type)

    q = await gen.generate(st.get("history", []))
    round_id = uuid.uuid4().hex[:8]
    st = await get_state(chat_id)
    if not st.get("running") or st.get("loop_id") != loop_id or st.get("round"):
        return {"ok": True, "skip": True}

    custom_max = int(st.get("max_answers") or 0)
    st["history"] = (st.get("history", []) + [q["question"]])[-50:]
    st["count"] = st.get("count", 0) + 1
    st["auto_players"] = auto_players

    ans_key, cor_key = f"iq:{chat_id}:r:{round_id}:answered", f"iq:{chat_id}:r:{round_id}:correct"

    # Lưu round đầy đủ đáp án + giải thích để cả webhook lẫn tick đều chốt câu được ngay lập tức
    st["round"] = {
        "id": round_id,
        "accepted": sorted({normalize(a) for a in q["answers"]}),
        "answer_display": q["answers"][0],
        "explanation": q.get("explanation", ""),
        "started_at": time.time(),
    }
    await set_state(chat_id, st)

    max_note = f" • Chốt khi đủ <b>{custom_max}</b> người đoán" if custom_max > 0 else ""
    await send(chat_id, f"🧠 <b>CÂU HỎI IQ #{st['count']}</b>\n\n{html.escape(q['question'])}\n\n"
                        f"⏱ {ROUND_SECONDS} giây • Mỗi người chỉ được trả lời <b>1 lần</b>{max_note}!\n"
                        f"🎯 Điểm tốc độ: ≤10s (+4đ) • ≤20s (+3đ) • ≤40s (+2đ) • >40s (+1đ)", thread_id)

    started_at = time.time()
    cur_st = await get_state(chat_id)
    if cur_st.get("round") and cur_st["round"].get("id") == round_id:
        cur_st["round"]["started_at"] = started_at
        await set_state(cur_st_id := chat_id, cur_st)

    deadline = started_at + ROUND_SECONDS
    first_correct_at = None
    reason_mode = "timeout"

    while time.time() < deadline:
        await asyncio.sleep(1.0)
        # Nếu webhook đã chốt vòng này rồi thì thoát ngay
        if await redis("GET", f"iq:{chat_id}:r:{round_id}:closed"):
            return {"ok": True, "closed_by_webhook": True}

        cur = await get_state(chat_id)
        if not cur.get("running") or cur.get("loop_id") != loop_id:
            return {"ok": True, "stopped": True}
        if not cur.get("round") or cur["round"].get("id") != round_id:
            return {"ok": True, "round_changed": True}

        cur_max = int(cur.get("max_answers") or 0)
        limit = cur_max if cur_max > 0 else auto_players
        answered_count = int(await redis("SCARD", ans_key) or 0)
        if limit > 0 and answered_count >= limit:
            reason_mode = "all_answered"
            break

        if first_correct_at is None and int(await redis("LLEN", cor_key) or 0) > 0:
            first_correct_at = time.time()
        if first_correct_at and time.time() - first_correct_at >= GRACE_AFTER_CORRECT:
            reason_mode = "grace"
            break

    await finalize_round(chat_id, round_id, reason_mode, base_url(request))
    return {"ok": True}


# ----------------------------- Webhook -----------------------------
@router.post("/api/telegram/webhook")
async def webhook(request: Request):
    if SECRET and request.headers.get("X-Telegram-Bot-Api-Secret-Token") != SECRET:
        raise HTTPException(403)
    upd = await request.json()
    msg = upd.get("message") or {}
    text = (msg.get("text") or "").strip()
    user = msg.get("from") or {}
    if not text or user.get("is_bot"):
        return {"ok": True}
    chat = msg["chat"]
    chat_id = chat["id"]
    chat_type = chat.get("type", "group")
    thread_id = msg.get("message_thread_id") if msg.get("is_topic_message") else None

    if text.startswith("/"):
        cmd = text.split()[0].split("@")[0].lower()
        st = await get_state(chat_id)
        if cmd == "/start":
            if st.get("running"):
                await send(chat_id, "🎮 Trò chơi đang chạy rồi!", thread_id)
                return {"ok": True}
            # Kiểm tra quyền đọc tin nhắn thường trong group (Privacy Mode)
            privacy_warn = ""
            if chat_type != "private":
                me = await get_bot_info()
                if me and not me.get("can_read_all_group_messages", False):
                    privacy_warn = (
                        "\n\n⚠️ <b>CHÚ Ý QUAN TRỌNG:</b> Bot đang bật <b>Privacy Mode</b> nên Telegram "
                        "sẽ KHÔNG gửi tin nhắn trả lời thường (như <code>50</code>, <code>81</code>) cho bot!\n"
                        "👉 Cách mở: Cấp quyền <b>Admin</b> cho bot trong nhóm này, HOẶC vào @BotFather "
                        "→ <code>/setprivacy</code> → chọn bot → <b>Disable</b>."
                    )
            st.update(running=True, loop_id=uuid.uuid4().hex, thread_id=thread_id, chat_type=chat_type)
            st.pop("round", None)
            await set_state(chat_id, st)
            await send(chat_id, "🚀 <b>BẮT ĐẦU ĐỐ VUI IQ!</b>\nGõ đáp án trực tiếp vào chat "
                                "(không phân biệt hoa/thường, có dấu/không dấu)." + privacy_warn, thread_id)
            await fire_tick(base_url(request), chat_id, st["loop_id"])
        elif cmd == "/pause":
            st.update(running=False, loop_id=None)
            st.pop("round", None)
            await set_state(chat_id, st)
            await send(chat_id, "⏸ <b>Đã tạm dừng.</b> Bấm /start để chơi tiếp.\n\n" + await scoreboard(chat_id), thread_id)
        elif cmd == "/reset":
            await clear_scores(chat_id)
            await send(chat_id, "🔄 <b>Đã reset bảng điểm.</b>", thread_id)
        elif cmd == "/end":
            max_keep = st.get("max_answers")
            new_st = {"running": False, "history": []}
            if max_keep:
                new_st["max_answers"] = max_keep
            await set_state(chat_id, new_st)
            board = await scoreboard(chat_id, "🏁 <b>KẾT THÚC TRÒ CHƠI - BẢNG ĐIỂM CUỐI</b>")
            await clear_scores(chat_id)
            await send(chat_id, board + "\n\n🧹 Dữ liệu bảng điểm đã được xoá.", thread_id)
        elif cmd == "/score":
            await send(chat_id, await scoreboard(chat_id), thread_id)
        elif cmd == "/max":
            parts = text.split()
            if len(parts) < 2:
                cur_max = int(st.get("max_answers") or 0)
                status = f"<b>{cur_max}</b> người" if cur_max > 0 else "<b>Tự động</b> (theo số thành viên)"
                await send(chat_id, f"⚙️ Giới hạn trả lời hiện tại: {status}\n"
                                    f"👉 Đổi giới hạn: <code>/max 5</code> (hoặc <code>/max 0</code> để về tự động).", thread_id)
            elif parts[1].isdigit():
                val = int(parts[1])
                if val <= 0:
                    st.pop("max_answers", None)
                    await set_state(chat_id, st)
                    await send(chat_id, "⚙️ Đã đặt lại giới hạn trả lời về <b>Tự động</b> (theo sĩ số nhóm).", thread_id)
                else:
                    st["max_answers"] = val
                    await set_state(chat_id, st)
                    await send(chat_id, f"⚙️ Đã cài đặt: đủ <b>{val} người trả lời</b> sẽ chốt đáp án ngay!", thread_id)
                    # Nếu đang có câu hỏi active và số người đã trả lời >= max mới -> chốt luôn!
                    rnd = st.get("round")
                    if st.get("running") and rnd:
                        answered_count = int(await redis("SCARD", f"iq:{chat_id}:r:{rnd['id']}:answered") or 0)
                        if answered_count >= val:
                            await finalize_round(chat_id, rnd["id"], "all_answered", base_url(request))
            else:
                await send(chat_id, "⚠️ Cú pháp: <code>/max {số_người}</code> (ví dụ: <code>/max 5</code>, dùng <code>/max 0</code> để bỏ giới hạn).", thread_id)
        return {"ok": True}

    # ---- trả lời ----
    st = await get_state(chat_id)
    rnd = st.get("round")
    if not st.get("running") or not rnd:
        return {"ok": True}
    round_id = rnd["id"]
    ans_key = f"iq:{chat_id}:r:{round_id}:answered"
    cor_key = f"iq:{chat_id}:r:{round_id}:correct"

    uid = str(user["id"])
    if not await redis("SADD", ans_key, uid):
        return {"ok": True}  # đã trả lời rồi -> mỗi người 1 lần
    await redis("EXPIRE", ans_key, 600)

    is_correct = normalize(text) in rnd["accepted"]
    if is_correct:
        started_at = float(rnd.get("started_at") or time.time())
        elapsed = max(0.0, time.time() - started_at)
        pts = calc_points(elapsed)
        name = display_name(user)
        await redis("RPUSH", cor_key, f"{name} (+{pts}đ - {int(round(elapsed))}s)")
        await redis("EXPIRE", cor_key, 600)
        await redis("HINCRBY", f"iq:{chat_id}:scores", uid, pts)
        await redis("HSET", f"iq:{chat_id}:names", uid, name)

    # Kiểm tra chốt ngay lập tức tại webhook nếu đã đủ số người trả lời (hoặc GRACE=0 khi có người đúng)
    custom_max = int(st.get("max_answers") or 0)
    auto_players = int(st.get("auto_players") or (1 if chat_type == "private" else 0))
    limit = custom_max if custom_max > 0 else auto_players
    answered_count = int(await redis("SCARD", ans_key) or 0)

    if limit > 0 and answered_count >= limit:
        await finalize_round(chat_id, round_id, "all_answered", base_url(request))
    elif is_correct and GRACE_AFTER_CORRECT <= 0:
        await finalize_round(chat_id, round_id, "grace", base_url(request))

    return {"ok": True}


@router.get("/api/telegram/set-webhook")
async def set_webhook(request: Request, secret: str = ""):
    if SECRET and secret != SECRET:
        raise HTTPException(403, "Sai secret")
    url = f"{base_url(request)}/api/telegram/webhook"
    async with httpx.AsyncClient(timeout=10) as c:
        payload = {"url": url, "allowed_updates": ["message"], "drop_pending_updates": True}
        if SECRET:
            payload["secret_token"] = SECRET
        r1 = await c.post(f"{TG_API}/setWebhook", json=payload)
        me = await c.get(f"{TG_API}/getMe")
        await c.post(f"{TG_API}/setMyCommands", json={"commands": [
            {"command": "start", "description": "Bắt đầu trò chơi"},
            {"command": "pause", "description": "Tạm dừng"},
            {"command": "max", "description": "Giới hạn số người trả lời (/max 5)"},
            {"command": "score", "description": "Xem bảng điểm"},
            {"command": "reset", "description": "Reset bảng điểm"},
            {"command": "end", "description": "Kết thúc & show bảng điểm"},
        ]})
    me_info = (me.json() or {}).get("result") or {}
    return {
        "webhook_url": url,
        "can_read_all_group_messages": me_info.get("can_read_all_group_messages"),
        "bot_username": me_info.get("username"),
        "telegram": r1.json(),
    }
