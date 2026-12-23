"""API cho mode chọn số, vòng quay và trang admin. Kết quả luôn do server quyết định."""
import asyncio
import hmac
import secrets
from typing import List, Optional, Tuple
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException

from app.config import settings
from app.models.game import GameConfig, NumberBoardRequest, PickNumberRequest
from app.services.game_config import ConfigStorageError, get_config, read_config, save_config
from app.services.number_board import create_board, load_board

router = APIRouter()
_rng = secrets.SystemRandom()


@router.get("/api/lixi/config")
async def public_config():
    return (await get_config()).public()


async def _get_board(board_id: Optional[str]) -> Tuple[str, List[int]]:
    """Lấy bảng đang chơi, hoặc tạo bảng mới nếu chưa có board_id."""
    cfg = (await get_config()).number
    if not cfg.enabled:
        raise HTTPException(status_code=403, detail="Mode chọn số đang tắt")
    try:
        if not board_id:
            return await create_board(cfg)
        amounts = await load_board(board_id, cfg)
    except Exception as e:
        print("[number_board]", e)
        raise HTTPException(status_code=503, detail="Chưa mở được bao, bạn thử lại nhé!")
    if amounts is None:
        raise HTTPException(status_code=409, detail="Bảng số đã được làm mới, mời bạn chọn lại")
    return board_id, amounts


@router.post("/api/lixi/number/pick")
async def pick_number(req: PickNumberRequest):
    board_id, amounts = await _get_board(req.board_id)
    if req.number > len(amounts):
        raise HTTPException(status_code=409, detail="Bảng số đã được làm mới, mời bạn chọn lại")
    return {"board_id": board_id, "number": req.number, "amount": amounts[req.number - 1]}


@router.post("/api/lixi/number/open-all")
async def open_all_numbers(req: NumberBoardRequest):
    board_id, amounts = await _get_board(req.board_id)
    return {"board_id": board_id, "amounts": amounts}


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
