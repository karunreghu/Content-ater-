# Nifty Options Agent

Monitors the NIFTY 50 option chain during market hours. It computes the usual options-desk
signals, trains an ML model on the snapshots it collects, and pushes alerts and short-horizon
direction predictions to Telegram.

> **Read this first.** Short-term index direction is close to a coin flip, and no model makes
> it reliably predictable. This agent is built to be honest about that. It measures its own
> out-of-sample accuracy against a naive baseline, and it **does not send directional alerts
> until it beats that baseline**. It is not investment advice, and it does not place trades.

## What it does

Every `POLL_SECONDS` (default 3 min), between 09:15 and 15:30 IST on weekdays, the agent does the following:

1. It fetches the nearest-expiry Nifty option chain from **Upstox** or **Dhan**.
2. It computes these signals:
   - PCR by OI (whole chain and near-ATM), and PCR by volume
   - Net OI change (put build-up vs call build-up)
   - Max pain, and its distance from spot
   - Call OI wall (resistance) and put OI wall (support)
   - ATM IV, IV skew (98% put vs 102% call), and the straddle-implied move
   - Spot momentum, and intraday changes in PCR, IV and skew
3. It stores the snapshot (features plus the raw strike-level chain) in SQLite at `data/nifty.db`.
4. It predicts **UP / FLAT / DOWN over the next `HORIZON_MINUTES`** (default 30) once a model exists.
5. It messages Telegram:
   - a summary every `SUMMARY_EVERY_MINUTES`
   - an immediate alert when the model's call flips to UP or DOWN with at least `MIN_ALERT_CONFIDENCE`. It does this only if the model has a proven edge.
6. **After the close it retrains** on all the history and sends you the evaluation report.

### How the model works

- **Label:** the Nifty spot return `HORIZON_MINUTES` ahead. A move within ±`FLAT_THRESHOLD_PCT`% counts as FLAT. Labels never span an overnight gap.
- **Model:** a shallow, regularised gradient-boosted tree classifier (scikit-learn), using class-balanced weights.
- **Evaluation:** 5-fold walk-forward cross-validation, so the model is always trained on the past and tested on the future. It is compared against "always predict the most common class".
- **Gate:** directional alerts are enabled only when CV accuracy beats that baseline by at least 2 points.
- **Data needed:** neither Upstox nor Dhan provides historical option-chain snapshots, so the agent has to **collect its own history**. The first training needs `MIN_TRAINING_ROWS` labelled snapshots, which defaults to 1500 (about 2.5 weeks at 3-minute polling). Until then you still get the signal summaries.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # then fill in credentials
```

**Broker API**
- **Upstox:** create an app at <https://account.upstox.com/developer/apps> and generate an access token.
  It **expires every day** at about 03:30 IST, so update `UPSTOX_ACCESS_TOKEN` each morning before the open.
- **Dhan:** on web.dhan.co, go to Profile → *DhanHQ Trading APIs*, then copy your Client ID and generate an access token
  (valid up to 30 days). Set `PROVIDER=dhan`.

**Telegram**
1. Message `@BotFather` and send `/newbot`. Copy the token into `TELEGRAM_BOT_TOKEN`.
2. Send any message to your new bot. Then open `https://api.telegram.org/bot<TOKEN>/getUpdates`
   and copy `chat.id` into `TELEGRAM_CHAT_ID`.
3. Run `python -m nifty_agent test-telegram` to check it.

## Usage

```bash
python -m nifty_agent once           # one snapshot now + summary (good first test, run in market hours)
python -m nifty_agent run            # main mode: monitor all day, retrain after close
python -m nifty_agent status         # data collected + current model's evaluation
python -m nifty_agent train          # retrain manually
```

Run it somewhere that stays on all day, such as a small VPS, a Raspberry Pi, or an always-on PC. You can use
`tmux`, `systemd`, or Docker. Sample systemd unit:

```ini
[Unit]
Description=Nifty options agent
After=network-online.target

[Service]
WorkingDirectory=/opt/nifty-agent
ExecStart=/opt/nifty-agent/.venv/bin/python -m nifty_agent run
Restart=always

[Install]
WantedBy=multi-user.target
```

## Sample Telegram summary

```
NIFTY 24,182.40  |  expiry 2026-12-08
PCR (OI): 1.12  near-ATM: 1.27  vol: 0.94
Max pain: 24,150 (-0.13%)
Resistance (call OI wall): 24,300  |  Support (put OI wall): 24,000
ATM IV: 11.8  skew: +2.1  straddle-implied move: ±0.71%

Model (30 min): 🟢 UP  58%  [↓17% ·25% ↑58%]

Not investment advice. Model output is probabilistic.
```

## Layout

```
nifty_agent/
  providers/   upstox.py, dhan.py -> common ChainSnapshot format
  features.py  PCR, max pain, OI walls, IV, skew, momentum
  model.py     labelling, walk-forward training, prediction, edge gate
  storage.py   SQLite (snapshots, raw chains, predictions)
  notifier.py  Telegram + message formatting
  agent.py     polling loop, alerting, end-of-day retrain
tests/         unit tests incl. mocked Upstox/Dhan responses
```

## Limitations

- Exchange holidays aren't in a calendar. On a holiday the agent polls stale data, so stop it or let it idle.
- The Upstox and Dhan response parsing follows their v2 API docs. The tests use mocked responses, so run `once` during
  market hours to confirm it works against your live account.
- Option-chain signals are mostly *positioning* information. Accuracy that beats the baseline in CV can still lose money after costs.
