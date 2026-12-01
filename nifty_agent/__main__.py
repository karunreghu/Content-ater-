"""Command-line entry point: python -m nifty_agent <command>"""
from __future__ import annotations

import argparse
import logging
import sys

from .config import Config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nifty_agent", description="Nifty options monitor and predictor")
    parser.add_argument("--env", default=".env", help="path to .env file (default: .env)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="monitor continuously during market hours (main mode)")
    sub.add_parser("once", help="fetch one snapshot now and print/send a summary")
    sub.add_parser("train", help="train the model on all collected snapshots")
    sub.add_parser("status", help="show collected-data and model status")
    sub.add_parser("test-telegram", help="send a test Telegram message")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = Config.from_env(args.env)

    # Imports are deferred so `status`/`train` don't need provider credentials.
    from .notifier import TelegramNotifier
    from .storage import Store

    store = Store(cfg.db_path)
    notifier = TelegramNotifier(cfg.telegram_bot_token, cfg.telegram_chat_id)

    if args.cmd == "test-telegram":
        notifier.send("✅ Nifty agent can reach this chat.")
        return 0

    if args.cmd == "status":
        from .model import Predictor
        print(f"Snapshots stored: {store.count()} in {cfg.db_path}")
        p = Predictor.load_if_exists(cfg.model_path)
        print("Model: " + (f"trained {p.trained_at}\n{p.report.summary()}" if p else "not trained yet"))
        return 0

    if args.cmd == "train":
        from .model import train
        try:
            report = train(store.load_features(), cfg.horizon_minutes, cfg.flat_threshold_pct,
                           cfg.model_path, cfg.min_training_rows, cfg.min_alert_confidence)
        except ValueError as e:
            print(f"Cannot train: {e}", file=sys.stderr)
            return 1
        print(report.summary())
        return 0

    from .agent import Agent
    from .providers import ProviderError, make_provider
    try:
        agent = Agent(cfg, make_provider(cfg), store, notifier)
        if args.cmd == "once":
            agent.tick(force_summary=True)
        else:
            agent.run_forever()
    except ProviderError as e:
        print(f"Provider error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
