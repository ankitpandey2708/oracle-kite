"""Volume Spikes, from github.com/Paintedstork28/nse-stock-screener
(src/screener_volume.py; "Volume Buzz" in the app).

Idea: big funds buy over several days: unusually high volume, with buyers keeping the
shares (high delivery %).
Buy the next open when, at today's close:
  - volume was at least 1.5x its 6-month average on each of the last 3 days (the screener's rule)
  - delivery % over those 3 days is above its 6-month average (the screener only shows this)
  - the price is higher than 3 days ago (the screener doesn't check direction at all)
Candidates are ranked by how big the volume spike is, as the screener sorts them.
Sell the next open when Supertrend flips to SELL. Stop: fixed 10% below the buy price.
NEED_DELIVERY=false in .env drops the delivery check, to see what it adds.
"""
from dataclasses import dataclass

import pandas as pd

from .. import delivery
from ..indicators import base_columns, supertrend_up


@dataclass(frozen=True)
class Settings:
    stop_pct: float = 0.10
    trail_ratio: float = 0.0
    min_history: int = 130
    ranking: str = "vol_ratio"
    need_delivery: bool = True


VOL_MULT, DAYS, WINDOW = 1.5, 3, 126


def prepare(frames: dict, p: Settings) -> dict:
    """Add NSE delivery columns (downloads any missing days)."""
    return delivery.add_to(frames)


def add_indicators(df: pd.DataFrame, p: Settings) -> pd.DataFrame:
    out = base_columns(df)
    c, v = out["close"], out["volume"].fillna(0)
    avg_vol = v.shift(DAYS).rolling(WINDOW, min_periods=60).mean()     # before the spike
    out["spike"] = (v >= VOL_MULT * avg_vol).rolling(DAYS).sum() == DAYS
    out["vol_ratio"] = v.rolling(DAYS).mean() / avg_vol
    d = out["deliv_pct"] if "deliv_pct" in out else pd.Series(float("nan"), index=out.index)
    out["deliv_up"] = d.rolling(DAYS).mean() > d.shift(DAYS).rolling(WINDOW, min_periods=60).mean()
    out["rising"] = c > c.shift(DAYS)
    out["st_up"] = supertrend_up(out["high"], out["low"], c)
    return out


def entry(r, p: Settings) -> bool:
    return bool(r.spike and r.rising and (r.deliv_up or not p.need_delivery))


def exit(r, p: Settings) -> bool:
    return not r.st_up
