"""Every strategy setting comes from .env: one place, laptop and server alike.

A setting's .env name is its name in capitals:
  STRATEGY=alert          which file in kitebot/strategies/        (default macd)
  UNIVERSE=nifty50        which stock list data/<name>.csv          (default nifty500)
  START=2015-01-01        backtest start                            (default 2021-10-01)
  SLOTS=10                any field of rules.Rules ...
  RSI_LOW=50              ... or of the chosen strategy's Settings
A line that matches no setting stops the run with the list of valid names
(a setting of another strategy is ignored, so switching STRATEGY needs no cleanup).
"""
import os
from dataclasses import dataclass, fields, replace

from . import rules as rules_mod
from .settings import ENV_FILE
from .strategies import load as load_strategy, names as strategy_names

# .env lines that are not strategy settings
OTHER_KEYS = {"KITE_API_KEY", "KITE_API_SECRET", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
              "VPS_IP", "VPS_USER", "SSH_KEY", "LOCAL_PORT", "PUBLIC_URL", "KITEBOT_SERVER"}
RUN_DEFAULTS = {"STRATEGY": "macd", "UNIVERSE": "nifty500", "START": "2021-10-01"}


@dataclass(frozen=True)
class Config:
    strategy_name: str
    strat: object            # the strategy module
    rules: rules_mod.Rules
    p: object                # the strategy's Settings
    universe: str
    start: str


def _env_keys() -> set:
    if not os.path.exists(ENV_FILE):
        return set()
    keys = set()
    for line in open(ENV_FILE, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            keys.add(line.split("=", 1)[0].strip())
    return keys


def _cast(text: str, like):
    if isinstance(like, bool):
        if text.lower() in ("1", "true", "yes", "on"):
            return True
        if text.lower() in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"expected true/false, got {text!r}")
    return type(like)(text)


def _apply_env(obj):
    changes = {}
    for f in fields(obj):
        text = os.environ.get(f.name.upper())
        if text is not None:
            try:
                changes[f.name] = _cast(text, getattr(obj, f.name))
            except ValueError as e:
                raise SystemExit(f".env: {f.name.upper()}={text}: {e}")
    return replace(obj, **changes)


def load() -> Config:
    """Read .env into the chosen strategy, its Settings and the shared Rules."""
    run = {k: os.environ.get(k, v) for k, v in RUN_DEFAULTS.items()}
    try:
        strat = load_strategy(run["STRATEGY"])
    except ModuleNotFoundError:
        raise SystemExit(f".env: STRATEGY={run['STRATEGY']}: no such strategy. "
                         f"Choose one of: {', '.join(strategy_names())}")
    rules, p = _apply_env(rules_mod.Rules()), _apply_env(strat.Settings())

    known_here = {f.name.upper() for f in fields(rules) + fields(p)}
    known_anywhere = known_here | {f.name.upper() for n in strategy_names()
                                   for f in fields(load_strategy(n).Settings())}
    unknown = _env_keys() - OTHER_KEYS - set(RUN_DEFAULTS) - known_anywhere
    if unknown:
        raise SystemExit(f".env: unknown setting(s) {', '.join(sorted(unknown))}.\n"
                         f"  Shared rules: {', '.join(f.name.upper() for f in fields(rules))}\n"
                         f"  Strategy {run['STRATEGY']}: {', '.join(f.name.upper() for f in fields(p))}")
    return Config(run["STRATEGY"], strat, rules, p, run["UNIVERSE"], run["START"])


def describe(c: Config) -> str:
    """One line: strategy, stock list, and every setting that differs from its default."""
    diff = [f"{f.name}={getattr(obj, f.name)}" for obj, base in ((c.rules, rules_mod.Rules()),
                                                                (c.p, c.strat.Settings()))
            for f in fields(obj) if getattr(obj, f.name) != getattr(base, f.name)]
    extra = f"; changed in .env: {', '.join(diff)}" if diff else ""
    return f"Strategy {c.strategy_name}, stocks {c.universe}" + extra
