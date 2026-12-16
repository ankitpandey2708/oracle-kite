"""Momentum Leaders, from github.com/Paintedstork28/nse-stock-screener
(src/screener_momentum.py; written there but not shown in the app).

Buy the next open when, at today's close:
  - close within 10% of its 6-month (126-day) high
  - close above both its 50-day and 200-day averages
  - RSI(14) between 55 and 75
  - Supertrend(10, 3) says BUY
Candidates closest to their 6-month high come first, as the screener sorts them.
Sell the next open when Supertrend flips to SELL (the screener has no sell rule).
Stop: fixed 10% below the buy price.
"""
from dataclasses import dataclass

import pandas as pd

from ..indicators import base_columns, rsi, supertrend_up


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.10     # fixed safety stop ...
    trail_ratio: float = 0.0   # ... that does not trail; Supertrend does the trailing
    min_history: int = 200     # the 200-day average needs 200 candles
    ranking: str = "near_high"         # the screener lists closest to its 6-month high first
    near_high: float = 0.10
    rsi_low: float = 55.0
    rsi_high: float = 75.0


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    out = base_columns(df)
    c = out["close"]
    out["high126"] = out["high"].rolling(126, min_periods=1).max()
    out["rsi"] = rsi(c)
    out["st_up"] = supertrend_up(out["high"], out["low"], c)
    return out


def entry(r, p: Settings) -> bool:
    return bool(r.close >= r.high126 * (1 - p.near_high)
                and r.close > r.sma50 and r.close > r.sma200
                and p.rsi_low <= r.rsi <= p.rsi_high
                and r.st_up)


def exit(r, p: Settings) -> bool:
    return not r.st_up
