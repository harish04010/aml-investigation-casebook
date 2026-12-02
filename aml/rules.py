"""
Transaction-monitoring rules. Each rule alerts on an account (the unit an investigator opens a case on),
looking at activity in a rolling window, and names the red flag it is looking for.

Deliberately NOT used: payment type. In this dataset ACH carries 87% of laundering, so a rule on ACH would
score well here and be useless at a real bank, where ACH is payroll, rent and bills.
"""
from dataclasses import dataclass

import duckdb

WINDOW_DAYS = 3


@dataclass(frozen=True)
class Rule:
    key: str
    name: str
    red_flag: str            # what an investigator calls it
    param: str               # the threshold being tuned
    unit: str
    default: float
    sweep: tuple
    sql: str                 # returns (a, anchor, metric) for a threshold {t}


W = f"(SELECT unnest(range(0, {WINDOW_DAYS})) o)"
RULES = [
    Rule("funnel", "Funnel account", "Many unrelated senders paying into one account, then the money moving on",
         "distinct senders in 3 days", "senders", 8, (4, 5, 6, 8, 10, 12, 16),
         f"""SELECT x.a, x.d + CAST(w.o AS INT) AS anchor, count(DISTINCT x.c) AS metric
             FROM din x JOIN {W} w ON true GROUP BY 1, 2 HAVING count(DISTINCT x.c) >= {{t}}
               AND (SELECT coalesce(sum(outt), 0) FROM flows f WHERE f.a = x.a AND f.d BETWEEN x.d + CAST(w.o AS INT) - {WINDOW_DAYS - 1} AND x.d + CAST(w.o AS INT) + 2)
                   >= 0.5 * (SELECT sum(inn) FROM flows f WHERE f.a = x.a AND f.d BETWEEN x.d + CAST(w.o AS INT) - {WINDOW_DAYS - 1} AND x.d + CAST(w.o AS INT))"""),
    Rule("dispersal", "Rapid dispersal", "One account paying out to many recipients in a short burst",
         "distinct recipients in 3 days", "recipients", 10, (4, 6, 8, 10, 12, 16, 20),
         f"""SELECT x.a, x.d + CAST(w.o AS INT) AS anchor, count(DISTINCT x.c) AS metric
             FROM dout x JOIN {W} w ON true GROUP BY 1, 2 HAVING count(DISTINCT x.c) >= {{t}}"""),
    Rule("pass_through", "Pass-through", "Money arriving and leaving within days, at nearly the same total",
         "money in over 3 days", "USD", 25000, (5000, 10000, 25000, 50000, 100000, 250000),
         f"""SELECT a, anchor, i AS metric FROM (
               SELECT f.a, f.d + CAST(w.o AS INT) AS anchor, sum(inn) i, sum(outt) o
               FROM flows f JOIN {W} w ON true GROUP BY 1, 2)
             WHERE i >= {{t}} AND o BETWEEN 0.9 * i AND 1.1 * i"""),
    Rule("round_trip", "Round-tripping", "Money returning to the account it left, through one or two others, within 7 days",
         "smallest leg", "USD", 1000, (250, 500, 1000, 2500, 5000, 10000),
         """SELECT a, anchor, metric FROM (
               SELECT x.src a, CAST(x.ts AS DATE) anchor, least(x.usd, y.usd) metric FROM e x
                 JOIN e y ON y.src = x.dst AND y.dst = x.src AND y.ts >= x.ts AND y.ts <= x.ts + INTERVAL 7 DAY
                 WHERE x.usd >= {t} AND y.usd >= {t}
               UNION ALL
               SELECT x.src, CAST(x.ts AS DATE), least(x.usd, y.usd, z.usd) FROM e x
                 JOIN e y ON y.src = x.dst AND y.dst <> x.src AND y.ts >= x.ts AND y.ts <= x.ts + INTERVAL 7 DAY
                 JOIN e z ON z.src = y.dst AND z.dst = x.src AND z.ts >= y.ts AND z.ts <= x.ts + INTERVAL 7 DAY
                 WHERE x.usd >= {t} AND y.usd >= {t} AND z.usd >= {t})"""),
    Rule("structuring", "Structuring", "Repeated cash just under the $10,000 reporting threshold",
         "cash transactions of $8,000-$9,999 in 7 days", "transactions", 3, (2, 3, 4, 5),
         """SELECT src a, min(CAST(ts AS DATE)) anchor, count(*) metric FROM txu
             WHERE fmt = 'Cash' AND usd BETWEEN 8000 AND 9999.99
             GROUP BY src, floor(epoch(ts) / (7 * 86400)) HAVING count(*) >= {t}"""),
]
BY_KEY = {r.key: r for r in RULES}


def prepare(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("CREATE OR REPLACE TABLE e AS SELECT tx_id, ts, src, dst, usd, fmt, CAST(ts AS DATE) d FROM txu WHERE NOT self_transfer")
    con.execute("CREATE OR REPLACE TABLE din AS SELECT DISTINCT dst a, src c, d FROM e")
    con.execute("CREATE OR REPLACE TABLE dout AS SELECT DISTINCT src a, dst c, d FROM e")
    con.execute("""CREATE OR REPLACE TABLE flows AS SELECT a, d, sum(inn) inn, sum(outt) outt FROM (
                     SELECT dst a, d, usd inn, 0 outt FROM e UNION ALL SELECT src, d, 0, usd FROM e) GROUP BY 1, 2""")
    # ground truth, used ONLY for scoring
    con.execute("CREATE OR REPLACE TABLE truth_accounts AS SELECT DISTINCT a FROM (SELECT src a FROM txu WHERE is_laundering = 1 UNION SELECT dst FROM txu WHERE is_laundering = 1)")
    con.execute("""CREATE OR REPLACE TABLE attempt_accounts AS
                     SELECT DISTINCT attempt_id, typology, a FROM (SELECT attempt_id, typology, src a FROM pattern_rows UNION ALL SELECT attempt_id, typology, dst FROM pattern_rows)""")


def alerts(con, rule: Rule, t: float) -> list[tuple]:
    """(account, every date the rule fires, peak metric) for each account the rule fires on at threshold t."""
    return con.execute(f"SELECT a, list(DISTINCT anchor ORDER BY anchor), max(metric) FROM ({rule.sql.format(t=t)}) GROUP BY a").fetchall()


def evaluate(con, accounts: set[str]) -> dict:
    con.execute("CREATE OR REPLACE TEMP TABLE _al (a TEXT)")
    if accounts:
        con.executemany("INSERT INTO _al VALUES (?)", [(a,) for a in accounts])
    n_true = con.execute("SELECT count(*) FROM truth_accounts").fetchone()[0]
    tp = con.execute("SELECT count(*) FROM _al WHERE a IN (SELECT a FROM truth_accounts)").fetchone()[0]
    hit = con.execute("""SELECT typology, count(DISTINCT attempt_id) FILTER (WHERE a IN (SELECT a FROM _al)), count(DISTINCT attempt_id)
                         FROM attempt_accounts GROUP BY 1 ORDER BY 1""").fetchall()
    attempts_hit = sum(h for _, h, _ in hit)
    attempts = sum(n for _, _, n in hit)
    return {"alerts": len(accounts), "true": tp, "precision": round(tp / max(len(accounts), 1), 4),
            "recall": round(tp / n_true, 4), "attempts_hit": attempts_hit, "attempts": attempts,
            "attempt_coverage": round(attempts_hit / attempts, 4),
            "by_typology": {ty: [h, n] for ty, h, n in hit}}
