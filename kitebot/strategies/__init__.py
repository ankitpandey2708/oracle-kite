"""Strategies. Each is one file here; pick with STRATEGY=NAME in .env.

A strategy only says WHEN to buy and sell. How much, how many and whether to buy at all
(slots, charges, drawdown, filters) is shared by all strategies: see kitebot/rules.py.

A strategy file provides:

  Settings       dataclass with the strategy's own numbers. Must have:
                   stop_pct     stop this far below the buy price
                   trail_ratio  raise the stop by this share of the gain (0 = fixed stop)
                   min_history  candles a stock needs before its signals count
                   ranking      which candidates come first (a key of universe.RANKERS)
  add_indicators(df, p) -> df
                 df has open high low close volume (index = ISO date). Start from
                 indicators.base_columns(df) and add the columns entry/exit need.
  entry(r, p) -> bool   buy at the next open?  (r = one stock's row for today)
  exit(r, p) -> bool    sell at the next open?
  prepare(frames, p) -> frames   optional: add columns from other sources (NSE delivery data)
                                 or that compare stocks with each other, before add_indicators
"""
import importlib
import pkgutil


def names() -> list:
    """All strategies: the .py files in this folder."""
    return sorted(m.name for m in pkgutil.iter_modules(__path__))


def load(name: str):
    """Import kitebot/strategies/<name>.py."""
    return importlib.import_module(f"{__name__}.{name}")
