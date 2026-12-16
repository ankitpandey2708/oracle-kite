"""Stock lists (symbol -> industry) and candidate ranking.

A list is data/<name>.csv in niftyindices.com's constituents format (Symbol, Industry, ...).
Pick it with UNIVERSE=NAME in .env (default nifty500). A missing
nifty* list is downloaded, e.g. nifty50 -> ind_nifty50list.csv.
"""
import csv
import io
import math
import os

import requests

from .settings import DATA_DIR

DEFAULT = "nifty500"
URLS = [
    "https://nsearchives.nseindia.com/content/indices/ind_{}list.csv",
    "https://www.niftyindices.com/IndexConstituent/ind_{}list.csv",
]


def _path(name: str) -> str:
    return os.path.join(DATA_DIR, f"{name}.csv")


def parse_universe(text: str) -> dict:
    text = text.lstrip("\ufeff")
    return {row["Symbol"].strip(): row["Industry"].strip()
            for row in csv.DictReader(io.StringIO(text)) if row.get("Symbol")}


def download_universe(name: str = DEFAULT) -> dict:
    path, errors = _path(name), []
    for url in (u.format(name) for u in URLS):
        try:
            resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
            resp.raise_for_status()
            if "Symbol" not in resp.text[:300]:
                raise ValueError("response is not the constituents CSV")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(resp.text)
            return parse_universe(resp.text)
        except Exception as e:  # try the next source
            errors.append(f"  {url}: {type(e).__name__}: {e}")
    raise RuntimeError(f"Could not download the {name} list. Download ind_{name}list.csv "
                       f"from niftyindices.com and save it as {path}\n" + "\n".join(errors))


def load_universe(name: str | None = None) -> dict:
    path = _path(name or DEFAULT)
    if not os.path.exists(path):
        return download_universe(name or DEFAULT)
    with open(path, encoding="utf-8") as f:
        return parse_universe(f.read())


RANKERS = {
    "return6m": lambda r: r.mom126,                   # rose most over 6 months first
    "near_high": lambda r: r.close / r.high126,       # closest to its 6-month high first
    "turnover": lambda r: r.turnover20,
    "macd_strength": lambda r: (r.macd - r.signal) / r.close,
    "ema_distance": lambda r: r.close / r.ema20 - 1,
    "change3d": lambda r: r.change3d,
    "sharpe": lambda r: r.sharpe,
    "vol_ratio": lambda r: r.vol_ratio,
    "dice": lambda r: r.dice,                         # random order (random_buys baseline)
}


def _score(x) -> float:
    return -math.inf if x is None or (isinstance(x, float) and math.isnan(x)) else float(x)


def rank(rows: dict, symbols: list, method: str) -> list:
    key = RANKERS[method]
    return sorted(symbols, key=lambda s: (-_score(key(rows[s])), s))
