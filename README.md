# oracle-kite

Static IP for Zerodha Kite API orders (SEBI requirement) using a free Oracle Cloud server,
plus a Telegram button for the daily Kite login.

```
PC (your code) ──SSH tunnel──► Oracle server (static IP) ──► Kite API
09:05 Telegram [Log in] ──► Kite login ──► server saves token ──► get_kite() on PC
```

```
kitebot/      all code (one Python package; run modules with python -m kitebot.<name>)
  settings.py   .env, paths, Indian time, login validity     kite.py      get_kite()
  telegram.py   messages                                     tunnel.py    laptop SSH tunnel
  login_bot.py  server: Telegram login button + callback
  data.py delivery.py universe.py           prices, delivery %, stock lists
  rules.py config.py portfolio.py indicators.py   shared trading engine
  backtest.py paper.py research.py          replay history / daily pretend run / pick a setup
  strategies/   one file per strategy: macd momentum alert sharpe volume dip random_buys
deploy/       create_vps.py, install.sh, systemd/, Caddyfile.template
```

Cost: ₹0 (Oracle Always Free). Needs: Windows PC, Python 3.10+, credit card, Zerodha account.

---

## 1. Oracle account

1. Sign up at https://www.oracle.com/cloud/free/. **Home region: India West (Mumbai)**. Can't be changed later.
2. Billing → **Upgrade to Pay As You Go**. Still ₹0 within Always Free limits; avoids "Out of capacity" and idle reclamation.
3. Billing → Budgets → create a ₹100/month budget with an alert at 1 %.

Always Free: 4 ARM cores + 24 GB RAM, 2 AMD micro VMs, 200 GB disk, 10 TB egress/month.

## 2. Oracle API key

```powershell
mkdir $HOME\.oci
openssl genrsa -out $HOME\.oci\oci_api_key.pem 2048
openssl rsa -pubout -in $HOME\.oci\oci_api_key.pem -out $HOME\.oci\oci_api_key_public.pem
```

Console → profile → **My profile → Tokens and keys → Add API key → Paste a public key**
(contents of `oci_api_key_public.pem`). Copy the config preview it shows into
`$HOME\.oci\config` and set `key_file=C:/Users/<you>/.oci/oci_api_key.pem`.

New keys can return `401` for a few minutes.

## 3. Create the server

```powershell
ssh-keygen -t ed25519 -f $HOME\.ssh\oracle_kite -N ""
icacls "$HOME\.ssh\oracle_kite" /inheritance:r /grant:r "${env:USERNAME}:F"
python -m pip install oci
python deploy/create_vps.py
```

Tries A1.Flex (1 OCPU/6 GB), then E2.1.Micro, every 90 s until capacity is free. Creates or fixes
the network (VCN, gateway, route, ports 22/80/443). Prints the **public IP**. Safe to re-run.

The IP survives reboot and stop/start. It is lost only if the server is terminated.

## 4. Kite app

https://developers.kite.trade → Create new app:

| Field | Value |
|---|---|
| Type | Personal (orders only) or Connect (adds quotes, ticks, historical) |
| Redirect URL | `https://<ip-with-dashes>.sslip.io/kite/callback` (printed by `deploy/install.sh`, step 6) |
| Postback URL | empty |

Then **IP Whitelist** → server IP → Save. The whitelist can be changed once a week.

## 5. PC setup

```powershell
python -m pip install kiteconnect "requests[socks]" pandas
copy .env.example .env
notepad .env
```

```ini
VPS_IP=203.0.113.10
KITE_API_KEY=...
KITE_API_SECRET=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```

## 6. Tap-to-login (Telegram)

Kite tokens expire at 06:00 daily, and Zerodha requires a manual login. Automated
password/TOTP login is against Kite's terms. This sends you a button instead and handles the rest.

1. Telegram → @BotFather → `/newbot` → put the token in `.env` → open your bot and press **Start**.
2. Install on the server (run again after any code change):

```powershell
$S = "ubuntu@<VPS_IP>"; $K = "$HOME\.ssh\oracle_kite"
ssh -i $K $S "mkdir -p kitebot/data"
scp -i $K -r kitebot deploy .env "${S}:kitebot/"
ssh -i $K $S "bash kitebot/deploy/install.sh"
```

`install.sh` sets up Caddy (HTTPS on sslip.io), the firewall, the login bot service, and a timer for
09:05 IST on weekdays. It prints the Redirect URL for step 4.

3. Chat ID, if not set yet:

```powershell
ssh -i $K $S "cd kitebot && venv/bin/python -m kitebot.login_bot chatid"
```

Add it to `.env` as `TELEGRAM_CHAT_ID=...`, then run
`scp -i $K .env "${S}:kitebot/"`, `ssh -i $K $S "bash kitebot/deploy/install.sh"`.

4. Test: `ssh -i $K $S "cd kitebot && venv/bin/python -m kitebot.login_bot notify morning"`, tap the button and log in.

Bot commands: `/login`, `/status`. Only your chat ID is answered.

## 7. Daily use

1. Tap **Log in to Kite** in Telegram (sent at 09:05 unless you already logged in; or send `/login` any time).
2. `python -m kitebot.tunnel` (keep it open; it reconnects by itself).
3. Your own code:

```python
from kitebot.kite import get_kite
kite = get_kite()   # key from .env, today's token from server, exit IP checked
kite.place_order(variety=kite.VARIETY_REGULAR, exchange=kite.EXCHANGE_NSE, tradingsymbol="INFY",
                 transaction_type=kite.TRANSACTION_TYPE_BUY, quantity=1, product=kite.PRODUCT_CNC,
                 order_type=kite.ORDER_TYPE_LIMIT, price=1500)
```

Check: `python -m kitebot.kite` should print the server IP and `Today's Kite login: OK`.

## 8. Strategies: backtest and paper trading

Pretend money only (Rs 1 lakh, 5 slots). **No real orders.**

- `kitebot/strategies/<name>.py`: **when** to buy and sell. `macd` (your PDF); `momentum`, `alert`,
  `sharpe`, `volume`, `dip` (from the nse-stock-screener repo); `random_buys` (dice rolls, the
  yardstick research compares against). Interface: `kitebot/strategies/__init__.py`.
- `kitebot/rules.py`: **how much, how many, whether to buy at all**, the same for every strategy.
  Its settings come in four groups: facts (capital, charges), safety (drawdown, market filter),
  buy filters (breadth, sector, warnings) and tweaks (slots, breadth minimum).

Backtests use today's Nifty 500 list, so stocks that dropped out are missing (results look better than reality).

### Settings: only in `.env`

Every setting lives in `.env`, on the laptop and on the server; there are no command-line options.
`.env.example` lists them all with their defaults (a missing line means the default). Examples:

```
STRATEGY=alert          # which strategy
UNIVERSE=nifty50        # which stock list (data/<name>.csv)
START=2015-01-01        # backtest start; missing prices are fetched from Kite
SLOTS=10                # shared rule (kitebot/rules.py); each stock gets 1/10 of the account
RSI_LOW=50              # the chosen strategy's own number (its file's Settings)
```

A misspelt name stops the run and lists the valid names. Each run prints what `.env` changed.

### Commands

| Command | What it does |
|---|---|
| `python -m kitebot.tunnel` | Keep open; needed for anything that talks to Kite |
| `python -m kitebot.backtest` | Replay the strategy in `.env` over history; fetches missing prices from Kite (or uses saved ones if the tunnel is off) |
| `python -m kitebot.research` | Try every strategy x filter mix on the first 60% of history, check the best for fragile numbers and luck (vs `random_buys`), test the pick once on the last 40%. Skips and repeats the last verdict if nothing changed |
| `python -m kitebot.paper --no-telegram --force` | One paper run by hand (the server does this daily) |

`.env` lines that are not strategy settings:

| Line | What | Used on |
|---|---|---|
| `KITE_API_KEY`, `KITE_API_SECRET` | Kite app keys | both |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram bot | both |
| `VPS_IP` | server address | laptop |
| `VPS_USER`, `SSH_KEY`, `LOCAL_PORT` | leave as they are | laptop |
| `PUBLIC_URL`, `KITEBOT_SERVER` | written by `install.sh`, not by you | server |

### Daily paper run on the server

Mon-Fri at 16:00 IST (prices are final after the 15:30 close); hourly retries until 20:00 do nothing once
a day is done. Uses the settings in the server's `.env` (now: `STRATEGY=sharpe`, `SECTOR_FILTER=true`,
`AVOID_WARNINGS=true`, research's pick). Needs that morning's Kite login. After step 6:

```powershell
scp -i $K data/nifty500.csv "${S}:kitebot/data/"
ssh -i $K $S "bash kitebot/deploy/install.sh --paper"
```

Each trading day you get a Telegram summary with the change since the start vs Nifty 500. Log: `ssh -i $K $S "journalctl -u kitebot-paper -n 40 --no-pager"`.
Start over with fresh Rs 1 lakh: `ssh -i $K $S "rm kitebot/data/paper_state.json"`.

## Troubleshooting

| Error | Fix |
|---|---|
| `401 NotAuthenticated` (OCI) | New API key, wait a few minutes. Script retries. |
| `Out of capacity` / `429` | Script retries. Pay As You Go helps. |
| ssh `port 22 timed out` | Re-run `deploy/create_vps.py` (fixes route/ports). |
| ssh `UNPROTECTED PRIVATE KEY FILE` | Run the `icacls` line from step 3. |
| `Tunnel not reachable on 127.0.0.1:1080` | Start `python -m kitebot.tunnel`. |
| `Traffic exits from X` | Wrong `VPS_IP`, or port 1080 in use (set `LOCAL_PORT`). |
| `Not logged in to Kite today` | Tap the Telegram button or send `/login`. |
| Callback page "Login failed" | Redirect URL must match `deploy/install.sh` output exactly. |
| No 09:05 message | `systemctl list-timers 'kite-login*'`, `journalctl -u kite-login -n 30`. Weekends are skipped; NSE holidays are not. |
| Order rejected for IP | Server IP not saved in the Kite whitelist. |
| Order rejected for price | Limit outside the circuit band. |

## Secrets (never commit)

`~/.oci/oci_api_key.pem`, `~/.ssh/oracle_kite`, `.env`, server `~/kitebot/.env` and `~/kitebot/data/access_token.json`.

## Files

| Path | Purpose |
|---|---|
| `kitebot/settings.py` | `.env`, paths, Indian time, "is today's login valid" |
| `kitebot/kite.py` | `get_kite()`: laptop via the tunnel (exit IP checked), server direct |
| `kitebot/telegram.py` | Send Telegram messages |
| `kitebot/tunnel.py` | Laptop: SSH SOCKS tunnel on `127.0.0.1:1080`, auto-reconnects |
| `kitebot/login_bot.py` | Server: Kite callback + Telegram login bot |
| `kitebot/data.py`, `universe.py` | Price download + cache (Kite); stock lists and ranking |
| `kitebot/delivery.py` | NSE delivery % download + cache from NSE archive files (used by `volume`, `dip`) |
| `kitebot/portfolio.py`, `indicators.py` | Cash/positions/trades bookkeeping; shared indicator maths |
| `kitebot/backtest.py`, `paper.py` | Test a strategy on past prices; daily pretend-money run |
| `kitebot/rules.py` | Money rules, filters and the daily loop shared by all strategies |
| `kitebot/config.py` | Turns `.env` into strategy + rules + settings; stops on unknown names |
| `kitebot/research.py` | Picks a strategy setup without overfitting; saves `data/research_last.json`, `research_lock.json` |
| `kitebot/strategies/*.py` | One file per strategy, buy/sell rules only: macd, momentum, alert, sharpe, volume, dip, random_buys |
| `deploy/create_vps.py` | Create the Always Free VM and its network, retrying until capacity is free |
| `deploy/install.sh` | Server setup: Caddy, firewall, venv, systemd (`--paper` adds the daily run) |
| `deploy/systemd/`, `deploy/Caddyfile.template` | Used by `install.sh` |
