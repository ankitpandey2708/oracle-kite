"""Money rules and filters shared by every strategy, and the daily loop that applies them.

A strategy file (kitebot/strategies/<name>.py) only says WHEN to buy and sell.
Everything about HOW MUCH, HOW MANY and WHETHER TO BUY AT ALL lives here, in Rules.
Change any of it in .env: the name in capitals, e.g. SLOTS=10.
"""
from dataclasses import dataclass

from .portfolio import buy, mark_to_market, pick, sell, shares_for
from .universe import rank


@dataclass(frozen=True)
class Rules:
    # 1. Facts about the account and broker (reality, never tuned)
    capital: float = 100_000.0
    charge_per_side: float = 0.0015    # 0.3% per round trip
    min_turnover: float = 1e8          # Rs 10 crore average daily turnover (20 days)
    # 2. Safety rules (protect money, never tuned)
    industry_cap: bool = True          # max 1 position per industry
    drawdown_rules: bool = True
    half_size_dd: float = 0.10         # 10% below peak: half-size buys
    halt_dd: float = 0.15              # 15% below peak: no buys ...
    halt_pause_days: int = 21          # ... for 21 trading days, then resume at half size
    market_filter: bool = True         # no buys while the Nifty 500 is below its average ...
    market_sma: int = 50               # ... over this many days
    big_move: float = 0.35             # one-day move that triggers a "check this stock" alert
    # 3. Buy filters from the screener (on/off; research tries every mix)
    breadth_filter: bool = False       # no buys while few stocks are above their 200-day average ...
    sector_filter: bool = False        # buy only in industries up over 1, 3 and 6 months
    avoid_warnings: bool = False       # skip death cross / below all averages (Warning Signs)
    # 4. Number tweaks (research only nudges these, plus each strategy's own numbers)
    slots: int = 5                     # most stocks held at once; each gets 1/slots of the account
    breadth_min: float = 0.40          # ... under 40% (screener's Sector Map: <40% weak)


# The four groups, by field name. kitebot/research.py reads these; .env.example follows them.
FACTS = ("capital", "charge_per_side", "min_turnover")
SAFETY = ("industry_cap", "drawdown_rules", "half_size_dd", "halt_dd", "halt_pause_days",
          "market_filter", "market_sma", "big_move")
FILTERS = ("breadth_filter", "sector_filter", "avoid_warnings")
TWEAKS = ("slots", "breadth_min")     # every strategy Settings number is a tweak too


def trail_stop(entry, highest_close, current_stop, stop_pct, ratio) -> float:
    """Stop starts stop_pct below the buy price and rises by `ratio` of the gain so far."""
    return max(current_stop, entry * (1 - stop_pct) + ratio * (highest_close - entry))


def breadth(rows: dict, industries: dict) -> float:
    """Share of stocks above their 200-day average."""
    known = [r.close > r.sma200 for s, r in rows.items() if s in industries and r.sma200 == r.sma200]
    return sum(known) / len(known) if known else 1.0


def green_industries(rows: dict, industries: dict) -> set:
    """Industries whose stocks are up on average over 1, 3 and 6 months."""
    by = {}
    for s, r in rows.items():
        if s in industries:
            by.setdefault(industries[s], []).append(r)
    mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")
    return {ind for ind, rs in by.items()
            if all(mean([getattr(r, k) for r in rs if getattr(r, k) == getattr(r, k)]) > 0
                   for k in ("ret21", "ret63", "mom126"))}


def warning(r) -> bool:
    """Death cross state, or below all of the 20/50/100/200-day averages."""
    return bool(r.sma50 < r.sma200 or
                (r.close < r.sma20 and r.close < r.sma50 and r.close < r.sma100 and r.close < r.sma200))


def step(state, day: str, rows: dict, industries: dict, market_ok: bool,
         rules: Rules, strat, p) -> list:
    """One trading day: fill yesterday's orders, check stops, apply the strategy's sell rule,
    check the account, then pick new buys with the strategy's buy rule.
    rows = {symbol: today's row}; strat = the strategy module; p = its Settings."""
    ev = []
    c = rules.charge_per_side
    mode = state.memo.get("mode", "normal")                # normal | half | halt

    # Alert on possible split/bonus before anything trades on it.
    for sym in state.positions:
        r = rows.get(sym)
        if r is not None and abs(r.move) > rules.big_move:
            ev.append(dict(type="big_move", symbol=sym, move=r.move))

    # 1. Sells marked yesterday fill at today's open (kept if the stock has no price today).
    still = []
    for sym in state.pending_sells:
        if sym not in state.positions:
            continue
        r = rows.get(sym)
        if r is None:
            still.append(sym)
        else:
            ev.append(sell(state, sym, r.open, day, "signal", c))
    state.pending_sells = still

    # 2. Buys marked yesterday fill at today's open.
    fraction = (1 / rules.slots) * (0.5 if mode == "half" else 1.0)
    for sym in state.pending_buys:
        r = rows.get(sym)
        if r is None:
            ev.append(dict(type="skipped", symbol=sym, why="no price today"))
            continue
        qty = shares_for(min(state.equity * fraction, state.cash), r.open, c)
        if qty < 1:
            ev.append(dict(type="skipped", symbol=sym, why="not enough cash"))
            continue
        ev.append(buy(state, sym, industries.get(sym, "?"), r.open, qty, day, c,
                      stop=r.open * (1 - p.stop_pct)))
    state.pending_buys = []

    # 3. Stop check.
    for sym in list(state.positions):
        pos, r = state.positions[sym], rows.get(sym)
        if r is None:
            continue
        if r.open <= pos.stop:
            ev.append(sell(state, sym, r.open, day, "gap below stop", c))
        elif r.low <= pos.stop:
            ev.append(sell(state, sym, pos.stop, day, "stop", c))

    # 4. Trail stops. 5. The strategy's sell rule on today's close.
    for sym, pos in state.positions.items():
        r = rows.get(sym)
        if r is None:
            continue
        pos.highest = max(pos.highest, r.close)
        new = trail_stop(pos.entry, pos.highest, pos.stop, p.stop_pct, p.trail_ratio)
        if new > pos.stop:
            ev.append(dict(type="stop_raised", symbol=sym, old=pos.stop, new=new))
            pos.stop = new
        if strat.exit(r, p) and sym not in state.pending_sells:
            state.pending_sells.append(sym)
            ev.append(dict(type="sell_next", symbol=sym))

    # 6. Account checks.
    mark_to_market(state, rows)
    if state.equity >= state.peak:
        state.peak = state.equity
        state.memo["halt_days"] = 0
        if mode != "normal":
            mode = "normal"
            ev.append(dict(type="mode", mode="normal"))
    elif rules.drawdown_rules and mode == "halt":
        state.memo["halt_days"] = state.memo.get("halt_days", 0) + 1
        if state.memo["halt_days"] > rules.halt_pause_days:
            # Resume at half size, treating today as exactly 10% below peak.
            state.peak = state.equity / (1 - rules.half_size_dd)
            mode, state.memo["halt_days"] = "half", 0
            ev.append(dict(type="mode", mode="resume"))
    elif rules.drawdown_rules:
        dd = 1 - state.equity / state.peak
        if dd >= rules.halt_dd:
            mode = "halt"
            ev.append(dict(type="mode", mode="halt"))
        elif dd >= rules.half_size_dd and mode == "normal":
            mode = "half"
            ev.append(dict(type="mode", mode="half"))
    state.memo["mode"] = mode

    # 7. Buy scan: filters first, then the strategy's buy rule, best-ranked first.
    free = rules.slots - len(state.positions) + len(state.pending_sells)
    if free > 0 and mode != "halt" and (market_ok or not rules.market_filter) \
            and (not rules.breadth_filter or breadth(rows, industries) >= rules.breadth_min):
        green = green_industries(rows, industries) if rules.sector_filter else None
        cands = [s for s, r in rows.items()
                 if s in industries and s not in state.positions
                 and r.n >= p.min_history and r.turnover20 >= rules.min_turnover
                 and (green is None or industries[s] in green)
                 and not (rules.avoid_warnings and warning(r))
                 and strat.entry(r, p)]
        taken = ({pos.industry for s, pos in state.positions.items() if s not in state.pending_sells}
                 if rules.industry_cap else set())
        for s in rank(rows, cands, p.ranking):
            if len(state.pending_buys) >= free:
                break
            if rules.industry_cap and industries[s] in taken:
                continue
            state.pending_buys.append(s)
            taken.add(industries[s])
            ev.append(dict(type="buy_next", symbol=s, close=rows[s].close, industry=industries[s]))

    return ev


def extra_lines(ev: list, rules: Rules, market_ok: bool) -> list:
    """Telegram lines for stops, alerts and account mode."""
    of = lambda kind: pick(ev, kind)
    lines = []
    if of("stop_raised"):
        lines.append("Stops raised: " + ", ".join(
            f"{e['symbol']} {e['old']:,.0f} → {e['new']:,.0f}" for e in of("stop_raised")))
    for e in of("big_move"):
        lines.append(f"⚠️ Check {e['symbol']}: moved {e['move']:+.0%} today (split/bonus?)")
    for e in of("mode"):
        lines.append({"half": "⚠️ Account 10% below its peak: new buys are half size",
                      "halt": "⚠️ Account 15% below its peak: no new buys for about a month",
                      "resume": "▶️ Pause over: buying again at half size",
                      "normal": "✅ Account back at its peak: normal size"}[e["mode"]])
    if rules.market_filter and not market_ok:
        lines.append("Market filter: Nifty 500 below its 50-day average, no new buys")
    return lines
