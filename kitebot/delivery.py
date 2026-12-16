"""Delivery data: how many of each day's traded shares buyers actually kept.

Kite doesn't have it; NSE publishes it free in a daily "MTO" file (security-wise delivery
position, one per trading day, every stock, back to the 2000s; same figures as the bhavcopy).
Each day is cached as data/delivery/<date>.csv, trimmed to the EQ series, so a day is only
ever downloaded once. A day NSE has no file for is cached empty, so it isn't asked again.
"""
import os
import time
from datetime import date

import pandas as pd
import requests

from .settings import DATA_DIR

DELIVERY_DIR = os.path.join(DATA_DIR, "delivery")
URL = "https://nsearchives.nseindia.com/archives/equities/mto/MTO_{:%d%m%Y}.DAT"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36"}
PAUSE = 0.5


def _path(day: str) -> str:
    return os.path.join(DELIVERY_DIR, f"{day}.csv")


def fetch_day(day: str, session=None) -> bool:
    """Download one trading day (ISO date) into the cache. False if NSE has no file for it."""
    r = (session or requests).get(URL.format(date.fromisoformat(day)), headers=HEADERS, timeout=30)
    found = r.status_code != 404
    if found:
        r.raise_for_status()
    # Data lines: 20,<sr no>,<symbol>,<series>,<traded qty>,<delivered qty>,<delivery %>
    rows = [line.split(",") for line in r.text.splitlines() if line.startswith("20,")] if found else []
    rows = [x for x in rows if len(x) >= 7 and x[3].strip() == "EQ"]
    out = pd.DataFrame({
        "symbol": [x[2].strip() for x in rows],
        "deliv_qty": pd.to_numeric([x[5] for x in rows], errors="coerce"),
        "deliv_pct": pd.to_numeric([x[6] for x in rows], errors="coerce"),
    })
    os.makedirs(DELIVERY_DIR, exist_ok=True)
    tmp = _path(day) + ".tmp"
    out.to_csv(tmp, index=False)
    os.replace(tmp, _path(day))
    return found


def refresh(days, log=print) -> None:
    """Download every day in `days` (ISO dates) that isn't cached yet."""
    missing = [d for d in days if not os.path.exists(_path(d))]
    if not missing:
        return
    log(f"Delivery data: downloading {len(missing)} day(s) from NSE...")
    with requests.Session() as s:
        for i, d in enumerate(missing, 1):
            for attempt in range(3):
                try:
                    if not fetch_day(d, s):
                        log(f"  {d}: no NSE file")
                    break
                except (requests.RequestException, KeyError, ValueError) as e:
                    if attempt == 2:
                        log(f"  {d}: failed ({type(e).__name__}); will retry next run")
                    time.sleep(2 * (attempt + 1))
            if i % 100 == 0:
                log(f"  {i}/{len(missing)}")
            time.sleep(PAUSE)


def add_to(frames: dict, log=print) -> dict:
    """Add deliv_qty / deliv_pct columns to each price frame (blank where NSE has nothing).

    Downloads any trading day in the frames that isn't cached yet."""
    days = sorted({d for df in frames.values() for d in df.index})
    refresh(days, log)
    wanted, parts = set(frames), []
    for d in days:
        if os.path.exists(_path(d)):
            part = pd.read_csv(_path(d))
            part = part[part["symbol"].isin(wanted)]
            part["date"] = d
            parts.append(part)
    by_symbol = ({s: g.drop_duplicates("date").set_index("date")[["deliv_qty", "deliv_pct"]]
                  for s, g in pd.concat(parts).groupby("symbol")} if parts else {})
    blank = pd.DataFrame(columns=["deliv_qty", "deliv_pct"], dtype=float)
    return {s: df.join(by_symbol.get(s, blank)) for s, df in frames.items()}
