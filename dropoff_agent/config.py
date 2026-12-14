"""설정값: 모델, 가격, 종료 조건, 경로, 프리셋 게임.

비밀 값은 환경변수(로컬은 .env, 배포는 Streamlit Secrets)에서만 읽는다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

INVESTIGATOR_MODEL = os.getenv("INVESTIGATOR_MODEL", "gemini-3.5-flash-lite")
REVIEWER_MODEL = os.getenv("REVIEWER_MODEL", "")
DEFAULT_REVIEWER = {"gemini": "gemini-3.5-flash-lite", "anthropic": "claude-haiku-5-5"}

MODEL_CHOICES = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
    "claude-haiku-5-5",
    "claude-sonnet-5-5",
    "claude-opus-5-5",
]

GEMINI_FREE_TIER = os.getenv("GEMINI_FREE_TIER", "true").lower() == "true"
GEMINI_PRICING = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-4-hydrogen": (1.50, 7.50),
}

FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}
ANTHROPIC_PRICING = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
}

# 빠른 체험용 대표 Steam 게임 프리셋 (실제 Steam AppID)
PRESET_GAMES = [
    {"appid": 367520, "name": "Hollow Knight", "hint": "메트로배니아 · 초반 보스/길찾기 이탈"},
    {"appid": 1245620, "name": "ELDEN RING", "hint": "소울라이크 · 초기 보스 벽 & 최적화"},
    {"appid": 1145360, "name": "Hades", "hint": "로그라이크 · 지역별 보스 퍼널"},
    {"appid": 268910, "name": "Cuphead", "hint": "보스 러시 · 높은 난이도 절벽"},
    {"appid": 264710, "name": "Subnautica", "hint": "서바이벌 · 스토리 vs 제작 업적 분리"},
    {"appid": 1086940, "name": "Baldur's Gate 3", "hint": "CRPG · Act 1→2→3 장기 이탈"},
    {"appid": 1623730, "name": "Palworld", "hint": "오픈월드 서바이벌 · 중후반 반복/버그"},
    {"appid": 504230, "name": "Celeste", "hint": "정밀 플랫포머 · 챕터 선형 퍼널"},
]


@dataclass
class Limits:
    """종료 조건 (PRD 5.3)."""

    max_tool_calls: int = 15
    max_cost_usd: float = 0.30
    max_seconds: float = 180.0
    max_same_call_repeats: int = 2
    max_report_retries: int = 2
    max_review_rounds: int = 1


@dataclass
class AppConfig:
    investigator_model: str = INVESTIGATOR_MODEL
    reviewer_model: str = REVIEWER_MODEL
    effort: str = "medium"
    tool_description_version: str = "v2"  # 실험 E2: v1 | v2
    use_reviewer: bool = True             # 실험 E3
    snapshot_mode: bool = False           # 평가 재현성용 스냅샷 사용 여부
    limits: Limits = field(default_factory=Limits)

    def __post_init__(self) -> None:
        if not self.reviewer_model:
            provider = "gemini" if self.investigator_model.startswith("gemini-") else "anthropic"
            self.reviewer_model = DEFAULT_REVIEWER[provider]

    def label(self) -> str:
        return (
            f"{self.investigator_model}|desc-{self.tool_description_version}"
            f"|review-{'on' if self.use_reviewer else 'off'}"
            f"|max{self.limits.max_tool_calls}"
        )


DB_PATH = Path(os.getenv("DB_PATH", ROOT / "data" / "runs.sqlite3"))
SNAPSHOTS_DIR = ROOT / "eval" / "snapshots"
DAILY_RUN_LIMIT = int(os.getenv("DAILY_RUN_LIMIT", "20"))


def env_str(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def anthropic_cost(model: str, usage) -> float:
    in_price, out_price = ANTHROPIC_PRICING.get(model, ANTHROPIC_PRICING["claude-sonnet-5-5"])
    get = lambda name: getattr(usage, name, 0) or 0  # noqa: E731
    return (
        get("input_tokens") * in_price
        + get("cache_creation_input_tokens") * in_price * 1.25
        + get("cache_read_input_tokens") * in_price * 0.1
        + get("output_tokens") * out_price
    ) / 1_000_000


def gemini_cost(model: str, tokens_in: int, tokens_out: int) -> float:
    in_price, out_price = GEMINI_PRICING.get(model, GEMINI_PRICING["gemini-3.5-flash-lite"])
    return (tokens_in * in_price + tokens_out * out_price) / 1_000_000
