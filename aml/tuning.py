"""
Capacity-based tuning. A monitoring team can only work so many alerts, so thresholds are chosen together:
among every combination of rule thresholds whose combined alert volume fits the team's budget, pick the one
that reaches the most laundering schemes, then the most laundering accounts.
"""
import itertools
from collections import defaultdict

from .rules import RULES, alerts


SPLIT = "2022-09-06"   # tune on Sep 1-5, test on Sep 6 onward (IBM recommends a chronological split)


def precompute(con, period: str | None = None) -> dict:
    """period: None (all), "tune" (alerts and laundering before SPLIT) or "test" (on/after SPLIT)."""
    def keep(dates):   # the account fired at least once inside the period
        return period is None or any((str(d) < SPLIT) == (period == "tune") for d in dates)
    sets = {r.key: {t: {a for a, ds, _ in alerts(con, r, t) if keep(ds)} for t in r.sweep} for r in RULES}
    cmp = {"tune": f"< '{SPLIT}'", "test": f">= '{SPLIT}'"}.get(period, "IS NOT NULL")
    truth = {a for (a,) in con.execute(f"""SELECT DISTINCT a FROM (SELECT src a, ts FROM txu WHERE is_laundering = 1
                                            UNION ALL SELECT dst, ts FROM txu WHERE is_laundering = 1) WHERE ts {cmp}""").fetchall()}
    member = defaultdict(set)
    rows = con.execute(f"""SELECT p.attempt_id, a.a FROM (SELECT attempt_id, min(strptime(ts, '%Y/%m/%d %H:%M')) start FROM pattern_rows GROUP BY 1) p
                           JOIN attempt_accounts a USING (attempt_id) WHERE p.start {cmp}""").fetchall()
    for aid, a in rows:
        member[a].add(aid)
    n_attempts = len({aid for aid, _ in rows})
    return {"sets": sets, "truth": truth, "member": member, "n_attempts": n_attempts}


def score(pre: dict, accounts: set) -> dict:
    tp = len(accounts & pre["truth"])
    schemes = set().union(*(pre["member"].get(a, set()) for a in accounts)) if accounts else set()
    return {"alerts": len(accounts), "true": tp, "precision": round(tp / max(len(accounts), 1), 4),
            "recall": round(tp / len(pre["truth"]), 4), "schemes": len(schemes),
            "scheme_coverage": round(len(schemes) / pre["n_attempts"], 4)}


def best_under_budget(pre: dict, budget: int, rules=RULES) -> tuple[dict, dict]:
    keys = [r.key for r in rules]
    options = [list(r.sweep) + [None] for r in rules]          # None = rule switched off
    best = None
    for combo in itertools.product(*options):
        acc = set().union(*(pre["sets"][k][t] for k, t in zip(keys, combo) if t is not None))
        if len(acc) > budget:
            continue
        s = score(pre, acc)
        key = (s["schemes"], s["true"], -s["alerts"])
        if best is None or key > best[0]:
            best = (key, dict(zip(keys, combo)), s)
    return best[1], best[2]
