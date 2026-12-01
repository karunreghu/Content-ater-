"""SQLite persistence for snapshots (features + raw chains)."""
from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from .providers.base import CHAIN_COLUMNS, ChainSnapshot
from .timeutil import IST

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS snapshots (
    ts TEXT PRIMARY KEY,
    expiry TEXT NOT NULL,
    spot REAL NOT NULL,
    features TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chains (
    ts TEXT NOT NULL,
    {", ".join(f"{c} REAL" for c in CHAIN_COLUMNS)},
    PRIMARY KEY (ts, strike)
);
CREATE TABLE IF NOT EXISTS predictions (
    ts TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    p_down REAL, p_flat REAL, p_up REAL,
    model_trained_at TEXT
);
"""


def _clean(v: float) -> float | None:
    return None if isinstance(v, float) and math.isnan(v) else v


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)

    def save(self, snap: ChainSnapshot, features: dict[str, float]) -> None:
        ts = snap.timestamp.isoformat()
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO snapshots VALUES (?, ?, ?, ?)",
                (ts, snap.expiry.isoformat(), snap.spot, json.dumps({k: _clean(v) for k, v in features.items()})),
            )
            rows = snap.chain.assign(ts=ts)[["ts", *CHAIN_COLUMNS]].itertuples(index=False, name=None)
            self.conn.executemany(
                f"INSERT OR REPLACE INTO chains VALUES ({', '.join('?' * (len(CHAIN_COLUMNS) + 1))})", rows
            )

    def save_prediction(self, ts: datetime, label: str, proba: dict[str, float], trained_at: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO predictions VALUES (?, ?, ?, ?, ?, ?)",
                (ts.isoformat(), label, proba.get("down"), proba.get("flat"), proba.get("up"), trained_at),
            )

    def last_spot(self) -> float | None:
        row = self.conn.execute("SELECT spot FROM snapshots ORDER BY ts DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def load_features(self, since: date | None = None) -> pd.DataFrame:
        q, params = "SELECT ts, expiry, features FROM snapshots", ()
        if since:
            q += " WHERE ts >= ?"
            params = (since.isoformat(),)
        rows = self.conn.execute(q + " ORDER BY ts", params).fetchall()
        if not rows:
            return pd.DataFrame()
        records = [{"ts": ts, "expiry": exp, **json.loads(f)} for ts, exp, f in rows]
        df = pd.DataFrame.from_records(records)
        df["ts"] = pd.to_datetime(df["ts"], format="ISO8601").dt.tz_convert(IST)
        return df.astype({c: float for c in df.columns if c not in ("ts", "expiry")})

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
