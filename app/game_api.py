"""API cho mode chọn số, vòng quay và trang admin. Kết quả luôn do server quyết định."""
import asyncio
import hmac
import secrets
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException

from app.config import settings
from app.models.game import GameConfig, PickNumberRequest
from app.services.game_config import ConfigStorageError, get_config, read_config, save_config

router = APIRouter()
_rng = secrets.SystemRandom()


@router.get("/api/lixi/config")
async def public_config():
    return (await get_config()).public()


@router.post("/api/lixi/number/pick")
async def pick_number(req: PickNumberRequest):
    cfg = (await get_config()).number
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="Mode chọn số đang tắt")
    if req.number > cfg.total:
        raise HTTPException(status_code=409, detail="Bảng số vừa thay đổi, mời bạn chọn lại")
    board = [p.amount for p in cfg.prizes for _ in range(p.quantity)]
    if cfg.shuffle:
        _rng.shuffle(board)
    return {"number": req.number, "amount": board[req.number - 1], "board": board}


@router.post("/api/lixi/wheel/spin")
async def spin_wheel():
    cfg = (await get_config()).wheel
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="Mode vòng quay đang tắt")
    index = _rng.choices(range(len(cfg.segments)), weights=[s.weight for s in cfg.segments])[0]
    return {
        "index": index,
        "amount": cfg.segments[index].amount,
        "segments": [s.amount for s in cfg.segments],
    }


async def require_admin(x_admin_password: str = Header("")):
    if not settings.ADMIN_PASSWORD:
        raise HTTPException(status_code=503, detail="Chưa đặt ADMIN_PASSWORD trong biến môi trường")
    given = unquote(x_admin_password).encode("utf-8")
    if not hmac.compare_digest(given, settings.ADMIN_PASSWORD.encode("utf-8")):
        await asyncio.sleep(1)  # làm chậm việc dò mật khẩu
        raise HTTPException(status_code=401, detail="Sai mật khẩu admin")


@router.get("/api/admin/config", dependencies=[Depends(require_admin)])
async def admin_get_config():
    try:
        return await read_config()
    except ConfigStorageError as e:
        raise HTTPException(status_code=503, detail=str(e))


@router.get("/api/admin/config/defaults", dependencies=[Depends(require_admin)])
async def admin_default_config():
    return GameConfig()


@router.put("/api/admin/config", dependencies=[Depends(require_admin)])
async def admin_save_config(config: GameConfig):
    try:
        await save_config(config)
    except ConfigStorageError as e:
        raise HTTPException(status_code=503, detail=str(e))
    return config
