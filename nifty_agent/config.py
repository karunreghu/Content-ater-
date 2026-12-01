"""Configuration loaded from environment variables (optionally via a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader so python-dotenv is not a hard dependency."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass
class Config:
    # Data provider: "upstox" or "dhan"
    provider: str = "upstox"
    upstox_access_token: str = ""
    dhan_client_id: str = ""
    dhan_access_token: str = ""

    # Telegram
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    # Agent behaviour
    poll_seconds: int = 180
    summary_every_minutes: int = 30
    min_alert_confidence: float = 0.55

    # Model / labelling
    horizon_minutes: int = 30
    flat_threshold_pct: float = 0.10
    min_training_rows: int = 1500

    data_dir: Path = field(default_factory=lambda: Path("data"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "nifty.db"

    @property
    def model_path(self) -> Path:
        return self.data_dir / "model.joblib"

    @classmethod
    def from_env(cls, env_file: str | Path = ".env") -> "Config":
        _load_dotenv(Path(env_file))
        return cls(
            provider=_env("PROVIDER", "upstox").lower(),
            upstox_access_token=_env("UPSTOX_ACCESS_TOKEN"),
            dhan_client_id=_env("DHAN_CLIENT_ID"),
            dhan_access_token=_env("DHAN_ACCESS_TOKEN"),
            telegram_bot_token=_env("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
            poll_seconds=int(_env("POLL_SECONDS", "180")),
            summary_every_minutes=int(_env("SUMMARY_EVERY_MINUTES", "30")),
            min_alert_confidence=float(_env("MIN_ALERT_CONFIDENCE", "0.55")),
            horizon_minutes=int(_env("HORIZON_MINUTES", "30")),
            flat_threshold_pct=float(_env("FLAT_THRESHOLD_PCT", "0.10")),
            min_training_rows=int(_env("MIN_TRAINING_ROWS", "1500")),
            data_dir=Path(_env("DATA_DIR", "data")),
        )
