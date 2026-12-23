"""Đọc/ghi cấu hình các mode chơi: Redis nếu có, không thì file JSON khi chạy local."""
import os
from typing import Optional

from app import telegram_webhook as store
from app.config import settings
from app.models.game import GameConfig

REDIS_KEY = "lixi:game_config"
CONFIG_FILE = settings.BASE_DIR / "game_config.json"

_last_good: Optional[GameConfig] = None


class ConfigStorageError(RuntimeError):
    pass


def _has_redis() -> bool:
    return bool(store.REDIS_TCP_URL or store.REDIS_URL)


async def read_config() -> GameConfig:
    """Đọc cấu hình đang lưu, báo lỗi nếu nơi lưu có sự cố (dùng cho admin)."""
    global _last_good
    try:
        if _has_redis():
            raw = await store.redis("GET", REDIS_KEY)
        else:
            raw = CONFIG_FILE.read_text(encoding="utf-8") if CONFIG_FILE.exists() else None
        config = GameConfig.model_validate_json(raw) if raw else GameConfig()
    except Exception as e:
        raise ConfigStorageError(f"Không đọc được cấu hình: {e}") from e
    _last_good = config
    return config


async def get_config() -> GameConfig:
    """Cấu hình cho người chơi: nơi lưu lỗi thì dùng bản đọc được gần nhất."""
    try:
        return await read_config()
    except ConfigStorageError as e:
        print("[game_config]", e)
        return _last_good or GameConfig()


async def save_config(config: GameConfig) -> None:
    global _last_good
    raw = config.model_dump_json(indent=2)
    try:
        if _has_redis():
            if await store.redis("SET", REDIS_KEY, raw) not in ("OK", True):
                raise RuntimeError("Redis không xác nhận đã lưu")
        elif os.getenv("VERCEL"):
            raise RuntimeError("Vercel cần cấu hình Redis (QUIZZ_REDIS_URL hoặc UPSTASH_REDIS_REST_URL)")
        else:
            tmp = CONFIG_FILE.with_suffix(".tmp")
            tmp.write_text(raw, encoding="utf-8")
            tmp.replace(CONFIG_FILE)
    except Exception as e:
        raise ConfigStorageError(f"Không lưu được cấu hình: {e}") from e
    _last_good = config
