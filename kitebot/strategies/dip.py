"""Price-Volume Intersection, from github.com/Paintedstork28/nse-stock-screener
(app.py: stocks in both "Price Drops" and "Volume Buzz").

Idea: buy a stock that has fallen a lot while big buyers are picking it up.
Buy the next open when, at today's close:
  - the close is at least 20% below the 6-month (126-day) high      (Price Drops)
  - the Volume Spikes buy rule holds (see volume.py)                (Volume Buzz)
No sell rule: a fallen stock usually has Supertrend on SELL already, so it can't be the exit.
Stop: 10% below the buy price, raised by half of every gain.
"""
from dataclasses import dataclass

import pandas as pd

from . import volume


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.10
    trail_ratio: float = 0.5
    min_history: int = 130
    ranking: str = "vol_ratio"
    need_delivery: bool = True
    min_drop: float = 0.20


prepare = volume.prepare       # adds NSE delivery data


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    out = volume.add_indicators(df, p)
    out["drop"] = 1 - out["close"] / out["high"].rolling(126, min_periods=20).max()
    return out


def entry(r, p: Settings) -> bool:
    return bool(r.drop >= p.min_drop and volume.entry(r, p))


def exit(r, p: Settings) -> bool:
    return False
