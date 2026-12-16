"""Alert Ticker, from github.com/Paintedstork28/nse-stock-screener
(src/screener_alert.py; the "ACCUMULATION" banner at the top of the app).

Buy the next open when, at today's close:
  - volume was above 1.5x its 20-day average on each of the last 3 days
  - the close rose on each of the last 3 days
  - the close is above its 50-day average
Candidates are ranked by their 3-day rise, as the screener sorts them.
Sell the next open when Supertrend flips to SELL (the screener has no sell rule).
Stop: fixed 10% below the buy price.
"""
from dataclasses import dataclass

import pandas as pd

from ..indicators import base_columns, sma, supertrend_up


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.10
    trail_ratio: float = 0.0
    min_history: int = 60
    ranking: str = "change3d"
    vol_mult: float = 1.5


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    out = base_columns(df)
    c, v = out["close"], out["volume"].fillna(0)
    loud = v > p.vol_mult * sma(v, 20)                 # this day's volume was high
    up = c > c.shift(1)                                # this day closed higher
    out["streak3"] = (loud & up).rolling(3).sum() == 3
    out["change3d"] = c / c.shift(3) - 1
    out["st_up"] = supertrend_up(out["high"], out["low"], c)
    return out


def entry(r, p: Settings) -> bool:
    return bool(r.streak3 and r.close > r.sma50)


def exit(r, p: Settings) -> bool:
    return not r.st_up
