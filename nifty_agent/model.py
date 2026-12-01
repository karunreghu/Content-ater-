"""Labelling, training and prediction for short-horizon Nifty direction.

Target: will Nifty spot be UP / FLAT / DOWN `horizon_minutes` from now,
where FLAT means the move is within +/- `flat_threshold_pct` percent.
Labels never cross a trading day (no overnight-gap leakage).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, balanced_accuracy_score
from sklearn.model_selection import TimeSeriesSplit

from .features import add_sequence_features, model_feature_columns

CLASSES = ["down", "flat", "up"]


def label_dataset(df: pd.DataFrame, horizon_minutes: int, flat_threshold_pct: float,
                  max_lag_factor: float = 1.5) -> pd.DataFrame:
    """Attach forward return and class label to each snapshot.

    The future price is the first snapshot at or after ts + horizon on the
    same day, provided it arrives within horizon * max_lag_factor. Rows with
    no valid future snapshot get NaN labels.
    """
    df = df.sort_values("ts").reset_index(drop=True)
    df["_day"] = df["ts"].dt.date
    target = df[["ts", "spot", "_day"]].rename(columns={"ts": "fut_ts", "spot": "fut_spot"})
    left = df.assign(_want=df["ts"] + pd.Timedelta(minutes=horizon_minutes))
    merged = pd.merge_asof(
        left.sort_values("_want"), target.sort_values("fut_ts"),
        left_on="_want", right_on="fut_ts", by="_day", direction="forward",
    ).sort_values("ts").reset_index(drop=True)

    too_late = (merged["fut_ts"] - merged["ts"]) > pd.Timedelta(minutes=horizon_minutes * max_lag_factor)
    merged.loc[too_late, "fut_spot"] = np.nan
    merged["fwd_ret"] = (merged["fut_spot"] / merged["spot"] - 1) * 100
    merged["label"] = np.select(
        [merged["fwd_ret"] > flat_threshold_pct, merged["fwd_ret"] < -flat_threshold_pct],
        ["up", "down"], default="flat",
    )
    merged.loc[merged["fwd_ret"].isna(), "label"] = None
    return merged.drop(columns=["_day", "_want", "fut_ts", "fut_spot"])


def build_training_set(raw: pd.DataFrame, horizon_minutes: int, flat_threshold_pct: float) -> pd.DataFrame:
    if raw.empty:
        return raw
    df = add_sequence_features(raw)
    df = label_dataset(df, horizon_minutes, flat_threshold_pct)
    return df[df["label"].notna()].reset_index(drop=True)


@dataclass
class TrainReport:
    rows: int
    class_counts: dict[str, int]
    cv_accuracy: float
    cv_balanced_accuracy: float
    baseline_accuracy: float
    confident_accuracy: float | None
    confident_share: float

    MIN_EDGE = 0.02  # must beat the naive baseline by 2 points out-of-sample

    @property
    def has_edge(self) -> bool:
        return self.cv_accuracy - self.baseline_accuracy >= self.MIN_EDGE

    def summary(self) -> str:
        edge = self.cv_accuracy - self.baseline_accuracy
        conf = (f"{self.confident_accuracy:.1%} on the {self.confident_share:.0%} of calls with >=55% confidence"
                if self.confident_accuracy is not None else "n/a")
        return (
            f"Trained on {self.rows} labelled snapshots {self.class_counts}\n"
            f"Walk-forward CV accuracy: {self.cv_accuracy:.1%} "
            f"(always-predict-majority baseline {self.baseline_accuracy:.1%}, edge {edge:+.1%})\n"
            f"Balanced accuracy: {self.cv_balanced_accuracy:.1%}\n"
            f"Confident-call accuracy: {conf}\n"
            + ("Edge vs baseline: YES - directional alerts enabled" if self.has_edge
               else "Edge vs baseline: NO - directional alerts suppressed until it improves")
        )


def _make_model() -> HistGradientBoostingClassifier:
    # Shallow, heavily regularised: the dataset is small and noisy.
    return HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=30,
        l2_regularization=1.0, class_weight="balanced", random_state=7,
    )


def train(raw: pd.DataFrame, horizon_minutes: int, flat_threshold_pct: float,
          model_path: Path, min_rows: int, confident_at: float = 0.55) -> TrainReport:
    df = build_training_set(raw, horizon_minutes, flat_threshold_pct)
    if len(df) < min_rows:
        raise ValueError(f"only {len(df)} labelled snapshots; need at least {min_rows}. Keep the agent collecting.")
    cols = model_feature_columns(df)
    X, y = df[cols].to_numpy(dtype=float), df["label"].to_numpy()

    # Walk-forward evaluation: always train on the past, test on the future.
    preds, probs, truth, baseline_hits = [], [], [], []
    for tr, te in TimeSeriesSplit(n_splits=5).split(X):
        if len(set(y[tr])) < 2:
            continue
        m = _make_model().fit(X[tr], y[tr])
        preds.extend(m.predict(X[te]))
        probs.extend(m.predict_proba(X[te]).max(axis=1))
        truth.extend(y[te])
        majority = pd.Series(y[tr]).mode()[0]
        baseline_hits.extend(y[te] == majority)
    preds, probs, truth = np.array(preds), np.array(probs), np.array(truth)
    if len(truth) == 0:
        raise ValueError("not enough class variety in the data to evaluate yet")
    confident = probs >= confident_at

    model = _make_model().fit(X, y)
    trained_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report = TrainReport(
        rows=len(df),
        class_counts=df["label"].value_counts().to_dict(),
        cv_accuracy=accuracy_score(truth, preds),
        cv_balanced_accuracy=balanced_accuracy_score(truth, preds),
        baseline_accuracy=float(np.mean(baseline_hits)),
        confident_accuracy=accuracy_score(truth[confident], preds[confident]) if confident.any() else None,
        confident_share=float(confident.mean()),
    )
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({
        "model": model, "features": cols, "horizon_minutes": horizon_minutes,
        "flat_threshold_pct": flat_threshold_pct, "trained_at": trained_at, "report": report,
    }, model_path)
    return report


@dataclass
class Prediction:
    label: str
    proba: dict[str, float]
    horizon_minutes: int
    trained_at: str

    @property
    def confidence(self) -> float:
        return self.proba[self.label]


class Predictor:
    def __init__(self, model_path: Path):
        bundle = joblib.load(model_path)
        self.model = bundle["model"]
        self.features: list[str] = bundle["features"]
        self.horizon_minutes: int = bundle["horizon_minutes"]
        self.trained_at: str = bundle["trained_at"]
        self.report: TrainReport = bundle["report"]

    @classmethod
    def load_if_exists(cls, model_path: Path) -> "Predictor | None":
        return cls(model_path) if model_path.exists() else None

    def predict_latest(self, today_raw: pd.DataFrame) -> Prediction:
        """Predict from the most recent snapshot, using today's history for sequence features."""
        df = add_sequence_features(today_raw)
        row = df.iloc[[-1]].reindex(columns=self.features)
        proba = dict(zip(self.model.classes_, self.model.predict_proba(row.to_numpy(dtype=float))[0]))
        proba = {c: float(proba.get(c, 0.0)) for c in CLASSES}
        label = max(proba, key=proba.get)
        return Prediction(label, proba, self.horizon_minutes, self.trained_at)
