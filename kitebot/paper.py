"""Daily paper-trading run (pretend money, no orders).  python -m kitebot.paper --help

Runs after the close. Safe to run repeatedly: a day is processed once.
All settings come from .env (see kitebot/config.py).
Testing only: --no-telegram prints instead of sending; --force runs before 15:45 IST.
"""
import argparse
import os
import sys
from datetime import date, timedelta

from . import config, data, rules as rules_mod, telegram, universe
from .indicators import market_ok_series
from .kite import get_kite
from .portfolio import load_state, pick, save_state
from .settings import DATA_DIR, NotLoggedIn, now_ist

STATE_FILE = os.path.join(DATA_DIR, "paper_state.json")
HISTORY_DAYS = 400   # calendar days of candles: enough for ~6-month indicators


def inr(x: float) -> str:
    """Indian digit grouping: 102340 -> 1,02,340."""
    s = f"{abs(round(x)):d}"
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = ",".join([head[max(0, i - 2):i] for i in range(len(head), 0, -2)][::-1])
        s = f"{head},{tail}"
    return ("-" if x < 0 else "") + s


def format_message(day: str, ev: list, state, rules, market_ok: bool, index_close: float | None = None) -> str:
    of = lambda kind: pick(ev, kind)
    lines = [f"📄 Paper {day} · ₹{inr(state.equity)} ({state.equity / rules.capital - 1:+.1%}) · "
             f"{len(state.positions)}/{rules.slots} slots"]
    if of("bought"):
        lines.append("Bought: " + ", ".join(
            f"{e['qty']} {e['symbol']} @ {e['price']:,.2f}"
            + (f" (stop {e['stop']:,.2f})" if e.get("stop") else "") for e in of("bought")))
    if of("sold"):
        lines.append("Sold: " + ", ".join(
            f"{e['symbol']} @ {e['exit']:,.2f} ({e['gross_pct']:+.1%}, {e['reason']})" for e in of("sold")))
    nxt = [f"SELL {e['symbol']}" for e in of("sell_next")] + [f"BUY {e['symbol']}" for e in of("buy_next")]
    if nxt:
        lines.append("Tomorrow: " + " · ".join(nxt))
    for e in of("skipped"):
        lines.append(f"Skipped {e['symbol']}: {e['why']}")
    lines += rules_mod.extra_lines(ev, rules, market_ok)
    if len(lines) == 1:
        lines.append("No changes today.")
    start = state.memo.get("start")
    if start and index_close:          # second line: are we beating just holding the index?
        lines.insert(1, f"Since {start['day']}: {state.equity / rules.capital - 1:+.1%} · "
                        f"Nifty 500: {index_close / start['index'] - 1:+.1%}")
    return "\n".join(lines)


def run(today: date, c: config.Config | None = None, kite_factory=get_kite, send=telegram.send,
        state_file: str = STATE_FILE) -> str:
    """Returns 'done' | 'already' | 'holiday' | 'waiting'."""
    c = c or config.load()
    strat, rules, p = c.strat, c.rules, c.p
    day = today.isoformat()
    state = load_state(state_file, rules.capital)
    if state.last_processed_date == day:
        return "already"
    try:
        kite = kite_factory()
    except NotLoggedIn:
        folder = os.path.dirname(os.path.abspath(state_file))
        os.makedirs(folder, exist_ok=True)
        marker = os.path.join(folder, f"waiting-{day}")
        if not os.path.exists(marker):
            send("📄 Paper run is waiting for today's Kite login (tap the Telegram button).")
            open(marker, "w").close()
        return "waiting"

    industries = universe.load_universe(c.universe)
    index_df, frames = data.refresh_universe(kite, industries, today - timedelta(days=HISTORY_DAYS),
                                             today, only_if_traded=day)
    if frames is None:
        return "holiday"
    if hasattr(strat, "prepare"):
        frames = strat.prepare(frames, p)
    rows = {}
    for sym, df in frames.items():
        ind = strat.add_indicators(df, p)
        if len(ind) and ind.index[-1] == day:
            rows[sym] = next(ind.tail(1).itertuples())
    market_ok = bool(market_ok_series(index_df, rules.market_sma).iloc[-1])
    ev = rules_mod.step(state, day, rows, industries, market_ok, rules, strat, p)
    index_close = float(index_df["close"].iloc[-1])
    state.memo.setdefault("start", {"day": day, "index": index_close})    # first paper day: the yardstick
    state.last_processed_date = day
    save_state(state, state_file)
    send(format_message(day, ev, state, rules, market_ok, index_close))
    return "done"


def main(argv=None):
    p = argparse.ArgumentParser(description="Daily paper-trading run.")
    p.add_argument("--no-telegram", action="store_true", help="print instead of sending")
    p.add_argument("--force", action="store_true", help="run even before 15:45 IST")
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # Windows console + emoji
    now = now_ist()
    if (now.hour, now.minute) < (15, 45) and not a.force:
        sys.exit("Market not closed yet: run after 15:45 IST (today's candle must be final).")
    send = print if a.no_telegram else telegram.send
    try:
        print(run(now.date(), send=send))
    except Exception as e:
        send(f"⚠️ Paper run failed: {type(e).__name__}: {e}")
        raise


if __name__ == "__main__":
    main()
