"""
Assembles the evidence an investigator reviews for an alerted account: who the customer is, what else they hold,
every transaction, how money moved over time, and who the counterparties are. Narratives are written from this
output, so every figure in a case file traces back to the data. Ground truth is attached separately, and only
after the decision.
"""
from collections import Counter

FMT_DATE = "%Y-%m-%d %H:%M"


def profile(con, a: str) -> dict:
    r = con.execute("SELECT bank_name, entity_id, entity_name, entity_type FROM accounts WHERE account = ?", [a]).fetchone()
    others = con.execute("SELECT account, bank_name FROM accounts WHERE entity_id = ? AND account <> ? ORDER BY bank_name", [r[1], a]).fetchall()
    return {"account": a, "bank": r[0], "entity_id": r[1], "entity": r[2], "entity_type": r[3],
            "other_accounts": [{"account": x, "bank": b} for x, b in others]}


def transactions(con, a: str) -> list[dict]:
    rows = con.execute(f"""
        SELECT strftime(t.ts, '{FMT_DATE}'), CASE WHEN t.src = ? AND t.dst = ? THEN 'SELF' WHEN t.src = ? THEN 'OUT' ELSE 'IN' END,
               CASE WHEN t.src = ? THEN t.dst ELSE t.src END, t.amt_paid, t.cur_paid, t.amt_received, t.cur_received, t.usd, t.fmt,
               c.entity_name, c.bank_name, t.tx_id
        FROM txu t LEFT JOIN accounts c ON c.account = CASE WHEN t.src = ? THEN t.dst ELSE t.src END
        WHERE t.src = ? OR t.dst = ? ORDER BY t.ts, t.tx_id""", [a, a, a, a, a, a, a]).fetchall()
    return [{"ts": r[0], "dir": r[1], "cp": r[2], "amt_paid": round(r[3], 2), "cur_paid": r[4], "amt_received": round(r[5], 2),
             "cur_received": r[6], "usd": round(r[7], 2), "fmt": r[8], "cp_entity": r[9], "cp_bank": r[10], "tx_id": r[11]} for r in rows]


def summarize(txs: list[dict]) -> dict:
    ins = [t for t in txs if t["dir"] == "IN"]
    outs = [t for t in txs if t["dir"] == "OUT"]
    days = Counter(t["ts"][:10] for t in txs)
    return {"n_tx": len(txs), "n_in": len(ins), "n_out": len(outs), "n_self": sum(t["dir"] == "SELF" for t in txs),
            "usd_in": round(sum(t["usd"] for t in ins), 2), "usd_out": round(sum(t["usd"] for t in outs), 2),
            "senders": len({t["cp"] for t in ins}), "recipients": len({t["cp"] for t in outs}),
            "first": txs[0]["ts"] if txs else None, "last": txs[-1]["ts"] if txs else None, "active_days": len(days),
            "formats": dict(Counter(t["fmt"] for t in txs).most_common()),
            "currencies": dict(Counter(t["cur_paid"] for t in txs).most_common()),
            "largest_in": max((t["usd"] for t in ins), default=0), "largest_out": max((t["usd"] for t in outs), default=0)}


def daily(txs: list[dict]) -> list[dict]:
    out: dict[str, dict] = {}
    for t in txs:
        d = out.setdefault(t["ts"][:10], {"day": t["ts"][:10], "in": 0.0, "out": 0.0})
        if t["dir"] == "IN":
            d["in"] += t["usd"]
        elif t["dir"] == "OUT":
            d["out"] += t["usd"]
    return [{**v, "in": round(v["in"], 2), "out": round(v["out"], 2)} for _, v in sorted(out.items())]


def network(txs: list[dict], limit: int = 40) -> dict:
    """One-hop counterparty network: each counterparty with money in, money out and transaction count."""
    cps: dict[str, dict] = {}
    for t in txs:
        if t["dir"] == "SELF":
            continue
        c = cps.setdefault(t["cp"], {"id": t["cp"], "entity": t["cp_entity"], "bank": t["cp_bank"], "in": 0.0, "out": 0.0, "n": 0})
        c["in" if t["dir"] == "IN" else "out"] += t["usd"]
        c["n"] += 1
    nodes = sorted(cps.values(), key=lambda c: -(c["in"] + c["out"]))[:limit]
    return {"nodes": [{**n, "in": round(n["in"], 2), "out": round(n["out"], 2)} for n in nodes], "total_counterparties": len(cps)}


def ground_truth(con, a: str, txs: list[dict]) -> dict:
    """Revealed only after the case decision."""
    ids = [t["tx_id"] for t in txs]
    lab = con.execute(f"SELECT tx_id FROM txu WHERE is_laundering = 1 AND tx_id IN ({','.join(map(str, ids)) or 'NULL'})").fetchall()
    lab = {x for (x,) in lab}
    schemes = con.execute("SELECT attempt_id, typology FROM attempt_accounts WHERE a = ? ORDER BY attempt_id", [a]).fetchall()
    return {"laundering_tx": len(lab), "total_tx": len(txs), "laundering_tx_ids": sorted(lab),
            "schemes": len(schemes), "typologies": dict(Counter(t for _, t in schemes).most_common())}


def build(con, a: str) -> dict:
    txs = transactions(con, a)
    return {"profile": profile(con, a), "summary": summarize(txs), "daily": daily(txs), "network": network(txs), "transactions": txs}
