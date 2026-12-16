"""Indicator maths any strategy can use. Pure functions: no network, no files."""
import numpy as np
import pandas as pd


def ema(close: pd.Series, n: int) -> pd.Series:
    return close.ewm(span=n, adjust=False).mean()


def sma(s: pd.Series, n: int) -> pd.Series:
    return s.rolling(n, min_periods=n).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder RSI, as in the screener."""
    d = close.diff()
    gain = d.where(d > 0, 0.0).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    loss = (-d).where(d < 0, 0.0).ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    return 100 - 100 / (1 + gain / loss.replace(0, np.nan))


def supertrend_up(high: pd.Series, low: pd.Series, close: pd.Series,
                  n: int = 10, mult: float = 3.0) -> pd.Series:
    """True where Supertrend says BUY.

    The screener's version lets the blank warm-up days carry forward forever, so it says
    SELL on every day after the first and its Momentum tab can never list a stock.
    This is the standard Supertrend with the warm-up skipped."""
    prev = close.shift(1)
    tr = pd.concat([high - low, (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / n, min_periods=n, adjust=False).mean()
    hl2 = ((high + low) / 2).to_numpy()
    up = hl2 + mult * atr.to_numpy()
    lo = hl2 - mult * atr.to_numpy()
    c = close.to_numpy()
    k = len(c)
    for i in range(1, k):
        if np.isnan(up[i - 1]):          # warm-up: nothing to carry forward yet
            continue
        if not (up[i] < up[i - 1] or c[i - 1] > up[i - 1]):
            up[i] = up[i - 1]
        if not (lo[i] > lo[i - 1] or c[i - 1] < lo[i - 1]):
            lo[i] = lo[i - 1]
    bull = np.zeros(k, dtype=bool)       # no BUY until the bands exist
    on_upper = False                     # is the line on the upper band?
    for i in range(1, k):
        if np.isnan(up[i]):
            continue
        if on_upper:
            on_upper = c[i] <= up[i]
        else:
            on_upper = not c[i] >= lo[i]
        bull[i] = not on_upper
    return pd.Series(bull, index=close.index)


def base_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Copy of df plus the columns every strategy's step() and ranking use."""
    out = df.copy()
    c = out["close"]
    out["mom126"] = c / c.shift(126) - 1          # 6-month return (ranking)
    out["turnover20"] = (c * out["volume"]).rolling(20).mean()
    out["move"] = c / c.shift(1) - 1              # one-day move (split/bonus alert)
    out["n"] = range(1, len(out) + 1)             # candles so far
    for n in (20, 50, 100, 200):                  # moving averages (warning filters)
        out[f"sma{n}"] = sma(c, n)
    out["ret21"] = c / c.shift(21) - 1            # 1- and 3-month returns (sector filter)
    out["ret63"] = c / c.shift(63) - 1
    return out


def market_ok_series(index_df: pd.DataFrame, n: int = 50) -> pd.Series:
    """True on days the index closes above its n-day average."""
    c = index_df["close"]
    return c > c.rolling(n).mean()
