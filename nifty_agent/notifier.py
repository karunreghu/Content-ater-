"""Telegram notifications plus message formatting."""
from __future__ import annotations

import logging

import requests

from .model import Prediction

log = logging.getLogger(__name__)

ARROWS = {"up": "🟢 UP", "down": "🔴 DOWN", "flat": "⚪ FLAT"}


class TelegramNotifier:
    def __init__(self, bot_token: str, chat_id: str, timeout: float = 10):
        self.enabled = bool(bot_token and chat_id)
        self.url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        self.chat_id = chat_id
        self.timeout = timeout
        if not self.enabled:
            log.warning("Telegram not configured; messages will only be logged.")

    def send(self, text: str) -> None:
        log.info("ALERT:\n%s", text)
        if not self.enabled:
            return
        try:
            r = requests.post(self.url, json={"chat_id": self.chat_id, "text": text}, timeout=self.timeout)
            if not r.ok:
                log.error("Telegram send failed: HTTP %s %s", r.status_code, r.text[:200])
        except requests.RequestException as e:
            log.error("Telegram send failed: %s", e)


def _f(v: float, fmt: str = ".2f") -> str:
    return "n/a" if v != v else format(v, fmt)  # NaN check


def format_summary(f: dict[str, float], expiry: str, pred: Prediction | None, model_note: str = "") -> str:
    lines = [
        f"NIFTY {_f(f['spot'], ',.2f')}  |  expiry {expiry}",
        f"PCR (OI): {_f(f['pcr_oi'])}  near-ATM: {_f(f['pcr_oi_near'])}  vol: {_f(f['pcr_volume'])}",
        f"Max pain: {_f(f['max_pain'], ',.0f')} ({_f(f['max_pain_dist_pct'], '+.2f')}%)",
        f"Resistance (call OI wall): {_f(f['call_wall'], ',.0f')}  |  Support (put OI wall): {_f(f['put_wall'], ',.0f')}",
        f"ATM IV: {_f(f['atm_iv'], '.1f')}  skew: {_f(f['iv_skew'], '+.1f')}  "
        f"straddle-implied move: ±{_f(f['straddle_pct'])}%",
    ]
    if pred:
        p = pred.proba
        lines.append(
            f"\nModel ({pred.horizon_minutes} min): {ARROWS[pred.label]}  {pred.confidence:.0%}  "
            f"[↓{p['down']:.0%} ·{p['flat']:.0%} ↑{p['up']:.0%}]"
        )
    if model_note:
        lines.append(f"\n{model_note}")
    lines.append("\nNot investment advice. Model output is probabilistic.")
    return "\n".join(lines)
