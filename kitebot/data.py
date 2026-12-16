"""Daily candles from Kite, cached per symbol as CSV in data/candles/."""
import os
import time
from datetime import date, timedelta

import pandas as pd

from .settings import DATA_DIR

INDEX_SYMBOL = "NIFTY 500"
CANDLE_DIR = os.path.join(DATA_DIR, "candles")
COLUMNS = ["open", "high", "low", "close", "volume"]
MAX_DAYS = 1900     # Kite allows up to 2000 days per daily-candle request
PAUSE = 0.35        # Kite historical limit is 3 requests/second


def _path(symbol: str) -> str:
    return os.path.join(CANDLE_DIR, symbol.replace("/", "_") + ".csv")


def load(symbol: str):
    p = _path(symbol)
    if not os.path.exists(p):
        return None
    df = pd.read_csv(p, index_col="date", dtype={"date": str})
    return df[COLUMNS]


def _frame(candles) -> pd.DataFrame:
    if not candles:
        return pd.DataFrame(columns=COLUMNS, index=pd.Index([], name="date"), dtype=float)
    df = pd.DataFrame(candles)
    df["date"] = [d.date().isoformat() if hasattr(d, "date") else str(d)[:10] for d in df["date"]]
    return df.set_index("date")[COLUMNS]


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.index.name = "date"
    return df


def fetch(kite, token, start: date, end: date) -> pd.DataFrame:
    parts, s = [], start
    while s <= end:
        e = min(s + timedelta(days=MAX_DAYS), end)
        parts.append(_frame(kite.historical_data(token, s, e, "day")))
        time.sleep(PAUSE)
        s = e + timedelta(days=1)
    return _clean(pd.concat(parts))


def refresh(kite, symbol: str, token, start: date, end: date) -> pd.DataFrame:
    """Cache covers `start` -> fetch from the last cached day (it may have been partial).
    Otherwise fetch the whole range. A stock listed after `start` refetches fully each time."""
    old = load(symbol)
    if old is not None and len(old) and old.index[0] <= start.isoformat():
        new = fetch(kite, token, date.fromisoformat(old.index[-1]), end)
        df = _clean(pd.concat([old, new]))
    else:
        df = fetch(kite, token, start, end)
    os.makedirs(CANDLE_DIR, exist_ok=True)
    df.to_csv(_path(symbol))
    return df


def refresh_all(kite, tokens: dict, start: date, end: date, log=print) -> dict:
    out = {}
    for i, (sym, tok) in enumerate(tokens.items(), 1):
        try:
            out[sym] = refresh(kite, sym, tok, start, end)
        except Exception as e:
            log(f"  {sym}: skipped ({type(e).__name__}: {e})")
        if i % 50 == 0:
            log(f"  candles: {i}/{len(tokens)}")
    return out


def instrument_tokens(kite) -> dict:
    return {i["tradingsymbol"]: i["instrument_token"] for i in kite.instruments("NSE")}


def refresh_universe(kite, symbols, start: date, end: date, only_if_traded: str | None = None,
                     log=print):
    """Refresh the Nifty 500 index, then every symbol. Returns (index_df, {symbol: df}).

    only_if_traded: an ISO date; if the index has no candle that day (market holiday),
    stop after the index and return (index_df, None), saving ~500 requests.
    """
    tokens = instrument_tokens(kite)
    missing = [s for s in symbols if s not in tokens]
    if missing:
        log(f"{len(missing)} symbols not found on Kite, skipped: {', '.join(missing[:10])}")
    index_df = refresh(kite, INDEX_SYMBOL, tokens[INDEX_SYMBOL], start, end)
    if only_if_traded and (not len(index_df) or index_df.index[-1] != only_if_traded):
        return index_df, None
    return index_df, refresh_all(kite, {s: tokens[s] for s in symbols if s in tokens}, start, end, log)
