from typing import List, Optional

from pydantic import BaseModel, Field, model_validator

MAX_AMOUNT = 100_000_000


class QuizModeConfig(BaseModel):
    enabled: bool = True
    reward_correct: int = Field(50000, ge=0, le=MAX_AMOUNT)
    reward_wrong: int = Field(5000, ge=0, le=MAX_AMOUNT)
    auto_read: bool = True


class NumberPrize(BaseModel):
    amount: int = Field(..., ge=0, le=MAX_AMOUNT)
    quantity: int = Field(..., ge=1, le=100, description="Số bao lì xì có mệnh giá này")


class NumberModeConfig(BaseModel):
    enabled: bool = True
    # True: xáo tiền mỗi bảng mới. False: số 1, 2, 3... nhận tiền theo đúng thứ tự khai báo.
    shuffle: bool = True
    prizes: List[NumberPrize] = Field(default_factory=lambda: [
        NumberPrize(amount=5000, quantity=3),
        NumberPrize(amount=10000, quantity=3),
        NumberPrize(amount=20000, quantity=3),
        NumberPrize(amount=50000, quantity=2),
        NumberPrize(amount=100000, quantity=1),
    ])

    @property
    def total(self) -> int:
        return sum(p.quantity for p in self.prizes)

    @model_validator(mode="after")
    def check_total(self):
        if not 2 <= self.total <= 100:
            raise ValueError("Mode chọn số cần tổng cộng từ 2 đến 100 bao lì xì")
        return self


class WheelSegment(BaseModel):
    amount: int = Field(..., ge=0, le=MAX_AMOUNT)
    weight: int = Field(1, ge=0, le=1000, description="Trọng số trúng, 0 = không bao giờ trúng")


class WheelModeConfig(BaseModel):
    enabled: bool = True
    hold_seconds: float = Field(2.0, ge=0.5, le=5, description="Giữ nút bao lâu thì đầy lực")
    max_spin_seconds: float = Field(7.0, ge=3, le=15, description="Thời gian quay khi lực tối đa")
    segments: List[WheelSegment] = Field(default_factory=lambda: [
        WheelSegment(amount=5000, weight=25),
        WheelSegment(amount=50000, weight=8),
        WheelSegment(amount=10000, weight=25),
        WheelSegment(amount=100000, weight=4),
        WheelSegment(amount=20000, weight=20),
        WheelSegment(amount=0, weight=12),
        WheelSegment(amount=30000, weight=15),
        WheelSegment(amount=200000, weight=1),
    ], min_length=2, max_length=16)

    @model_validator(mode="after")
    def check_weights(self):
        if not any(s.weight > 0 for s in self.segments):
            raise ValueError("Vòng quay cần ít nhất một ô có tỉ lệ lớn hơn 0")
        return self


class GameConfig(BaseModel):
    quiz: QuizModeConfig = Field(default_factory=QuizModeConfig)
    number: NumberModeConfig = Field(default_factory=NumberModeConfig)
    wheel: WheelModeConfig = Field(default_factory=WheelModeConfig)

    @model_validator(mode="after")
    def check_enabled(self):
        if not (self.quiz.enabled or self.number.enabled or self.wheel.enabled):
            raise ValueError("Cần bật ít nhất một mode chơi")
        return self

    def public(self) -> dict:
        """Phần cấu hình gửi ra trình duyệt: không lộ tỉ lệ trúng hay tiền của từng số."""
        return {
            "quiz": {"enabled": self.quiz.enabled, "auto_read": self.quiz.auto_read,
                     "reward_correct": self.quiz.reward_correct},
            "number": {"enabled": self.number.enabled, "count": self.number.total},
            "wheel": {"enabled": self.wheel.enabled,
                      "hold_seconds": self.wheel.hold_seconds,
                      "max_spin_seconds": self.wheel.max_spin_seconds,
                      "segments": [s.amount for s in self.wheel.segments]},
        }


class NumberBoardRequest(BaseModel):
    board_id: Optional[str] = Field(None, max_length=64, description="Bỏ trống để bắt đầu bảng mới")


class PickNumberRequest(NumberBoardRequest):
    number: int = Field(..., ge=1, le=100)
