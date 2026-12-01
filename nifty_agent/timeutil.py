"""NSE market-hours helpers (all times in IST)."""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MARKET_OPEN = time(9, 15)
MARKET_CLOSE = time(15, 30)
SESSION_MINUTES = 375


def now_ist() -> datetime:
    return datetime.now(IST)


def is_market_open(ts: datetime) -> bool:
    """Weekday and inside 09:15-15:30 IST. Exchange holidays are not modelled:
    on a holiday the provider simply returns stale data, which the agent skips."""
    ts = ts.astimezone(IST)
    return ts.weekday() < 5 and MARKET_OPEN <= ts.time() <= MARKET_CLOSE


def minutes_since_open(ts: datetime) -> float:
    ts = ts.astimezone(IST)
    opened = ts.replace(hour=MARKET_OPEN.hour, minute=MARKET_OPEN.minute, second=0, microsecond=0)
    return (ts - opened).total_seconds() / 60.0
