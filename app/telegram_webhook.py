"""
Telegram IQ bot - chế độ WEBHOOK (chạy trên Vercel).
State + bảng điểm lưu ở Redis.

Hỗ trợ 2 dạng câu hỏi (mặc định: mix = xen kẽ tự động, hoặc chọn bằng /mode):
  - input  : Gõ câu trả lời ngắn trực tiếp vào chat
  - choice : Trắc nghiệm A / B / C / D bấm Inline Button ngay trên Telegram

Endpoints:
  POST /api/telegram/webhook        <- Telegram gọi vào (message + callback_query)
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
    build_mc_keyboard, format_question_message,
    VALID_MODES, MODE_LABELS,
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


# ----------------------------- Redis (Connection Pool + HTTP Client dùng chung) -----------------------------
_tcp_redis_clients: Dict[int, Any] = {}
_http_clients: Dict[int, httpx.AsyncClient] = {}


def _get_http_client() -> httpx.AsyncClient:
    loop_id = id(asyncio.get_running_loop())
    client = _http_clients.get(loop_id)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(timeout=10.0)
        _http_clients[loop_id] = client
    return client


def _get_tcp_redis():
    import redis.asyncio as aioredis
    loop_id = id(asyncio.get_running_loop())
    client = _tcp_redis_clients.get(loop_id)
    if client is None:
        client = aioredis.from_url(
            REDIS_TCP_URL,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=5,
            health_check_interval=30,
        )
        _tcp_redis_clients[loop_id] = client
    return client


async def redis(*cmd):
    if REDIS_TCP_URL:
        client = _get_tcp_redis()
        res = await client.execute_command(*[str(x) for x in cmd])
        if isinstance(res, dict):  # HGETALL -> list phẳng giống REST
            res = [x for kv in res.items() for x in kv]
        return res
    if not REDIS_URL:
        raise RuntimeError("Thiếu QUIZZ_REDIS_URL / UPSTASH_REDIS_REST_URL / KV_REST_API_URL")
    c = _get_http_client()
    r = await c.post(REDIS_URL, json=[str(x) for x in cmd],
                     headers={"Authorization": f"Bearer {REDIS_TOKEN}"})
    return r.json().get("result")


async def get_state(chat_id) -> Dict[str, Any]:
    raw = await redis("GET", f"iq:{chat_id}:state")
    return json.loads(raw) if raw else {"running": False, "history": [], "mode": "mix"}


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
async def send(
    chat_id,
    text: str,
    thread_id=None,
    reply_markup: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if thread_id:
        payload["message_thread_id"] = thread_id
    if reply_markup:
        payload["reply_markup"] = reply_markup
    r = await _get_http_client().post(f"{TG_API}/sendMessage", json=payload)
    return r.json()


async def clear_buttons(chat_id, message_id: Optional[int]):
    """Gỡ nút bấm A/B/C/D trên tin nhắn câu hỏi sau khi vòng chơi đã đóng."""
    if not message_id:
        return
    try:
        await _get_http_client().post(
            f"{TG_API}/editMessageReplyMarkup",
            json={"chat_id": chat_id, "message_id": message_id, "reply_markup": {"inline_keyboard": []}},
        )
    except Exception:
        pass


async def edit_message_text(
    chat_id,
    message_id: Optional[int],
    text: str,
    reply_markup: Optional[Dict[str, Any]] = None,
):
    if not message_id:
        return
    payload: Dict[str, Any] = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup
    try:
        await _get_http_client().post(f"{TG_API}/editMessageText", json=payload)
    except Exception:
        pass


async def answer_callback(callback_id: str, text: str, alert: bool = False):
    try:
        await _get_http_client().post(
            f"{TG_API}/answerCallbackQuery",
            json={"callback_query_id": callback_id, "text": text, "show_alert": alert},
        )
    except Exception:
        pass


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
    msg_id = rnd.get("message_id")
    q_type = rnd.get("q_type", "input")

    # Xoá round hiện tại khỏi state
    st.pop("round", None)
    await set_state(chat_id, st)

    if q_type == "choice" and msg_id:
        await clear_buttons(chat_id, msg_id)

    ans_key = f"iq:{chat_id}:r:{round_id}:answered"
    cor_key = f"iq:{chat_id}:r:{round_id}:correct"
    voted_key = f"iq:{chat_id}:r:{round_id}:voted_names"
    user_pick_key = f"iq:{chat_id}:r:{round_id}:pick_by_uid"
    correct = await redis("LRANGE", cor_key, 0, -1) or []
    await redis("DEL", ans_key, cor_key, voted_key, user_pick_key)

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


async def process_player_answer(
    chat_id: int,
    chat_type: str,
    st: Dict[str, Any],
    rnd: Dict[str, Any],
    user: Dict[str, Any],
    raw_answer: str,
    base: str,
) -> Optional[bool]:
    """
    Ghi nhận câu trả lời (từ gõ chữ hoặc bấm nút A/B/C/D).
    Trả về:
      - None : người chơi này đã trả lời câu hiện tại rồi (mỗi người chỉ 1 lần)
      - True : trả lời ĐÚNG
      - False: trả lời SAI
    """
    round_id = rnd["id"]
    ans_key = f"iq:{chat_id}:r:{round_id}:answered"
    cor_key = f"iq:{chat_id}:r:{round_id}:correct"
    voted_key = f"iq:{chat_id}:r:{round_id}:voted_names"

    uid = str(user["id"])
    if not await redis("SADD", ans_key, uid):
        return None
    await redis("EXPIRE", ans_key, 600)

    name = display_name(user)
    is_correct = normalize(raw_answer) in rnd["accepted"]
    await redis("RPUSH", voted_key, name)
    await redis("EXPIRE", voted_key, 600)

    if is_correct:
        started_at = float(rnd.get("started_at") or time.time())
        elapsed = max(0.0, time.time() - started_at)
        pts = calc_points(elapsed)
        await redis("RPUSH", cor_key, f"{name} (+{pts}đ - {int(round(elapsed))}s)")
        await redis("EXPIRE", cor_key, 600)
        await redis("HINCRBY", f"iq:{chat_id}:scores", uid, pts)
        await redis("HSET", f"iq:{chat_id}:names", uid, name)

    custom_max = int(st.get("max_answers") or 0)
    auto_players = int(st.get("auto_players") or (1 if chat_type == "private" else 0))
    limit = custom_max if custom_max > 0 else auto_players
    answered_count = int(await redis("SCARD", ans_key) or 0)

    if limit > 0 and answered_count >= limit:
        await finalize_round(chat_id, round_id, "all_answered", base)
    elif is_correct and GRACE_AFTER_CORRECT <= 0:
        await finalize_round(chat_id, round_id, "grace", base)
    elif rnd.get("q_type") == "choice" and rnd.get("message_id") and rnd.get("base_text"):
        # Vòng chưa chốt -> cập nhật dòng trạng thái ai đã chọn trên tin nhắn câu hỏi (giấu đáp án để không lộ bài)
        voted_names = await redis("LRANGE", voted_key, 0, -1) or []
        if voted_names:
            voted_line = f"\n\n🗳 <b>Đã chọn ({len(voted_names)}):</b> " + ", ".join(html.escape(x) for x in voted_names)
            kb = build_mc_keyboard(round_id, rnd.get("options") or [])
            await edit_message_text(chat_id, rnd["message_id"], rnd["base_text"] + voted_line, reply_markup=kb)

    return is_correct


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
    if st.get("round"):
        return {"ok": True, "skip": "round_active"}

    thread_id = st.get("thread_id")
    chat_type = st.get("chat_type", "group")
    mode = st.get("mode") if st.get("mode") in VALID_MODES else "mix"
    auto_players = await get_expected_players(chat_id, chat_type)

    q = await gen.generate(st.get("history", []), mode=mode)
    round_id = uuid.uuid4().hex[:8]
    st = await get_state(chat_id)
    if not st.get("running") or st.get("loop_id") != loop_id or st.get("round"):
        return {"ok": True, "skip": True}

    custom_max = int(st.get("max_answers") or 0)
    st["history"] = (st.get("history", []) + [q["question"]])[-50:]
    st["count"] = st.get("count", 0) + 1
    st["auto_players"] = auto_players

    ans_key, cor_key = f"iq:{chat_id}:r:{round_id}:answered", f"iq:{chat_id}:r:{round_id}:correct"
    q_type = q.get("q_type", "input")

    kb = build_mc_keyboard(round_id, q["options"]) if q_type == "choice" else None
    msg_text = format_question_message(st["count"], q, ROUND_SECONDS, custom_max)

    st["round"] = {
        "id": round_id,
        "q_type": q_type,
        "options": q.get("options") or [],
        "base_text": msg_text,
        "accepted": sorted({normalize(a) for a in q["answers"] if normalize(a)}),
        "answer_display": q.get("answer_display") or q["answers"][0],
        "explanation": q.get("explanation", ""),
        "started_at": time.time(),
        "message_id": None,
    }
    await set_state(chat_id, st)

    sent = await send(chat_id, msg_text, thread_id, reply_markup=kb)
    sent_msg_id = ((sent or {}).get("result") or {}).get("message_id")

    started_at = time.time()
    cur_st = await get_state(chat_id)
    if cur_st.get("round") and cur_st["round"].get("id") == round_id:
        cur_st["round"]["started_at"] = started_at
        cur_st["round"]["message_id"] = sent_msg_id
        await set_state(chat_id, cur_st)

    deadline = started_at + ROUND_SECONDS
    first_correct_at = None
    reason_mode = "timeout"

    while time.time() < deadline:
        await asyncio.sleep(1.0)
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

    # ---------- 1. Xử lý bấm nút A / B / C / D (callback_query) ----------
    if "callback_query" in upd:
        cb = upd["callback_query"] or {}
        cb_id = cb.get("id", "")
        data = cb.get("data") or ""
        user = cb.get("from") or {}
        cb_msg = cb.get("message") or {}
        if user.get("is_bot") or not cb_msg:
            if cb_id:
                await answer_callback(cb_id, "")
            return {"ok": True}
        if not data.startswith("iq:"):
            await answer_callback(cb_id, "")
            return {"ok": True}
        parts = data.split(":")
        if len(parts) != 3:
            await answer_callback(cb_id, "")
            return {"ok": True}
        _, clicked_round_id, choice_key = parts
        chat = cb_msg["chat"]
        chat_id = chat["id"]
        chat_type = chat.get("type", "group")
        uid = str(user["id"])
        user_pick_key = f"iq:{chat_id}:r:{clicked_round_id}:pick_by_uid"

        # Lấy song song state và lựa chọn trước đó trong 1 lượt để phản hồi < 300ms (tắt ngay Loading...)
        st, prev_pick = await asyncio.gather(
            get_state(chat_id),
            redis("HGET", user_pick_key, uid),
        )
        rnd = st.get("round")
        if not st.get("running") or not rnd or rnd.get("id") != clicked_round_id:
            await answer_callback(cb_id, "⌛ Câu hỏi này đã kết thúc rồi!", alert=True)
            return {"ok": True}

        opts_map = {o["key"].upper(): o["text"] for o in (rnd.get("options") or [])}
        full_label = f"{choice_key}. {opts_map[choice_key]}" if choice_key in opts_map else choice_key
        if prev_pick:
            await answer_callback(
                cb_id,
                f"⚠️ Bạn đã chốt đáp án 【{prev_pick}】 cho câu này rồi (mỗi người chỉ được chọn 1 lần)!",
                alert=True,
            )
            return {"ok": True}

        # Gửi answerCallbackQuery NGAY LẬP TỨC đồng thời với ghi nhận lựa chọn
        await asyncio.gather(
            answer_callback(cb_id, f"✅ Bạn đã chọn: {full_label}\n⏳ Chờ công bố kết quả nhé!", alert=True),
            redis("HSET", user_pick_key, uid, full_label),
        )
        await redis("EXPIRE", user_pick_key, 600)
        await process_player_answer(chat_id, chat_type, st, rnd, user, choice_key, base_url(request))
        return {"ok": True}

    # ---------- 2. Xử lý tin nhắn văn bản / lệnh ----------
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
        cur_mode = st.get("mode") if st.get("mode") in VALID_MODES else "mix"

        if cmd == "/start":
            if st.get("running"):
                await send(chat_id, "🎮 Trò chơi đang chạy rồi!", thread_id)
                return {"ok": True}
            privacy_warn = ""
            if chat_type != "private" and cur_mode != "choice":
                me = await get_bot_info()
                if me and not me.get("can_read_all_group_messages", False):
                    privacy_warn = (
                        "\n\n⚠️ <b>CHÚ Ý:</b> Bot đang bật <b>Privacy Mode</b> nên câu hỏi dạng gõ chữ sẽ cần "
                        "cấp quyền <b>Admin</b> cho bot (hoặc tắt <code>/setprivacy</code> trong @BotFather). "
                        "Riêng câu hỏi bấm nút A/B/C/D vẫn bấm được bình thường!"
                    )
            st.update(running=True, loop_id=uuid.uuid4().hex, thread_id=thread_id, chat_type=chat_type, mode=cur_mode)
            st.pop("round", None)
            await set_state(chat_id, st)
            await send(
                chat_id,
                f"🚀 <b>BẮT ĐẦU ĐỐ VUI IQ!</b>\n"
                f"Chế độ câu hỏi: {MODE_LABELS[cur_mode]}\n"
                f"<i>(Đổi dạng câu hỏi bằng <code>/mode mix</code>, <code>/mode choice</code>, hoặc <code>/mode input</code>)</i>"
                + privacy_warn,
                thread_id,
            )
            await fire_tick(base_url(request), chat_id, st["loop_id"])
        elif cmd == "/pause":
            rnd = st.get("round")
            if rnd and rnd.get("q_type") == "choice" and rnd.get("message_id"):
                await clear_buttons(chat_id, rnd.get("message_id"))
            st.update(running=False, loop_id=None)
            st.pop("round", None)
            await set_state(chat_id, st)
            await send(chat_id, "⏸ <b>Đã tạm dừng.</b> Bấm /start để chơi tiếp.\n\n" + await scoreboard(chat_id), thread_id)
        elif cmd == "/mode":
            parts = text.split()
            if len(parts) >= 2 and parts[1].lower() in VALID_MODES:
                new_mode = parts[1].lower()
                st["mode"] = new_mode
                await set_state(chat_id, st)
                await send(chat_id, f"🎯 Đã chuyển dạng câu hỏi sang:\n<b>{MODE_LABELS[new_mode]}</b>\n<i>(Áp dụng từ câu hỏi tiếp theo)</i>", thread_id)
            else:
                await send(
                    chat_id,
                    f"🎯 Chế độ hiện tại: <b>{MODE_LABELS[cur_mode]}</b>\n\n"
                    f"Chọn dạng câu hỏi:\n"
                    f"• <code>/mode mix</code> — Xen kẽ nút bấm A/B/C/D & tự gõ đáp án\n"
                    f"• <code>/mode choice</code> — Chỉ trắc nghiệm bấm nút A/B/C/D\n"
                    f"• <code>/mode input</code> — Chỉ tự gõ câu trả lời ngắn",
                    thread_id,
                )
        elif cmd == "/reset":
            await clear_scores(chat_id)
            await send(chat_id, "🔄 <b>Đã reset bảng điểm.</b>", thread_id)
        elif cmd == "/end":
            rnd = st.get("round")
            if rnd and rnd.get("q_type") == "choice" and rnd.get("message_id"):
                await clear_buttons(chat_id, rnd.get("message_id"))
            new_st: Dict[str, Any] = {"running": False, "history": [], "mode": cur_mode}
            if st.get("max_answers"):
                new_st["max_answers"] = st["max_answers"]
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
                    rnd = st.get("round")
                    if st.get("running") and rnd:
                        answered_count = int(await redis("SCARD", f"iq:{chat_id}:r:{rnd['id']}:answered") or 0)
                        if answered_count >= val:
                            await finalize_round(chat_id, rnd["id"], "all_answered", base_url(request))
            else:
                await send(chat_id, "⚠️ Cú pháp: <code>/max {số_người}</code> (ví dụ: <code>/max 5</code>, dùng <code>/max 0</code> để bỏ giới hạn).", thread_id)
        return {"ok": True}

    # ---- trả lời bằng gõ chữ (chỉ nhận cho câu tự nhập 'input'; câu 'choice' chỉ bấm nút để giữ bí mật lựa chọn) ----
    st = await get_state(chat_id)
    rnd = st.get("round")
    if not st.get("running") or not rnd or rnd.get("q_type") == "choice":
        return {"ok": True}
    await process_player_answer(chat_id, chat_type, st, rnd, user, text, base_url(request))
    return {"ok": True}


@router.get("/api/telegram/set-webhook")
async def set_webhook(request: Request, secret: str = ""):
    if SECRET and secret != SECRET:
        raise HTTPException(403, "Sai secret")
    url = f"{base_url(request)}/api/telegram/webhook"
    async with httpx.AsyncClient(timeout=10) as c:
        payload = {
            "url": url,
            "allowed_updates": ["message", "callback_query"],
            "drop_pending_updates": True,
        }
        if SECRET:
            payload["secret_token"] = SECRET
        r1 = await c.post(f"{TG_API}/setWebhook", json=payload)
        me = await c.get(f"{TG_API}/getMe")
        await c.post(f"{TG_API}/setMyCommands", json={"commands": [
            {"command": "start", "description": "Bắt đầu trò chơi"},
            {"command": "pause", "description": "Tạm dừng"},
            {"command": "mode", "description": "Đổi dạng câu hỏi (mix / choice / input)"},
            {"command": "max", "description": "Giới hạn số người trả lời (/max 5)"},
            {"command": "score", "description": "Xem bảng điểm"},
            {"command": "reset", "description": "Reset bảng điểm"},
            {"command": "end", "description": "Kết thúc & show bảng điểm"},
        ]})
    me_info = (me.json() or {}).get("result") or {}
    return {
        "webhook_url": url,
        "allowed_updates": ["message", "callback_query"],
        "can_read_all_group_messages": me_info.get("can_read_all_group_messages"),
        "bot_username": me_info.get("username"),
        "telegram": r1.json(),
    }
