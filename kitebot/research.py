"""Find out which strategy setup works, without fooling ourselves:  python -m kitebot.research

No settings to write. It reads the four groups in kitebot/rules.py and every strategy file:
  1. CHOOSE on the first 60% of the saved price history only: every strategy x every on/off mix
     of the buy filters (rules.FILTERS).
     Ranked by return per unit of pain (yearly return / worst fall), not final rupees.
  2. NEIGHBOURS: for the top few, nudge each number setting (rules.TWEAKS + the strategy's own
     numbers) down and up 20%. If the result collapses, it was a lucky exact number: "fragile".
  3. LUCK: run random buys (strategies/random_buys.py) with the same rules and filters, many dice
     rolls. A setup must beat most of them, or its buy signal adds nothing.
  4. TEST ONCE on the last 40%, which steps 1-3 never saw. The choice is saved to
     data/research_lock.json; running the test again after changing things is flagged, because
     the test data is no longer unseen.
Facts (rules.FACTS) and safety rules (rules.SAFETY) stay as in .env.
Steps 1-3 run in WORKERS processes at once (each keeps its own copy of the data).

WHEN to run: only when something changed. Each run saves a fingerprint (the code that decides
results, the stock list, .env facts and safety rules) and its verdict to data/research_last.json.
If nothing changed and the prices are under a year newer, it prints the last verdict and stops,
because re-picking from the same history again and again is itself a way of fooling yourself.
"""
import hashlib
import itertools
import json
import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import fields, replace
from datetime import date, timedelta

import pandas as pd

from . import backtest, config, data, delivery, rules as rules_mod, universe
from .settings import DATA_DIR
from .strategies import load as load_strategy, names as strategy_names

CHOOSE_SHARE = 0.6      # first 60% of the history to choose, last 40% kept unseen for the test
BASELINE = "random_buys"
MIN_TRADES = 30          # fewer trades than this while choosing: too little evidence to rank
TOP = 3                  # setups that get the neighbour and luck checks
NUDGE = 0.20
FRAGILE = 0.5            # a nudge keeping under half the score -> fragile
LUCK_ROLLS = 20
WORKERS = 3              # processes at once; each needs ~1.2 GB of memory
LOCK_FILE = os.path.join(DATA_DIR, "research_lock.json")
LAST_FILE = os.path.join(DATA_DIR, "research_last.json")
RERUN_AFTER_DAYS = 365   # this much newer price data is worth a fresh look even if nothing changed
# Code whose changes can change results (plus every strategy file)
RESULT_CODE = ("research.py", "rules.py", "backtest.py", "portfolio.py", "indicators.py",
               "universe.py", "delivery.py")


# ---------------------------------------------------------------- measuring one run
def measure(state, curve: pd.Series, capital: float) -> dict:
    """Final money, yearly return, worst fall, losing years, share of profit from the best stock."""
    years = len(curve) / 252
    final = float(curve.iloc[-1])
    cagr = (final / capital) ** (1 / years) - 1 if final > 0 else -1.0
    dd = float((1 - curve / curve.cummax()).max())
    by_year = curve.groupby(curve.index.str[:4]).last()
    yearly = by_year.diff().fillna(by_year.iloc[0] - capital)
    pnl = pd.Series([t["net_pnl"] for t in state.trades],
                    index=[t["symbol"] for t in state.trades], dtype=float).groupby(level=0).sum()
    profit = final - capital
    top = float(pnl.max() / profit) if profit > 0 and len(pnl) else float("nan")
    return dict(trades=len(state.trades), final=final, cagr=cagr, dd=dd,
                losing_years=int((yearly < 0).sum()), years=len(yearly), top_share=top,
                score=cagr / max(dd, 0.05))


# ---------------------------------------------------------------- one strategy's prepared data
class Lab:
    """Holds the price data once and runs any (strategy, rules, settings) over any period."""

    def __init__(self, fetch: bool = True):
        self.base_rules = config._apply_env(rules_mod.Rules())   # facts + safety as in .env
        self.industries = universe.load_universe(os.environ.get("UNIVERSE", "nifty500"))
        if fetch:
            backtest.update_candles(self.industries, backtest.START)   # at least the usual history
        self.index_df = data.load(data.INDEX_SYMBOL)
        if self.index_df is None:
            raise SystemExit("No candles saved yet and Kite not reachable (needs tunnel + today's login).")
        days = self.index_df.index
        first = (date.fromisoformat(days[0]) + timedelta(days=backtest.WARMUP_DAYS)).isoformat()
        usable = days[days >= first]
        cut = int(len(usable) * CHOOSE_SHARE)
        self.train, self.test_start = (usable[0], usable[cut - 1]), usable[cut]
        self.frames = {s: df for s in self.industries if (df := data.load(s)) is not None}
        self._panels = {}

    def panel(self, name: str, p) -> dict:
        """Indicators for every stock and day; the 2 most recent are kept (each is a few hundred MB)."""
        strat = load_strategy(name)
        free = getattr(strat, "INDICATOR_FREE", ())      # settings that don't change indicators
        key = (name, replace(p, **{f: getattr(strat.Settings(), f) for f in free}))
        if key not in self._panels:
            frames = strat.prepare(self.frames, p) if hasattr(strat, "prepare") else self.frames
            while len(self._panels) >= 2:
                self._panels.pop(next(iter(self._panels)))
            self._panels[key] = backtest.build_panel(frames, lambda df: strat.add_indicators(df, p))
        else:
            self._panels[key] = self._panels.pop(key)                  # mark as most recent
        return self._panels[key]

    def run(self, name: str, rules, p, start: str, end: str | None = None) -> dict:
        strat = load_strategy(name)
        state, curve = backtest.run(strat, rules, p, self.frames, self.industries, self.index_df,
                                    start=start, end=end, panel=self.panel(name, p))
        return measure(state, curve, rules.capital)

    def index_return(self, start: str, end: str | None = None) -> float:
        c = self.index_df["close"].loc[start:end] if end else self.index_df["close"].loc[start:]
        return float(c.iloc[-1] / c.iloc[0] - 1)


# ---------------------------------------------------------------- the four steps
def filter_mixes():
    for flags in itertools.product((False, True), repeat=len(rules_mod.FILTERS)):
        yield dict(zip(rules_mod.FILTERS, flags))


def label(name: str, mix: dict) -> str:
    on = [k.split("_")[0] if k != "avoid_warnings" else "warnings" for k, v in mix.items() if v]
    return f"{name} + {'+'.join(on)}" if on else name


_LAB = None


def _start_worker():
    global _LAB
    _LAB = Lab(fetch=False)


def _job(kind: str, name: str, mix: dict, extra):
    """One unit of work in a worker process."""
    lab = _LAB
    rules = replace(lab.base_rules, **mix)
    if kind == "search":                    # all filter mixes of one strategy (one indicator calc)
        p = load_strategy(name).Settings()
        return [dict(name=name, mix=m, **lab.run(name, replace(lab.base_rules, **m), p, *lab.train))
                for m in filter_mixes()]
    if kind == "nudge":                     # one nudged setting
        what, rule_change, p_change = extra
        p = replace(load_strategy(name).Settings(), **p_change)
        return what, lab.run(name, replace(rules, **rule_change), p, *lab.train)["score"]
    if kind == "luck":                      # all dice rolls for one filter mix (one indicator calc)
        base = load_strategy(BASELINE).Settings()
        return [lab.run(BASELINE, rules, replace(base, seed=i), *lab.train)["score"]
                for i in range(LUCK_ROLLS)]


def search(pool, lab: Lab) -> list:
    names = [n for n in strategy_names() if n != BASELINE]
    print(f"Step 1: {len(names)} strategies x {2 ** len(rules_mod.FILTERS)} filter mixes "
          f"= {len(names) * 2 ** len(rules_mod.FILTERS)} setups, on {lab.train[0]}..{lab.train[1]} only")
    rows = []
    for f in as_completed([pool.submit(_job, "search", n, {}, None) for n in names]):
        for r in f.result():
            rows.append(r)
            print(f"  {label(r['name'], r['mix']):<36} score {r['score']:+.2f}  Rs {r['final']:>10,.0f}  "
                  f"fall {r['dd']:.0%}  trades {r['trades']}", flush=True)
    return sorted(rows, key=lambda r: (r["trades"] >= MIN_TRADES, r["score"]), reverse=True)


def nudges(rules, p):
    """(what, rule_change, p_change) for every number setting moved down and up by NUDGE.
    A setting at 0 (e.g. trail_ratio=0: "no trailing") is a choice, not a number to nudge."""
    targets = [(rules, f.name, "rules") for f in fields(rules) if f.name in rules_mod.TWEAKS]
    targets += [(p, f.name, "p") for f in fields(p)
                if isinstance(getattr(p, f.name), (int, float)) and not isinstance(getattr(p, f.name), bool)]
    for obj, field, which in targets:
        v = getattr(obj, field)
        if v == 0:
            continue
        for k in (1 - NUDGE, 1 + NUDGE):
            new = type(v)(round(v * k)) if isinstance(v, int) else v * k
            if new == v:
                new = v + (1 if k > 1 else -1)
            change = {field: new}
            yield (f"{field}={new:g}", change if which == "rules" else {}, change if which == "p" else {})


def check(pool, lab: Lab, top: list) -> list:
    """Steps 2-3 for the top setups, all submitted at once. Returns (row, worst_nudge, beats)."""
    jobs = {}
    for i, r in enumerate(top):
        rules, p = replace(lab.base_rules, **r["mix"]), load_strategy(r["name"]).Settings()
        for n in nudges(rules, p):
            jobs[pool.submit(_job, "nudge", r["name"], r["mix"], n)] = (i, "nudge")
        jobs[pool.submit(_job, "luck", r["name"], r["mix"], None)] = (i, "luck")
    worst = [(None, float("inf"))] * len(top)
    beats = [0.0] * len(top)
    for f in as_completed(jobs):
        i, kind = jobs[f]
        if kind == "nudge":
            what, score = f.result()
            if score < worst[i][1]:
                worst[i] = (what, score)
        else:
            scores = f.result()
            beats[i] = sum(top[i]["score"] > s for s in scores) / len(scores)
    return list(zip(top, worst, beats))


def test_once(lab: Lab, row: dict) -> dict:
    chosen = dict(strategy=row["name"], **row["mix"])
    prev = json.load(open(LOCK_FILE)) if os.path.exists(LOCK_FILE) else None
    runs = (prev or {}).get("test_runs", 0)
    if prev and prev.get("chosen") != chosen:
        print(f"WARNING: the choice changed since the last test ({prev['chosen']}). "
              "The test period has been seen before, so this test is no longer a fair one.")
    elif runs:
        print(f"Note: this exact setup was already tested {runs} time(s); same answer as before.")
    m = lab.run(row["name"], replace(lab.base_rules, **row["mix"]),
                load_strategy(row["name"]).Settings(), lab.test_start)
    os.makedirs(DATA_DIR, exist_ok=True)
    json.dump(dict(chosen=chosen, train=lab.train, test_start=lab.test_start, test_runs=runs + 1,
                   last_run=str(date.today()), test_final=m["final"]), open(LOCK_FILE, "w"), indent=1)
    return m


# ---------------------------------------------------------------- when to run
def fingerprint(lab: Lab) -> dict:
    """{what: hash} for everything that can change the results."""
    here = os.path.dirname(os.path.abspath(__file__))
    files = [os.path.join(here, f) for f in RESULT_CODE]
    files += sorted(os.path.join(here, "strategies", f) for f in os.listdir(os.path.join(here, "strategies"))
                    if f.endswith(".py"))
    out = {os.path.relpath(f, here).replace(os.sep, "/"):
           hashlib.sha256(open(f, "rb").read().replace(b"\r\n", b"\n")).hexdigest()[:12] for f in files}
    out["stock list"] = os.environ.get("UNIVERSE", "nifty500")
    out[".env facts and safety rules"] = hashlib.sha256(repr(
        [(f, getattr(lab.base_rules, f)) for f in rules_mod.FACTS + rules_mod.SAFETY]).encode()).hexdigest()[:12]
    return out


def reasons_to_run(lab: Lab, prints: dict) -> list:
    """Why a fresh run is worth it; empty means it isn't."""
    if not os.path.exists(LAST_FILE):
        return ["no earlier research run"]
    last = json.load(open(LAST_FILE, encoding="utf-8"))
    old = last.get("fingerprint", {})
    why = [f"{k} changed" if k in old else f"{k} is new" for k in prints if old.get(k) != prints[k]]
    why += [f"{k} was removed" for k in old if k not in prints]
    newer = (date.fromisoformat(lab.index_df.index[-1]) - date.fromisoformat(last["data_until"])).days
    if newer >= RERUN_AFTER_DAYS:
        why.append(f"prices are {newer} days newer than last time")
    return why


# ---------------------------------------------------------------- report
def main():
    lab = Lab()
    prints = fingerprint(lab)
    why = reasons_to_run(lab, prints)
    if not why:
        last = json.load(open(LAST_FILE, encoding="utf-8"))
        print(f"Nothing changed since the research on {last['run_date']} (prices then up to "
              f"{last['data_until']}), so no new run: re-picking from the same history is a way of "
              "fooling yourself. Last verdict:\n" + last["verdict"])
        return
    print("Running research: " + "; ".join(why) + ".")
    delivery.refresh(list(lab.index_df.index))          # fetch once here, not in every worker
    with ProcessPoolExecutor(WORKERS, initializer=_start_worker) as pool:
        ranked = search(pool, lab)
        report(lab, ranked)
        top = [r for r in ranked if r["trades"] >= MIN_TRADES][:TOP]
        print(f"\nSteps 2-3: checking the top {TOP} (nudges of {NUDGE:.0%}; {LUCK_ROLLS} random-buy runs)...")
        checked = check(pool, lab, top)
    verdict = finish(lab, checked)
    os.makedirs(DATA_DIR, exist_ok=True)
    json.dump(dict(run_date=str(date.today()), data_until=lab.index_df.index[-1], fingerprint=prints,
                   verdict=verdict), open(LAST_FILE, "w", encoding="utf-8"), indent=1)


def report(lab: Lab, ranked: list) -> None:
    idx = lab.index_return(*lab.train)
    print(f"\nRanked on {lab.train[0]}..{lab.train[1]} (holding the Nifty 500: {idx:+.0%}; "
          f"score = yearly return / worst fall; min {MIN_TRADES} trades):")
    print(f"{'setup':<36}{'score':>7}{'Rs 1L ->':>11}{'fall':>6}{'lost yrs':>9}{'best stock':>11}{'trades':>7}")
    for r in ranked:
        top = "n/a" if r["top_share"] != r["top_share"] else f"{r['top_share']:.0%}"
        flag = "" if r["trades"] >= MIN_TRADES else "  (too few trades)"
        print(f"{label(r['name'], r['mix']):<36}{r['score']:>+7.2f}{r['final']:>11,.0f}{r['dd']:>6.0%}"
              f"{r['losing_years']:>5}/{r['years']:<3}{top:>11}{r['trades']:>7}{flag}")



def finish(lab: Lab, checked: list) -> str:
    """Print the checks and the final test; return the verdict text (also saved for next time)."""
    lines, passed = [], []
    for r, (what, worst), beats in checked:
        fragile = worst < FRAGILE * r["score"]
        lucky = beats < 0.8
        verdict = ("fragile" if fragile else "") + (" + " if fragile and lucky else "") + \
                  ("no better than luck" if lucky else "")
        lines.append(f"  {label(r['name'], r['mix']):<36} worst nudge {what}: score {worst:+.2f} "
                     f"(was {r['score']:+.2f}); beats {beats:.0%} of random runs -> {verdict or 'PASS'}")
        if not verdict:
            passed.append(r)
    if not passed:
        lines.append("\nNothing passed both checks, so nothing is worth testing on the unseen period. "
                     "Not running the test keeps that data unseen for a future idea.")
    else:
        best = passed[0]
        lines.append(f"\nStep 4: tested {label(best['name'], best['mix'])} once on {lab.test_start}..today")
        m = test_once(lab, best)
        lines.append(f"  Rs 1 lakh -> Rs {m['final']:,.0f}  (holding the Nifty 500: "
                     f"Rs {100_000 * (1 + lab.index_return(lab.test_start)):,.0f}); worst fall {m['dd']:.0%}, "
                     f"lost {m['losing_years']}/{m['years']} years, trades {m['trades']}")
        lines.append("Note: uses today's Nifty 500 list (survivorship bias flatters every result).")
    text = "\n".join(lines)
    print(text)
    return text


if __name__ == "__main__":
    main()
