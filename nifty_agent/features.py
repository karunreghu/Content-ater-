"""Option-chain analytics: turns one chain snapshot into a flat feature dict.

These are the classic options-desk signals (PCR, max pain, OI walls, IV,
OI build-up). They are used both for the human-readable Telegram summary
and as inputs to the ML model.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .providers.base import ChainSnapshot
from .timeutil import SESSION_MINUTES, minutes_since_open

NEAR_STRIKES = 10  # strikes on each side of ATM considered "near the money"


def _safe_ratio(num: float, den: float) -> float:
    return float(num / den) if den else float("nan")


def max_pain(chain: pd.DataFrame) -> float:
    """Expiry price at which option writers pay out the least."""
    strikes = chain["strike"].to_numpy()
    ce_oi = chain["ce_oi"].to_numpy()
    pe_oi = chain["pe_oi"].to_numpy()
    settle = strikes[:, None]
    payout = (ce_oi * np.clip(settle - strikes, 0, None)).sum(axis=1) + \
             (pe_oi * np.clip(strikes - settle, 0, None)).sum(axis=1)
    return float(strikes[int(np.argmin(payout))])


def _nearest_idx(chain: pd.DataFrame, price: float) -> int:
    return int((chain["strike"] - price).abs().idxmin())


def _iv_at(chain: pd.DataFrame, price: float, col: str) -> float:
    val = float(chain.loc[_nearest_idx(chain, price), col])
    return val if val > 0 else float("nan")


def snapshot_features(snap: ChainSnapshot) -> dict[str, float]:
    c = snap.chain
    spot = snap.spot
    atm_i = _nearest_idx(c, spot)
    near = c.iloc[max(0, atm_i - NEAR_STRIKES): atm_i + NEAR_STRIKES + 1]

    ce_chg = c["ce_oi"] - c["ce_prev_oi"]
    pe_chg = c["pe_oi"] - c["pe_prev_oi"]
    total_oi = c["ce_oi"].sum() + c["pe_oi"].sum()

    above, below = c[c["strike"] >= spot], c[c["strike"] <= spot]
    call_wall = float(above.loc[above["ce_oi"].idxmax(), "strike"]) if len(above) else spot
    put_wall = float(below.loc[below["pe_oi"].idxmax(), "strike"]) if len(below) else spot

    atm = c.loc[atm_i]
    atm_ivs = [v for v in (atm["ce_iv"], atm["pe_iv"]) if v > 0]
    mp = max_pain(c)

    tte_days = (snap.expiry - snap.timestamp.date()).days + \
        max(0.0, 1 - minutes_since_open(snap.timestamp) / SESSION_MINUTES)

    return {
        "spot": spot,
        "pcr_oi": _safe_ratio(c["pe_oi"].sum(), c["ce_oi"].sum()),
        "pcr_oi_near": _safe_ratio(near["pe_oi"].sum(), near["ce_oi"].sum()),
        "pcr_volume": _safe_ratio(c["pe_volume"].sum(), c["ce_volume"].sum()),
        "oi_chg_net_ratio": _safe_ratio(pe_chg.sum() - ce_chg.sum(), total_oi),
        "oi_chg_near_net_ratio": _safe_ratio(
            (near["pe_oi"] - near["pe_prev_oi"]).sum() - (near["ce_oi"] - near["ce_prev_oi"]).sum(),
            near["ce_oi"].sum() + near["pe_oi"].sum(),
        ),
        "max_pain": mp,
        "max_pain_dist_pct": (mp - spot) / spot * 100,
        "call_wall": call_wall,
        "put_wall": put_wall,
        "call_wall_dist_pct": (call_wall - spot) / spot * 100,
        "put_wall_dist_pct": (spot - put_wall) / spot * 100,
        "atm_iv": float(np.mean(atm_ivs)) if atm_ivs else float("nan"),
        "iv_skew": _iv_at(c, spot * 0.98, "pe_iv") - _iv_at(c, spot * 1.02, "ce_iv"),
        "straddle_pct": (atm["ce_ltp"] + atm["pe_ltp"]) / spot * 100,
        "tte_days": float(tte_days),
        "minutes_since_open": minutes_since_open(snap.timestamp),
    }


# Columns that are absolute price levels: useful for humans, but they don't
# generalise across regimes, so they are excluded from model inputs.
LEVEL_COLUMNS = {"spot", "max_pain", "call_wall", "put_wall"}

# Point-in-time features whose recent change is informative.
DELTA_COLUMNS = ["pcr_oi", "pcr_oi_near", "atm_iv", "iv_skew", "oi_chg_net_ratio"]
RETURN_LAGS = [1, 3, 6]  # in snapshots


def add_sequence_features(df: pd.DataFrame) -> pd.DataFrame:
    """Add momentum / change features computed within each trading day.

    `df` must have a tz-aware `ts` column and be one row per snapshot.
    """
    df = df.sort_values("ts").copy()
    day = df["ts"].dt.date
    g = df.groupby(day, group_keys=False)
    for lag in RETURN_LAGS:
        df[f"ret_{lag}"] = g["spot"].pct_change(lag) * 100
    for col in DELTA_COLUMNS:
        df[f"d_{col}"] = g[col].diff()
    df["ret_from_open"] = (df["spot"] / g["spot"].transform("first") - 1) * 100
    return df


def model_feature_columns(df: pd.DataFrame) -> list[str]:
    exclude = LEVEL_COLUMNS | {"ts", "expiry", "label", "fwd_ret"}
    return [c for c in df.columns if c not in exclude]
