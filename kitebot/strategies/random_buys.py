"""Random buys: the "luck" baseline for kitebot/research.py. Not a strategy to trade.

Each day each stock has a CHANCE of being a buy signal, decided by dice (SEED picks the
dice rolls, so a run can be repeated). Candidates are ranked by another dice roll.
The buy dice are rolled at buy time, so every SEED shares one indicator calculation.
Selling, stops, slots, charges and filters are the same shared rules every strategy uses,
so a real strategy must beat this to show its buy signal adds anything.
"""
import zlib
from dataclasses import dataclass

import pandas as pd

from ..indicators import base_columns


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.10
    trail_ratio: float = 0.5   # stop rises with half of each gain, like the MACD and dip exits
    min_history: int = 60
    ranking: str = "dice"
    chance: float = 0.02       # about one signal per stock every 50 trading days
    seed: int = 0


# Settings that don't change add_indicators, so research can reuse one calculation for all of them.
INDICATOR_FREE = ("seed", "chance")


def _roll(seed, salt: str, day: str, close: float) -> float:
    """A number in [0, 1), fixed by the seed, the day and the stock's price that day."""
    return zlib.crc32(f"{seed}|{salt}|{day}|{close:.2f}".encode()) / 2**32


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    out = base_columns(df)
    out["dice"] = [_roll("", "rank", d, c) for d, c in zip(out.index, out["close"])]
    return out


def entry(r, p: Settings) -> bool:
    return _roll(p.seed, "buy", r.Index, r.close) < p.chance


def exit(r, p: Settings) -> bool:
    return False
