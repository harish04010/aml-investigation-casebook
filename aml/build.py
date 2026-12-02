"""python -m aml.build  ->  data/aml.duckdb (if missing), out/results.json and site/data.json"""
import json
from pathlib import Path

from . import load
from .cases import build_all
from .rules import BY_KEY, RULES, alerts, prepare
from .tuning import SPLIT, best_under_budget, precompute, score

ROOT = Path(__file__).resolve().parent.parent
BUDGETS = (150, 300, 600, 1200, 2400)
CHOSEN_BUDGET = 600


def main():
    con = load.connect()
    if not con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = 'txu'").fetchone()[0]:
        load.build(con)
    prepare(con)
    q = lambda s, p=(): con.execute(s, list(p)).fetchall()
    one = lambda s, p=(): con.execute(s, list(p)).fetchone()

    n_tx, n_l, first, last = one("SELECT count(*), sum(is_laundering), min(ts)::DATE::TEXT, max(ts)::DATE::TEXT FROM txu")
    active = one("SELECT count(*) FROM (SELECT src a FROM e UNION SELECT dst FROM e)")[0]
    n_truth = one("SELECT count(*) FROM truth_accounts")[0]
    dataset = {
        "transactions": n_tx, "laundering": int(n_l), "first": first, "last": last, "active_accounts": active,
        "laundering_accounts": n_truth, "base_rate": round(n_truth / active, 4),
        "currencies": one("SELECT count(*) FROM fx")[0], "banks": one("SELECT count(DISTINCT b) FROM (SELECT from_bank b FROM txu UNION SELECT to_bank FROM txu)")[0],
        "schemes": one("SELECT count(*) FROM attempts")[0], "scheme_tx": one("SELECT count(*) FROM pattern_rows")[0],
        "typologies": [{"typology": t, "schemes": n} for t, n in q("SELECT typology, count(*) FROM attempts GROUP BY 1 ORDER BY 2 DESC")],
        "formats": [{"format": f, "n": n, "laundering": int(l), "share_of_laundering": round(l / n_l, 4), "rate": round(l / n, 5)}
                    for f, n, l in q("SELECT fmt, count(*), sum(is_laundering) FROM txu GROUP BY 1 ORDER BY 2 DESC")],
        "fx": [{"currency": c, "usd": round(u, 6), "n": n} for c, u, n in q("SELECT currency, usd_per_unit, n FROM fx ORDER BY n DESC NULLS FIRST")],
    }
    structuring = [{"bucket": int(b), "n": n, "laundering": int(l), "rate": round(l / n, 5)} for b, n, l in
                   q("SELECT floor(usd / 1000) * 1000 b, count(*), sum(is_laundering) FROM txu WHERE usd >= 5000 AND usd < 15000 GROUP BY 1 ORDER BY 1")]
    hubs = [{"account": a, "entity": en, "bank": bn, "schemes": n} for a, n, en, bn in q("""
        SELECT aa.a, count(DISTINCT attempt_id) n, any_value(ac.entity_name), any_value(ac.bank_name)
        FROM attempt_accounts aa LEFT JOIN accounts ac ON ac.account = aa.a GROUP BY aa.a ORDER BY n DESC, aa.a LIMIT 10""")]
    scheme_dist = [{"schemes": s, "accounts": n} for s, n in q("""SELECT n, count(*) FROM (SELECT a, count(DISTINCT attempt_id) n FROM attempt_accounts GROUP BY a) GROUP BY 1 ORDER BY 1""")]

    full, tune, test = precompute(con), precompute(con, "tune"), precompute(con, "test")
    rules = []
    for r in RULES:
        sweep = [{"t": t, **score(full, full["sets"][r.key][t])} for t in r.sweep]
        rules.append({"key": r.key, "name": r.name, "red_flag": r.red_flag, "param": r.param, "unit": r.unit, "sweep": sweep})
    tuning = []
    for b in BUDGETS:
        th, s_tune = best_under_budget(tune, b)
        acc_test = set().union(*(test["sets"][k][t] for k, t in th.items() if t is not None))
        tuning.append({"budget": b, "thresholds": th, "tune": s_tune, "test": score(test, acc_test)})
    chosen = next(x for x in tuning if x["budget"] == CHOSEN_BUDGET)["thresholds"]

    # the production queue: chosen thresholds over the whole period
    fired: dict[str, dict] = {}
    for k, t in chosen.items():
        if t is None:
            continue
        for a, dates, m in alerts(con, BY_KEY[k], t):
            f = fired.setdefault(a, {"account": a, "rules": [], "first": str(dates[0]), "metrics": {}})
            f["rules"].append(k)
            f["metrics"][k] = float(m)
            f["first"] = min(f["first"], str(dates[0]))
    queue_set = set(fired)
    q_score = score(full, queue_set)
    by_rule = {k: score(full, {a for a, f in fired.items() if k in f["rules"]}) for k, t in chosen.items() if t is not None}
    multi = {a for a, f in fired.items() if len(f["rules"]) > 1}
    typ = {}
    for ty, aid, a in q("SELECT typology, attempt_id, a FROM attempt_accounts"):
        d = typ.setdefault(ty, {"typology": ty, "schemes": set(), "hit": set()})
        d["schemes"].add(aid)
        if a in queue_set:
            d["hit"].add(aid)
    coverage = sorted(({"typology": d["typology"], "schemes": len(d["schemes"]), "hit": len(d["hit"])} for d in typ.values()),
                      key=lambda x: -x["hit"] / x["schemes"])
    prof = {a: (en, bn) for a, en, bn in q("SELECT account, entity_name, bank_name FROM accounts WHERE account IN (SELECT unnest(?))", [list(queue_set)])}
    order = {"round_trip": 0, "funnel": 1, "dispersal": 2, "pass_through": 3, "structuring": 4}
    rows = sorted(fired.values(), key=lambda f: (-len(f["rules"]), min(order[k] for k in f["rules"]), -max(f["metrics"].values()), f["account"]))
    queue_rows = [{**f, "entity": prof.get(f["account"], ("", ""))[0], "bank": prof.get(f["account"], ("", ""))[1],
                   "truth": f["account"] in full["truth"]} for f in rows[:30]]
    # above/below the line: the band just under each chosen threshold
    below = []
    for k, t in chosen.items():
        if t is None:
            continue
        sw = list(BY_KEY[k].sweep)
        i = sw.index(t)
        if i > 0:
            band = full["sets"][k][sw[i - 1]] - full["sets"][k][t]
            below.append({"rule": k, "threshold": t, "below": sw[i - 1], **score(full, band)})

    cases = build_all(con)
    for c in cases:
        c.pop("_accounts", None)
    out = {"dataset": dataset, "structuring": structuring, "hubs": hubs, "scheme_distribution": scheme_dist,
           "rules": rules, "tuning": tuning, "split": SPLIT, "chosen_budget": CHOSEN_BUDGET, "chosen": chosen,
           "queue": {"summary": q_score, "by_rule": by_rule, "multi_rule": score(full, multi), "coverage": coverage,
                     "rows": queue_rows, "below_the_line": below},
           "cases": cases}
    (ROOT / "out").mkdir(exist_ok=True)
    (ROOT / "out" / "results.json").write_text(json.dumps({k: v for k, v in out.items() if k != "cases"}, indent=1, default=str))
    (ROOT / "site" / "data.json").write_text(json.dumps(out, separators=(",", ":"), default=str))
    print("queue:", q_score, "\nby rule:", by_rule, "\nmulti-rule:", score(full, multi), "\nbelow the line:", below)
    print("site/data.json", round((ROOT / "site" / "data.json").stat().st_size / 1024), "KB")


if __name__ == "__main__":
    main()
