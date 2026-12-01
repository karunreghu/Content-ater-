"""The monitoring loop: poll -> analyse -> store -> predict -> alert -> retrain."""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

from .config import Config
from .features import snapshot_features
from .model import Prediction, Predictor, train
from .notifier import ARROWS, TelegramNotifier, format_summary
from .providers import OptionChainProvider, ProviderError
from .storage import Store
from .timeutil import MARKET_CLOSE, is_market_open, now_ist

log = logging.getLogger(__name__)


class Agent:
    def __init__(self, cfg: Config, provider: OptionChainProvider, store: Store, notifier: TelegramNotifier):
        self.cfg = cfg
        self.provider = provider
        self.store = store
        self.notifier = notifier
        self.predictor = Predictor.load_if_exists(cfg.model_path)
        self._expiry: tuple[date, date] | None = None  # (for_day, expiry)
        self._last_summary: datetime | None = None
        self._last_alert_label: str | None = None
        self._retrained_on: date | None = None
        self._error_streak = 0

    # ---- one cycle -------------------------------------------------------
    def _expiry_for(self, today: date) -> date:
        if not self._expiry or self._expiry[0] != today:
            self._expiry = (today, self.provider.nearest_expiry(today))
        return self._expiry[1]

    def tick(self, force_summary: bool = False) -> Prediction | None:
        now = now_ist()
        expiry = self._expiry_for(now.date())
        snap = self.provider.option_chain(expiry)
        feats = snapshot_features(snap)
        self.store.save(snap, feats)
        log.info("snapshot %s spot=%.2f pcr=%.2f", snap.timestamp.strftime("%H:%M:%S"), snap.spot, feats["pcr_oi"])

        pred = None
        if self.predictor:
            today = self.store.load_features(since=now.date())
            pred = self.predictor.predict_latest(today)
            self.store.save_prediction(snap.timestamp, pred.label, pred.proba, pred.trained_at)

        self._maybe_alert(pred, feats, expiry, now)
        if force_summary or self._summary_due(now):
            note = ""
            if not self.predictor:
                note = (f"Model not trained yet — collecting data ({self.store.count()} / "
                        f"{self.cfg.min_training_rows} snapshots).")
            elif not self.predictor.report.has_edge:
                note = "Model has not beaten the naive baseline out-of-sample yet; treat its call as noise."
            self.notifier.send(format_summary(feats, expiry.isoformat(), pred, note))
            self._last_summary = now
        return pred

    def _summary_due(self, now: datetime) -> bool:
        return self._last_summary is None or \
            now - self._last_summary >= timedelta(minutes=self.cfg.summary_every_minutes)

    def _maybe_alert(self, pred: Prediction | None, feats: dict, expiry: date, now: datetime) -> None:
        if pred is None or not self.predictor.report.has_edge:
            return
        strong = pred.label != "flat" and pred.confidence >= self.cfg.min_alert_confidence
        if strong and pred.label != self._last_alert_label:
            self.notifier.send(
                f"⚡ Signal change: {ARROWS[pred.label]} over next {pred.horizon_minutes} min "
                f"({pred.confidence:.0%} confidence)\n\n" + format_summary(feats, expiry.isoformat(), pred)
            )
            self._last_summary = now
        if strong or pred.label == "flat":
            self._last_alert_label = pred.label if strong else None

    # ---- end of day ------------------------------------------------------
    def retrain(self) -> None:
        raw = self.store.load_features()
        try:
            report = train(raw, self.cfg.horizon_minutes, self.cfg.flat_threshold_pct,
                           self.cfg.model_path, self.cfg.min_training_rows, self.cfg.min_alert_confidence)
        except ValueError as e:
            log.info("Retrain skipped: %s", e)
            self.notifier.send(f"📊 End of day: {self.store.count()} snapshots stored. Retrain skipped: {e}")
            return
        self.predictor = Predictor(self.cfg.model_path)
        self.notifier.send("📊 Model retrained after close\n" + report.summary())

    # ---- main loop -------------------------------------------------------
    def run_forever(self) -> None:
        log.info("Agent started (provider=%s, poll=%ss)", self.provider.name, self.cfg.poll_seconds)
        while True:
            now = now_ist()
            if is_market_open(now):
                try:
                    self.tick()
                    self._error_streak = 0
                except (ProviderError, OSError, ValueError, KeyError) as e:
                    self._error_streak += 1
                    log.error("tick failed (%d in a row): %s", self._error_streak, e)
                    if self._error_streak in (1, 10):
                        self.notifier.send(f"⚠️ Data fetch failing: {e}")
            elif now.weekday() < 5 and now.time() > MARKET_CLOSE and self._retrained_on != now.date():
                self._retrained_on = now.date()
                self._last_summary = None
                self._last_alert_label = None
                self.retrain()
            time.sleep(self.cfg.poll_seconds)
