"""Portfolio bookkeeping shared by every strategy: cash, positions, trades, save/load.

Strategies decide *what* to do; they call buy() / sell() / mark_to_market() here so every
trade is recorded the same way.
"""
import json
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field


@dataclass
class Position:
    symbol: str
    industry: str
    qty: int
    entry: float
    entry_date: str
    last_close: float
    stop: float | None = None
    highest: float | None = None


@dataclass
class State:
    cash: float
    equity: float
    peak: float
    positions: dict = field(default_factory=dict)          # symbol -> Position
    pending_buys: list = field(default_factory=list)       # fill at next open, in rank order
    pending_sells: list = field(default_factory=list)
    trades: list = field(default_factory=list)             # closed trades
    last_processed_date: str | None = None
    memo: dict = field(default_factory=dict)               # strategy-owned extra state


def shares_for(budget, price, charge_per_side) -> int:
    """Whole shares that budget buys, charges included."""
    if price <= 0 or budget <= 0:
        return 0
    return math.floor(budget / (price * (1 + charge_per_side)))


def new_state(capital: float) -> State:
    return State(cash=capital, equity=capital, peak=capital)


def buy(state: State, sym: str, industry: str, price: float, qty: int, day: str,
        charge: float, stop: float | None = None) -> dict:
    state.cash -= qty * price * (1 + charge)
    state.positions[sym] = Position(sym, industry, qty, price, day, price, stop, price)
    return dict(type="bought", symbol=sym, qty=qty, price=price, stop=stop)


def sell(state: State, sym: str, price: float, day: str, reason: str, charge: float) -> dict:
    p = state.positions.pop(sym)
    state.cash += p.qty * price * (1 - charge)
    trade = dict(symbol=sym, industry=p.industry, qty=p.qty, entry_date=p.entry_date,
                 exit_date=day, entry=p.entry, exit=price, gross_pct=price / p.entry - 1,
                 net_pnl=p.qty * price * (1 - charge) - p.qty * p.entry * (1 + charge), reason=reason)
    state.trades.append(trade)
    return dict(type="sold", **trade)


def mark_to_market(state: State, rows: dict) -> float:
    """Update each position's last close (if it traded today) and the account value."""
    for sym, p in state.positions.items():
        r = rows.get(sym)
        if r is not None:
            p.last_close = r.close
    state.equity = state.cash + sum(p.qty * p.last_close for p in state.positions.values())
    return state.equity


def pick(ev: list, kind: str) -> list:
    """Events of one type, e.g. pick(ev, "bought")."""
    return [e for e in ev if e["type"] == kind]


def save_state(state: State, path: str) -> None:
    """Write to a temp file, then rename, so a crash never leaves a half-written state."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(asdict(state), f, indent=1)
    os.replace(tmp, path)


def load_state(path: str, capital: float) -> State:
    if not os.path.exists(path):
        return new_state(capital)
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    d["positions"] = {k: Position(**v) for k, v in d["positions"].items()}
    return State(**d)
