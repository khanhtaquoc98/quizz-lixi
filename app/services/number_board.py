"""Lưu bảng số đang chơi để tiền trong các bao chưa mở không đổi giữa các lượt."""
import json
import secrets
from typing import Dict, List, Optional, Tuple

from app import telegram_webhook as store
from app.models.game import NumberModeConfig
from app.services.game_config import has_redis

BOARD_TTL_SECONDS = 24 * 3600
_rng = secrets.SystemRandom()
_local_boards: Dict[str, str] = {}  # chỉ dùng khi chạy local không có Redis


def _key(board_id: str) -> str:
    return f"lixi:number_board:{board_id}"


async def create_board(cfg: NumberModeConfig) -> Tuple[str, List[int]]:
    amounts = [p.amount for p in cfg.prizes for _ in range(p.quantity)]
    if cfg.shuffle:
        _rng.shuffle(amounts)
    board_id = secrets.token_urlsafe(16)
    raw = json.dumps({"config": cfg.model_dump_json(), "amounts": amounts})
    if has_redis():
        if await store.redis("SET", _key(board_id), raw, "EX", BOARD_TTL_SECONDS) not in ("OK", True):
            raise RuntimeError("Redis không xác nhận đã lưu bảng số")
    else:
        _local_boards[board_id] = raw
    return board_id, amounts


async def load_board(board_id: str, cfg: NumberModeConfig) -> Optional[List[int]]:
    """Trả về None nếu bảng hết hạn hoặc admin đã đổi cấu hình mode này."""
    raw = await store.redis("GET", _key(board_id)) if has_redis() else _local_boards.get(board_id)
    if not raw:
        return None
    board = json.loads(raw)
    return board["amounts"] if board["config"] == cfg.model_dump_json() else None
