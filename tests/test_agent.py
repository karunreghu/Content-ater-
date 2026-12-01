from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import MagicMock

import numpy as np
import pandas as pd
import pytest

from nifty_agent.agent import Agent
from nifty_agent.config import Config
from nifty_agent.features import max_pain, snapshot_features
from nifty_agent.model import Predictor, label_dataset, train
from nifty_agent.notifier import format_summary
from nifty_agent.providers.base import ChainSnapshot, OptionChainProvider
from nifty_agent.providers.dhan import DhanProvider
from nifty_agent.providers.upstox import UpstoxProvider
from nifty_agent.storage import Store
from nifty_agent.timeutil import IST


def make_chain(spot: float, rng: np.random.Generator, bias: float = 0.0) -> pd.DataFrame:
    strikes = np.arange(round(spot / 50) * 50 - 1000, round(spot / 50) * 50 + 1050, 50, dtype=float)
    dist = (strikes - spot) / spot
    ce_oi = 1e5 * np.exp(-((dist - 0.01) / 0.02) ** 2) * (1 - bias) + rng.uniform(0, 1e4, len(strikes))
    pe_oi = 1e5 * np.exp(-((dist + 0.01) / 0.02) ** 2) * (1 + bias) + rng.uniform(0, 1e4, len(strikes))
    return pd.DataFrame({
        "strike": strikes,
        "ce_ltp": np.clip(spot - strikes, 0, None) + 50 * np.exp(-np.abs(dist) * 30),
        "ce_oi": ce_oi, "ce_prev_oi": ce_oi * 0.9, "ce_volume": ce_oi * 3,
        "ce_iv": 12 + 40 * np.abs(dist),
        "pe_ltp": np.clip(strikes - spot, 0, None) + 50 * np.exp(-np.abs(dist) * 30),
        "pe_oi": pe_oi, "pe_prev_oi": pe_oi * (0.9 - bias / 5), "pe_volume": pe_oi * 3,
        "pe_iv": 13 + 50 * np.abs(dist),
    })


def synthetic_history(days: int = 8, step_min: int = 5, seed: int = 0) -> pd.DataFrame:
    """Feature history where put-heavy OI (bias>0) precedes up moves."""
    rng = np.random.default_rng(seed)
    rows = []
    start = datetime(2026, 10, 5, 9, 20, tzinfo=IST)
    spot = 24000.0
    for d in range(days):
        ts = start + timedelta(days=d)
        bias = 0.0
        for _ in range(360 // step_min):
            bias = 0.8 * bias + rng.normal(0, 0.15)
            snap = ChainSnapshot(ts, date(2026, 12, 29), spot, make_chain(spot, rng, bias))
            rows.append({"ts": ts, "expiry": "2026-12-29", **snapshot_features(snap)})
            spot *= 1 + 0.0015 * bias + rng.normal(0, 0.0004)
            ts += timedelta(minutes=step_min)
    return pd.DataFrame(rows)


def test_max_pain_simple():
    # Symmetric OI: writers pay least at the middle strike.
    chain = pd.DataFrame({"strike": [100.0, 110.0, 120.0], "ce_oi": [10.0, 10, 10], "pe_oi": [10.0, 10, 10]})
    assert max_pain(chain) == 110.0
    # Heavy put OI at 120 pulls max pain up to 120.
    chain["pe_oi"] = [0.0, 0, 100]
    assert max_pain(chain) == 120.0


def test_snapshot_features_sensible():
    rng = np.random.default_rng(1)
    snap = ChainSnapshot(datetime(2026, 12, 1, 11, 0, tzinfo=IST), date(2026, 12, 29), 24010.0,
                         make_chain(24010.0, rng))
    f = snapshot_features(snap)
    assert 0.7 < f["pcr_oi"] < 1.4
    assert f["call_wall"] >= 24010 >= f["put_wall"]
    assert f["atm_iv"] > 0 and f["straddle_pct"] > 0
    assert 28 < f["tte_days"] < 29


def test_upstox_parsing():
    session = MagicMock()
    session.headers = {}
    session.get.return_value.ok = True
    session.get.return_value.status_code = 200
    session.get.return_value.json.return_value = {"status": "success", "data": [{
        "expiry": "2026-12-29", "strike_price": 24000, "underlying_spot_price": 24012.5,
        "call_options": {"market_data": {"ltp": 120, "oi": 5000, "prev_oi": 4000, "volume": 900},
                         "option_greeks": {"iv": 12.1}},
        "put_options": {"market_data": {"ltp": 105, "oi": 6000, "prev_oi": 5500, "volume": 800},
                        "option_greeks": {"iv": 13.0}},
    }]}
    snap = UpstoxProvider("tok", session=session).option_chain(date(2026, 12, 29))
    assert snap.spot == 24012.5
    assert snap.chain.loc[0, "pe_oi"] == 6000 and snap.chain.loc[0, "ce_iv"] == 12.1
    assert session.headers["Authorization"] == "Bearer tok"


def test_dhan_parsing():
    session = MagicMock()
    session.headers = {}
    session.post.return_value.ok = True
    session.post.return_value.status_code = 200
    session.post.return_value.json.return_value = {"status": "success", "data": {
        "last_price": 24005.2,
        "oc": {"24000.000000": {
            "ce": {"last_price": 110, "oi": 7000, "previous_oi": 6000, "volume": 100, "implied_volatility": 11.5},
            "pe": {"last_price": 95, "oi": 8000, "previous_oi": 7000, "volume": 120, "implied_volatility": 12.5},
        }},
    }}
    snap = DhanProvider("cid", "tok", session=session).option_chain(date(2026, 12, 29))
    assert snap.spot == 24005.2 and snap.chain.loc[0, "strike"] == 24000.0
    assert session.post.call_args.kwargs["json"]["UnderlyingScrip"] == 13


def test_labels_do_not_cross_days():
    ts = pd.to_datetime(["2026-10-05 15:10", "2026-10-05 15:25", "2026-10-06 09:20", "2026-10-06 09:50"]).tz_localize(IST)
    df = pd.DataFrame({"ts": ts, "spot": [100.0, 100.0, 105.0, 100.0]})
    out = label_dataset(df, horizon_minutes=30, flat_threshold_pct=0.1)
    assert out["label"].isna().tolist() == [True, True, False, True]
    assert out.loc[2, "label"] == "down"


def test_train_learns_planted_signal(tmp_path):
    raw = synthetic_history(days=15)
    report = train(raw, horizon_minutes=30, flat_threshold_pct=0.1,
                   model_path=tmp_path / "m.joblib", min_rows=200)
    assert report.cv_balanced_accuracy > 0.42  # 3 classes -> chance ~0.33
    assert report.has_edge
    pred = Predictor(tmp_path / "m.joblib").predict_latest(raw[raw["ts"].dt.date == raw["ts"].dt.date.iloc[-1]])
    assert abs(sum(pred.proba.values()) - 1) < 1e-6


def test_train_refuses_small_data(tmp_path):
    with pytest.raises(ValueError, match="need at least"):
        train(synthetic_history(days=1), 30, 0.1, tmp_path / "m.joblib", min_rows=10_000)


class FakeProvider(OptionChainProvider):
    name = "fake"

    def __init__(self):
        self.rng = np.random.default_rng(3)

    def expiries(self):
        return [date(2026, 12, 29)]

    def option_chain(self, expiry):
        return ChainSnapshot(datetime.now(IST), expiry, 24000.0, make_chain(24000.0, self.rng))


def test_agent_tick_stores_and_notifies(tmp_path):
    cfg = Config(data_dir=tmp_path)
    store = Store(cfg.db_path)
    notifier = MagicMock()
    agent = Agent(cfg, FakeProvider(), store, notifier)
    assert agent.tick() is None  # no model yet
    assert store.count() == 1
    msg = notifier.send.call_args.args[0]
    assert "PCR" in msg and "Model not trained yet" in msg


def test_format_summary_handles_nan():
    rng = np.random.default_rng(1)
    f = snapshot_features(ChainSnapshot(datetime(2026, 12, 1, 11, tzinfo=IST), date(2026, 12, 29), 24000.0,
                                        make_chain(24000.0, rng)))
    f["atm_iv"] = float("nan")
    assert "ATM IV: n/a" in format_summary(f, "2026-12-29", None)


def test_no_directional_alert_without_proven_edge(tmp_path):
    cfg = Config(data_dir=tmp_path)
    notifier = MagicMock()
    agent = Agent(cfg, FakeProvider(), Store(cfg.db_path), notifier)
    agent.predictor = MagicMock()
    agent.predictor.report.has_edge = False
    pred = MagicMock(label="up", confidence=0.9, horizon_minutes=30, proba={"up": 0.9, "flat": 0.05, "down": 0.05})
    agent._maybe_alert(pred, {}, date(2026, 12, 29), datetime.now(IST))
    notifier.send.assert_not_called()
