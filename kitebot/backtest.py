"""Replay a strategy over history:  python -m kitebot.backtest

All settings come from .env (see kitebot/config.py), e.g.
  STRATEGY=alert
  START=2015-01-01
  SLOTS=10
"""
import math
import os
from datetime import date, timedelta

import pandas as pd

from . import config, data, rules as rules_mod, universe
from .indicators import market_ok_series
from .settings import DATA_DIR, now_ist
from .portfolio import new_state

START = config.RUN_DEFAULTS["START"]
WARMUP_DAYS = 273                 # ~9 months of history before START so indicators settle (2021-10-01 -> 2021-01-01)


def build_panel(frames: dict, add_indicators) -> dict:
    """{date: {symbol: row}} with the strategy's indicator columns on each row."""
    panel = {}
    for sym, df in frames.items():
        for r in add_indicators(df).itertuples():
            panel.setdefault(r.Index, {})[sym] = r
    return panel


def run(strat, rules, p, frames: dict, industries: dict, index_df: pd.DataFrame,
        start: str = START, end: str | None = None, panel: dict | None = None):
    """Replay start..end. Pass a ready `panel` (from build_panel) to skip recomputing indicators."""
    panel = panel or build_panel(frames, lambda df: strat.add_indicators(df, p))
    ok = market_ok_series(index_df, rules.market_sma)
    state, curve = new_state(rules.capital), {}
    for d in index_df.index:
        if d < start or (end and d > end):
            continue
        rules_mod.step(state, d, panel.get(d, {}), industries, bool(ok.get(d, False)), rules, strat, p)
        curve[d] = state.equity
    return state, pd.Series(curve, dtype=float)


def _pf(x: pd.Series) -> float:
    loss = -x[x <= 0].sum()
    return x[x > 0].sum() / loss if loss > 0 else math.inf


def summarize(trades, curve: pd.Series, index_df: pd.DataFrame, capital: float,
              round_trip_charge: float) -> dict:
    g = pd.Series([t["gross_pct"] for t in trades], dtype=float)
    net = g - round_trip_charge
    nan = float("nan")
    years, index_years, prev_eq = {}, {}, capital
    idx = index_df["close"].loc[curve.index[0]:curve.index[-1]]
    prev_idx = idx.iloc[0]
    for y in sorted({d[:4] for d in curve.index}):
        eq = curve[curve.index.str[:4] == y].iloc[-1]
        years[y], prev_eq = eq - prev_eq, eq
        last = idx[idx.index.str[:4] == y].iloc[-1]
        index_years[y], prev_idx = last / prev_idx - 1, last
    return dict(
        trades=len(g),
        win_rate=(g > 0).mean() if len(g) else nan,
        avg_win=g[g > 0].mean() if (g > 0).any() else nan,
        avg_loss=g[g <= 0].mean() if (g <= 0).any() else nan,
        exp_gross=g.mean() if len(g) else nan,
        exp_net=net.mean() if len(g) else nan,
        pf_gross=_pf(g) if len(g) else nan,
        pf_net=_pf(net) if len(g) else nan,
        years=years, index_years=index_years,
        max_dd=float((1 - curve / curve.cummax()).max()),
        final_equity=float(curve.iloc[-1]),
        index_total=float(idx.iloc[-1] / idx.iloc[0] - 1),
    )


def format_report(s: dict) -> str:
    pct = lambda x: "n/a" if x != x else f"{x:+.2%}"
    fmt = {"trades": lambda x: f"{x:,}", "win_rate": lambda x: "n/a" if x != x else f"{x:.1%}",
           "pf_gross": lambda x: f"{x:.2f}", "pf_net": lambda x: f"{x:.2f}"}
    names = [("trades", "Trades"), ("win_rate", "Win rate"), ("avg_win", "Average win"),
             ("avg_loss", "Average loss"), ("exp_gross", "Per trade, before charges"),
             ("exp_net", "Per trade, after charges"), ("pf_gross", "Profit factor, before charges"),
             ("pf_net", "Profit factor, after charges")]
    out = [f"{'Measure':<32}{'Result':>12}"]
    for key, label in names:
        out.append(f"{label:<32}{fmt.get(key, pct)(s[key]):>12}")
    out.append("\nYear   Result (Rs)   Nifty 500")
    out += [f"{y}  {v:>12,.0f}   {s['index_years'][y]:+.1%}" for y, v in s["years"].items()]
    out.append(f"Worst drawdown: {s['max_dd']:.1%}   Final: Rs {s['final_equity']:,.0f}   "
               f"(holding the Nifty 500 index: {s['index_total']:+.0%})")
    out.append("Note: uses today's Nifty 500 list (survivorship bias flatters past results).")
    return "\n".join(out)


def last_session() -> str:
    """The most recent weekday whose candle is final (today only after 15:45 IST)."""
    now = now_ist()
    d = now.date() if (now.hour, now.minute) >= (15, 45) else now.date() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.isoformat()


def update_candles(symbols, start: str) -> None:
    """Fetch from Kite whatever the saved candles lack: history before `start` (plus warm-up),
    or days since the last update. Saved candles are used as they are if Kite isn't reachable."""
    fetch_from = date.fromisoformat(start) - timedelta(days=WARMUP_DAYS)
    idx = data.load(data.INDEX_SYMBOL)
    short = idx is None or idx.index[0] > fetch_from.isoformat()
    stale = idx is not None and idx.index[-1] < last_session()
    if not (short or stale):
        return
    print("Fetching " + ("history" if short else "new days") + " from Kite...")
    try:
        from .kite import get_kite
        data.refresh_universe(get_kite(), symbols, fetch_from, date.today(),
                              only_if_traded=None if short else last_session())
    except Exception as e:      # no tunnel / no login / network: carry on with what's saved
        print(f"Kite not reachable ({type(e).__name__}: {e}); using saved candles.")


def main():
    c = config.load()
    print(config.describe(c))
    industries = universe.load_universe(c.universe)
    update_candles(industries, c.start)
    index_df = data.load(data.INDEX_SYMBOL)
    if index_df is None:
        raise SystemExit("No candles saved yet and Kite not reachable (needs tunnel + today's login).")
    start = c.start
    keep_from = (date.fromisoformat(start) - timedelta(days=WARMUP_DAYS)).isoformat()
    frames = {s: df.loc[keep_from:] for s in industries if (df := data.load(s)) is not None}
    if hasattr(c.strat, "prepare"):
        frames = c.strat.prepare(frames, c.p)
    if index_df.index[0] > start:
        start = index_df.index[0]
        print(f"Note: candles only go back to {start}; starting there.")
    print(f"Backtesting on {len(frames)} stocks from {start}...")
    state, curve = run(c.strat, c.rules, c.p, frames, industries, index_df, start=start)
    s = summarize(state.trades, curve, index_df, c.rules.capital, 2 * c.rules.charge_per_side)
    print(format_report(s))
    out = os.path.join(DATA_DIR, "backtest_trades.csv")
    pd.DataFrame(state.trades).to_csv(out, index=False)
    print(f"Trade list: {out}")


if __name__ == "__main__":
    main()
