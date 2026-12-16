"""MACD crossover swing strategy (from MACD_Crossover_Strategy_Rules.pdf).

Buy the next open after the daily MACD crosses above its signal line, with MACD > 0
and the close above its 20-day average.
Sell the next open after MACD crosses back below its signal line.
Stop: 5% below the buy price, raised by half of every gain.
"""
from dataclasses import dataclass

import pandas as pd

from ..indicators import base_columns, ema


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.05
    trail_ratio: float = 0.5
    min_history: int = 60              # candles before signals are trusted
    ranking: str = "return6m"          # return6m | turnover | macd_strength | ema_distance


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    out = base_columns(df)
    c = out["close"]
    out["macd"] = ema(c, 12) - ema(c, 26)
    out["signal"] = ema(out["macd"], 9)
    out["prev_macd"] = out["macd"].shift(1)
    out["prev_signal"] = out["signal"].shift(1)
    out["ema20"] = ema(c, 20)
    return out


def entry(r, p: Settings) -> bool:
    return bool(r.prev_macd <= r.prev_signal and r.macd > r.signal
                and r.macd > 0 and r.close > r.ema20)


def exit(r, p: Settings) -> bool:
    return bool(r.macd < r.signal)
