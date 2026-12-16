"""Sharpe ranking, from github.com/Paintedstork28/nse-stock-screener
(src/screener_sharpe.py; "Sharpe Ratio" in the app).

The screener lists stocks by their 6-month Sharpe ratio (return above a 7% risk-free
rate, divided by how much the price jumps around), after dropping stocks below their
200-day average and stocks that hit price limits 10+ times.

On the first trading day of each month:
  Buy (next open) the best-ranked eligible stocks to fill free slots.
  Sell (next open) holdings that fail those filters or fell out of the top 20.
Stop: fixed 10% below the buy price, between rebalances.
"""
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..indicators import base_columns, sma


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.10
    trail_ratio: float = 0.0
    min_history: int = 200
    ranking: str = "sharpe"
    window: int = 126            # 6 months of trading days, like the screener's data
    risk_free: float = 0.07
    max_circuits: int = 10
    hold_top: int = 20           # keep a holding while it stays in the top 20


def _score(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    """Each stock's own Sharpe ratio and filters."""
    out = df.copy()
    c = out["close"]
    ret = c.pct_change()
    vol = ret.rolling(p.window).std() * math.sqrt(252)
    out["sharpe"] = (ret.rolling(p.window).mean() * 252 - p.risk_free) / vol.replace(0, np.nan)
    hit = sum(((ret.abs() - lim).abs() <= 0.001) for lim in (0.05, 0.10, 0.20))
    circuits = hit.astype(int).rolling(p.window).sum()
    out["eligible"] = (c >= sma(c, 200)) & (circuits < p.max_circuits) & out["sharpe"].notna()
    return out


def prepare(frames: dict, p: Settings) -> dict:
    """Compare stocks with each other: the Sharpe of the 20th-best eligible stock each day,
    and which days are the month's first trading day (rebalance days)."""
    frames = {s: _score(df, p) for s, df in frames.items()}
    wide = pd.DataFrame({s: df["sharpe"].where(df["eligible"]) for s, df in frames.items()})
    ranked = -np.sort(-wide.to_numpy(), axis=1)               # best first, blanks last
    count = wide.notna().sum(axis=1).to_numpy()
    cutoff = np.where(count >= p.hold_top, ranked[:, p.hold_top - 1] if wide.shape[1] >= p.hold_top
                      else -np.inf, -np.inf)
    days = pd.Series(wide.index, index=wide.index)
    first = days.groupby(days.str[:7]).transform("min") == days
    daily = pd.DataFrame({"cutoff": cutoff, "rebalance": first}, index=wide.index)
    return {s: df.join(daily) for s, df in frames.items()}


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    return base_columns(df)


def entry(r, p: Settings) -> bool:
    return bool(r.rebalance and r.eligible)


def exit(r, p: Settings) -> bool:
    return bool(r.rebalance and not (r.eligible and r.sharpe >= r.cutoff))
