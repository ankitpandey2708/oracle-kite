# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Personal trading kit for Zerodha Kite Connect on Indian stocks (NSE). Two halves:

1. **Static-IP plumbing**: Kite only accepts API calls from a whitelisted IP, so all Kite traffic goes
   through an Oracle Cloud (Always Free) Ubuntu server. The laptop reaches Kite via an SSH SOCKS tunnel;
   the server calls Kite directly. A Telegram bot on the server sends a daily tap-to-login button and
   stores the day's access token (valid until 06:00 IST next day).
2. **Strategy research**: backtest swing strategies on daily candles (Nifty 500), and a daily
   pretend-money "paper" run on the server that reports to Telegram. **No real orders are placed anywhere.**

README.md is the full setup guide (Oracle account → server → Kite app → Telegram → strategies).

## Commands

Windows laptop, Python 3.14, run from the repo root. Every module runs as `python -m kitebot.<name>`.

```
python -m kitebot.tunnel      # keep open: SOCKS tunnel 127.0.0.1:1080 -> server (needed for Kite)
python -m kitebot.kite        # check: exit IP matches whitelist, today's login OK
python -m kitebot.backtest    # replay the strategy configured in .env; prints report, writes data/backtest_trades.csv
python -m kitebot.research    # pick a strategy setup without overfitting (skips if nothing changed)
python -m kitebot.paper --no-telegram --force   # one paper run by hand (normally a server timer)
```

**All strategy settings come only from `.env`** (no command-line options; this was a deliberate choice).
A setting's name in capitals: `STRATEGY=alert`, `UNIVERSE=nifty50`, `START=2015-01-01`,
any `rules.Rules` field (`SLOTS=10`), or any field of the chosen strategy's `Settings` (`RSI_LOW=50`).
`.env.example` lists them all. Unknown names stop the run. To try a setting without editing `.env`,
set it in the process environment (real env wins over `.env`): `STRATEGY=alert SLOTS=10 python -m kitebot.backtest`.

There is no test suite (removed on purpose). Refactors are verified by running the same backtests before
and after and requiring identical trades/final equity (e.g. MACD default = 539 trades, Rs 77,567;
momentum = 138 trades, Rs 1,27,936).
The MACD PDF reports every signal as its own trade (~9,324 trades, 31.9% win rate); reproduce that with
`CAPITAL=1000000000000 SLOTS=1000000 MIN_TURNOVER=0 MARKET_FILTER=false INDUSTRY_CAP=false DRAWDOWN_RULES=false`
(ours: 9,644 trades, 31.8%; ignore the rupee figures in that mode).

## Architecture

`kitebot/` is one namespace package (no top-level `__init__.py`); `deploy/` is server setup only.

- **`settings.py`** loads `.env` into `os.environ` at import (supports ` # comment` after values) and holds
  paths (`data/`), `ON_SERVER` (`KITEBOT_SERVER=1`, set by `install.sh`), `now_ist()`, `log()`, token validity.
  Kept free of trading imports because the server's login bot uses it.
- **`kite.py` `get_kite()`**: on the laptop, checks the tunnel's exit IP and fetches today's token from the
  server over SSH; on the server, reads `data/access_token.json` directly.
- **`login_bot.py`** (server, systemd `kite-login`): HTTPS callback behind Caddy (`/kite/callback`, sslip.io
  hostname) + Telegram long-poll bot (`/login`, `/status`). The API secret never leaves the server.
- **Data**: `data.py` caches Kite daily candles in `data/candles/<SYMBOL>.csv` (`refresh_universe` skips stock
  downloads on holidays); `delivery.py` caches delivery % per day in `data/delivery/` from NSE's MTO archive
files (back to the 2000s; a 404 day is cached as an empty file);
  `universe.py` loads `data/<name>.csv` stock lists and defines `RANKERS`.
- **Engine**: `rules.py` = shared money rules (`Rules`: slots, charges, drawdown half-size/halt, market/
  breadth/sector/warning filters, grouped as `FACTS`, `SAFETY`, `FILTERS`, `TWEAKS`) + `step()`, the one daily loop every strategy goes through (fill orders at
  open → stops → trail → strategy exit → account checks → filtered, ranked buy scan). `portfolio.py` =
  cash/positions/trades bookkeeping and JSON state. `indicators.py` = shared maths (`base_columns` adds the
  columns `rules.step` and rankers need). `config.py` turns `.env` into `(strategy module, Rules, Settings)`.
- **Strategies** (`kitebot/strategies/<name>.py`) only say *when* to buy/sell: a `Settings` dataclass (must have
  `stop_pct`, `trail_ratio`, `min_history`, `ranking`), `add_indicators(df, p)`, `entry(r, p)`, `exit(r, p)`,
  optional `prepare(frames, p)` (extra data sources, or cross-stock comparisons like sharpe's monthly top-20).
  Field names must not clash with `Rules` fields (both share one `.env` namespace).
  `macd` comes from the user's local PDF; `momentum`, `alert`, `sharpe`, `volume`, `dip` were derived from
  github.com/Paintedstork28/nse-stock-screener (whose Supertrend is buggy; ours in `indicators.py` is fixed).
  `random_buys` is the luck baseline; its `INDICATOR_FREE` fields (seed, chance) don't change indicators,
  so research reuses one panel across dice rolls.
- **`backtest.py`** builds a `{date: {symbol: row}}` panel and calls `rules.step` per index day; auto-fetches
  missing candles from Kite (history before `START` minus 273 days warm-up, or new days) and falls back to saved
  candles if the tunnel is down. **`paper.py`** does one day with persisted state (`data/paper_state.json`;
`memo["start"]` holds the first day and index close for the since-start vs Nifty 500 line).
- **`research.py`**: choose on the first 60% of usable history (every strategy x every on/off mix of `FILTERS`,
  score = CAGR / max(drawdown, 5%), min 30 trades), check the top 3 with ±20% nudges of `TWEAKS` + strategy
  numbers and 20 `random_buys` rolls, then test once on the last 40%. Constants live in code on purpose
  (not `.env`). 3 worker processes (~1.2 GB each). `data/research_lock.json` records the pick and test count;
  `data/research_last.json` holds a fingerprint (result-deciding code, stock list, `.env` facts/safety) and the
  verdict, so a rerun with nothing changed just prints it. Current pick: sharpe + sector + warnings (barely passed).

## Server

Server user `ubuntu`, code in `~/kitebot` (venv inside). `deploy/install.sh` (re-runnable; `--paper` also enables
the paper timer) installs Caddy, systemd units from `deploy/systemd/`, and appends `PUBLIC_URL`/`KITEBOT_SERVER`
to the server `.env`. Timers: login reminder 09:05 IST Mon–Fri; paper run hourly 16–20 IST Mon–Fri (enabled;
server `.env` has `STRATEGY=sharpe`, `SECTOR_FILTER=true`, `AVOID_WARNINGS=true`).
Code sync: `tar czf - --exclude=__pycache__ kitebot deploy | ssh -i ~/.ssh/oracle_kite ubuntu@<VPS_IP> "tar xzf - -C kitebot && sudo systemctl restart kite-login"`.
NSE's `www.nseindia.com/api/*` blocks plain `requests` (curl_cffi with Chrome impersonation gets through; not
used in kitebot yet); `nsearchives.nseindia.com` files work with plain `requests` from laptop and server.

## Conventions

- Work on `main`; the user commits and pushes themselves.
- `MACD_Crossover_Strategy_Rules.pdf` stays local (gitignored); never commit it. `data/*` is gitignored except
  `nifty500.csv`, `nifty50.csv`, `research_last.json`, `research_lock.json`.
- Never print `.env` values (API secret, bot token).
- Backtests use today's Nifty 500 list (survivorship bias); say so when reporting results.
