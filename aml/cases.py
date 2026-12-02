"""
Four investigations worked from the alert queue, with four different outcomes. The written analysis uses only
what an investigator would have: customer profile, transactions, counterparties and linked accounts. Figures are
computed from the data at build time. IBM's laundering labels are attached afterwards as a check on the decision.

Cases were chosen from the queue to show a range of outcomes, not at random.
"""
from . import evidence as E

TRAINING = "Training exercise on IBM's synthetic AML dataset. Fictional entities; not a real filing."


def usd(x: float) -> str:
    return f"${x:,.0f}"


def eur(x: float) -> str:
    return f"€{x:,.2f}"


def _pair(con, a, b):
    """Transfers a->b: count, original-currency total, USD total, first and last day."""
    n, amt, us, first, last, biggest = con.execute("""SELECT count(*), coalesce(sum(amt_paid), 0), coalesce(sum(usd), 0), min(ts), max(ts), max(amt_paid)
                          FROM txu WHERE src = ? AND dst = ?""", [a, b]).fetchone()
    day = lambda d: d.strftime("%B ") + str(d.day)     # dates compared as dates, then formatted (text sorts "14" before "9")
    return n, amt, us, day(first), day(last), biggest


def case_a(con) -> dict:
    ES, FI = "23691:8021353D0", "15231:80266F880"
    es, fi = E.build(con, ES), E.build(con, FI)
    f2e, e2f = _pair(con, FI, ES), _pair(con, ES, FI)
    both_days = con.execute("""SELECT count(*) FROM (SELECT CAST(ts AS DATE) FROM txu WHERE (src=? AND dst=?) OR (src=? AND dst=?)
                               GROUP BY 1 HAVING count(DISTINCT src) = 2)""", [ES, FI, FI, ES]).fetchone()[0]
    src = next(n for n in fi["network"]["nodes"] if n["entity"] == "Partnership #2370")
    sea = next(n for n in fi["network"]["nodes"] if n["entity"] == "Partnership #5771")
    src_n = con.execute("SELECT count(*) FROM txu WHERE dst = ? AND src = (SELECT account FROM accounts WHERE entity_name = 'Partnership #2370' AND bank_name = 'Oasis Thrift')", [FI]).fetchone()[0]
    sea_n = con.execute("SELECT count(*) FROM txu WHERE src = ? AND dst = (SELECT account FROM accounts WHERE entity_name = 'Partnership #5771' AND bank_name = 'Sea Bank')", [FI]).fetchone()[0]
    fx = con.execute("SELECT count(*), coalesce(sum(usd), 0) FROM txu WHERE src = ? AND dst = ? AND cur_received = 'US Dollar' AND cur_paid = 'Euro'", [FI, FI]).fetchone()
    layered = f2e[2] + e2f[2]
    total = layered + src["in"]
    gap = fi["summary"]["usd_out"] - fi["summary"]["usd_in"]
    return {
        "id": "A", "title": "Two accounts passing money back and forth",
        "subject": es["profile"], "related": fi["profile"],
        "alert": {"rule": "round_trip", "name": "Round-tripping", "detail": "Money left this account and came back from the same counterparty within 7 days, with every leg over $5,000."},
        "disposition": "SAR", "disposition_label": "Escalated · SAR recommended",
        "summary": (f"Two sole proprietorships in Spain and Finland exchanged {f2e[0] + e2f[0]} ACH transfers in 14 days, "
                    f"{usd(layered)} in total, moving money in both directions on {both_days} separate days. Funds entering the Finnish "
                    f"account by cheque were converted to US dollars and paid out to a third party."),
        "facts": [
            ["Finland → Spain", f"{f2e[0]} transfers · {eur(f2e[1])} ({usd(f2e[2])}) · {f2e[3]} to {f2e[4]}"],
            ["Spain → Finland", f"{e2f[0]} transfers · {eur(e2f[1])} ({usd(e2f[2])}) · {e2f[3]} to {e2f[4]}"],
            ["Days with money moving both ways", str(both_days)],
            ["Funds in (Finland)", f"{src_n} cheques from Partnership #2370, Oasis Thrift · {usd(src['in'])}"],
            ["Converted EUR → USD (Finland)", f"{fx[0]} internal conversions · {usd(fx[1])}"],
            ["Funds out (Finland)", f"{sea_n} payments to Partnership #5771, Sea Bank · {usd(sea['out'])}"],
            ["Other accounts held", f"Spain subject: {len(es['profile']['other_accounts'])} (Belgium, France and elsewhere) · Finland subject: {len(fi['profile']['other_accounts'])} (Netherlands)"],
        ],
        "steps": [
            "Reviewed the alerted account: 72 transactions, all in euros, almost all with one counterparty.",
            "Identified that counterparty as a second sole proprietorship in Finland and pulled its full activity.",
            "Traced money into the network (cheques from a partnership at Oasis Thrift) and out of it (US-dollar payments to a partnership at Sea Bank).",
            "Checked linked accounts: both owners hold accounts at other banks in other countries.",
            "Compared the Finnish account's outflows with its inflows to size what can't be explained.",
        ],
        "red_flags": [
            ["Round-tripping", f"Money moved in both directions between the same two accounts on {both_days} of 14 days, with no visible goods or services in return."],
            ["Layering", f"{f2e[0] + e2f[0]} transfers of up to {eur(max(f2e[5], e2f[5]))} each between two small businesses in different countries."],
            ["Currency conversion before exit", f"The Finnish account converted {usd(fx[1])} from euros to dollars in {fx[0]} internal transfers, then paid out {usd(sea['out'])} in dollars."],
            ["Activity beyond the customer profile", f"Sole proprietorships moving {usd(total)} through the network in two weeks; the Finnish account paid out {usd(gap)} more than it received."],
            ["Accounts at many institutions", "The two owners hold accounts at banks in at least five countries: Spain, Belgium, France, Finland and the Netherlands."],
        ],
        "decision": ("Escalate and file a SAR. The back-and-forth transfers have no apparent business purpose, and together with the "
                     "conversion to dollars and payment to a third party they fit the layering stage of money laundering. Request "
                     "source-of-funds documentation for the Finnish account, and refer Partnership #2370 and Partnership #5771 for review."),
        "sar": (
            f"{TRAINING}\n\n"
            f"This report concerns suspected layering of funds through two sole proprietorships, Sole Proprietorship #23554 "
            f"(account 8021353D0, Spain Bank #81) and Sole Proprietorship #23807 (account 80266F880, Finland Bank #109), between "
            f"September 1 and September 14, 2022. Suspicious activity totals approximately {usd(total)} (US-dollar equivalent).\n\n"
            f"Between {f2e[3]} and {f2e[4]}, the Finnish account sent {f2e[0]} ACH transfers totaling {eur(f2e[1])} to the Spanish account, "
            f"and the Spanish account sent {e2f[0]} ACH transfers totaling {eur(e2f[1])} back. Funds moved in both directions on {both_days} "
            f"separate days. No goods, services or contractual relationship explaining the transfers is evident.\n\n"
            f"During the same period the Finnish account received {src_n} cheques totaling {usd(src['in'])} from Partnership #2370 at Oasis Thrift, "
            f"converted {usd(fx[1])} from euros to US dollars through {fx[0]} transfers to itself, and made {sea_n} US-dollar payments totaling "
            f"{usd(sea['out'])} to Partnership #5771 at Sea Bank, by cash, card and cheque. The Finnish account's outflows exceeded its inflows "
            f"by {usd(gap)}; the source of those funds is not known.\n\n"
            "The pattern of rapid, circular transfers between related small businesses in different countries, followed by currency "
            "conversion and payment to a third party, is consistent with layering. The bank has requested source-of-funds information "
            "from both subjects and is reviewing Partnership #2370 and Partnership #5771. Supporting transaction records are retained."
        ),
        "_accounts": [ES, FI],
    }


def case_b(con) -> dict:
    A = "220:8012CD590"
    ev = E.build(con, A)
    t = ev["transactions"]
    dep = [x for x in t if x["dir"] == "IN" and "2022-09-09" <= x["ts"] <= "2022-09-13 23:00"]
    conv = next(x for x in t if x["dir"] == "SELF" and x["cur_received"] == "Rupee")
    outs = [x for x in t if x["dir"] == "OUT" and x["cur_paid"] == "Rupee"]
    small = min(outs, key=lambda x: x["usd"])
    big = max(outs, key=lambda x: x["usd"])
    prior = [x for x in t if x["ts"] < "2022-09-09"]
    dep_total = sum(x["usd"] for x in dep)
    return {
        "id": "B", "title": "A quiet account that suddenly collected money from 15 strangers",
        "subject": ev["profile"],
        "alert": {"rule": "funnel", "name": "Funnel account", "detail": "Six or more unrelated senders paid in within 3 days, and at least half the money moved on."},
        "disposition": "SAR", "disposition_label": "Escalated · SAR recommended",
        "summary": (f"After a quiet start to the month, a Pittsburgh sole proprietorship received {len(dep)} ACH payments from {len({x['cp'] for x in dep})} "
                    f"different senders at {len({x['cp_bank'] for x in dep})} different banks in five days, {usd(dep_total)} in total. At one minute to midnight "
                    f"it converted its balance to rupees and sent it to a single account in India."),
        "facts": [
            ["Activity before September 9", f"{len(prior)} transactions: internal reinvestments and one $0.01 cheque"],
            ["Deposits, September 9–13", f"{len(dep)} ACH payments · {usd(dep_total)} · from {len({x['cp'] for x in dep})} senders at {len({x['cp_bank'] for x in dep})} banks"],
            ["Deposit sizes", f"${min(x['usd'] for x in dep):,.2f} to ${max(x['usd'] for x in dep):,.2f}"],
            ["Conversion", f"{conv['ts']} · ${conv['amt_paid']:,.2f} → ₹{conv['amt_received']:,.2f}"],
            ["Wired out", f"{conv['ts']} · 2 transfers to {big['cp_entity']}, {big['cp_bank']}: ₹{big['amt_paid']:,.2f} and ₹{small['amt_paid']:,.2f} (${small['usd']:,.2f})"],
            ["Match", f"The smaller transfer (${small['usd']:,.2f}) equals the five days of deposits (${dep_total:,.2f}) to within a cent"],
            ["Other accounts held", f"{len(ev['profile']['other_accounts'])}, at {', '.join(sorted({o['bank'] for o in ev['profile']['other_accounts']})[:4])} and others"],
        ],
        "steps": [
            "Compared the alert period with the account's earlier activity, which was almost nothing.",
            "Reviewed every deposit: senders, banks, amounts and timing.",
            "Followed the money out: a conversion to rupees and two wires to one foreign account, all in the same minute.",
            "Matched the outgoing wire to the incoming deposits.",
            "Checked the customer's other relationships: accounts at nine other banks.",
        ],
        "red_flags": [
            ["Funnel account", f"{len(dep)} unrelated payers at {len({x['cp_bank'] for x in dep})} different banks, all paying one sole proprietorship within five days."],
            ["Sudden change in behavior", "A dormant account became a collection point overnight."],
            ["Rapid movement of funds", "The balance was converted and wired abroad on the same day as the last deposit."],
            ["Amount matching", f"The ₹{small['amt_paid']:,.2f} wire equals the deposits to the cent, as if passing on a collected sum."],
            ["High-risk geography and currency", "Funds left the US in rupees to a single foreign partnership."],
            ["Accounts at many institutions", f"The owner holds accounts at {len(ev['profile']['other_accounts']) + 1} banks."],
        ],
        "decision": ("Escalate and file a SAR. The account collected funds from many unrelated parties and sent them abroad almost "
                     "immediately, with no business explanation. Recommend a review of the customer's other nine accounts and of the "
                     "fifteen senders, who may be part of a wider collection network."),
        "sar": (
            f"{TRAINING}\n\n"
            f"This report concerns suspected use of a personal business account as a funnel account. The subject is Sole Proprietorship #628, "
            f"account 8012CD590 at National Bank of Pittsburgh. Between September 9 and September 13, 2022, the account received {len(dep)} ACH "
            f"deposits totaling {usd(dep_total)} from {len({x['cp'] for x in dep})} unrelated senders at {len({x['cp_bank'] for x in dep})} different banks, and on September 13 "
            f"transferred the funds to India.\n\n"
            f"Before September 9 the account showed only internal reinvestments and a single $0.01 cheque. The deposits ranged from "
            f"${min(x['usd'] for x in dep):,.2f} to ${max(x['usd'] for x in dep):,.2f}. At 23:59 on September 13 the subject converted ${conv['amt_paid']:,.2f} "
            f"to ₹{conv['amt_received']:,.2f} and, in the same minute, sent two transfers to {big['cp_entity']} at {big['cp_bank']}: "
            f"₹{big['amt_paid']:,.2f} and ₹{small['amt_paid']:,.2f}. The second transfer, worth ${small['usd']:,.2f}, equals the five days of deposits to within one cent. "
            f"The source of the larger transfer, worth about ${big['usd']:,.0f}, is not evident from the activity reviewed.\n\n"
            "The collection of funds from many unrelated parties, followed by immediate conversion and transfer abroad, is consistent with a "
            "funnel account used to move proceeds out of the United States. The subject holds accounts at nine other institutions, which are "
            "under review along with the fifteen remitting accounts. Supporting records are retained."
        ),
        "_accounts": [A],
    }


def case_c(con) -> dict:
    A = "1:8000F5AD0"
    ev = E.build(con, A)
    ins = [x for x in ev["transactions"] if x["dir"] == "IN"]
    out = [x for x in ev["transactions"] if x["dir"] == "OUT"]
    vals = sorted(x["usd"] for x in ins)
    return {
        "id": "C", "title": "Many senders, small amounts: a business taking card payments",
        "subject": ev["profile"],
        "alert": {"rule": "funnel", "name": "Funnel account", "detail": "Six or more unrelated senders paid in within 3 days, and at least half the money moved on."},
        "disposition": "CLOSED", "disposition_label": "Closed · no SAR",
        "summary": (f"The many senders behind this alert are card payments of ${vals[0]:,.2f} to ${vals[-1]:,.2f}, arriving on every day of the review period. "
                    "The volume is small and steady, and the money stays in the account. This is consistent with a small business taking card payments."),
        "facts": [
            ["Incoming", f"{len(ins)} payments · {usd(sum(vals))} · from {len({x['cp'] for x in ins})} different payers"],
            ["Payment type", f"{sum(x['fmt'] == 'Credit Card' for x in ins)} of {len(ins)} by credit card"],
            ["Typical payment", f"median ${vals[len(vals) // 2]:,.2f} · largest ${vals[-1]:,.2f}"],
            ["Active days", f"payments on {ev['summary']['active_days']} of 10 days"],
            ["Outgoing", f"{len(out)} ACH payment of ${out[0]['usd']:,.2f} on {out[0]['ts'][:10]}"],
        ],
        "steps": [
            "Reviewed every incoming payment: type, size and timing.",
            "Checked whether funds were moved on quickly; one modest payment left the account.",
            "Compared the pattern with what the customer type would normally show.",
        ],
        "mitigating": [
            ["Retail card payments", "All incoming payments are card transactions of a few dollars to a few hundred, the normal shape of a small merchant's receipts."],
            ["Steady over time", "Payments arrive every day rather than in a burst."],
            ["Funds stay in the account", f"Only one outgoing payment (${out[0]['usd']:,.2f}); no rapid movement of money."],
            ["Proportionate to the customer", f"{usd(sum(vals))} over ten days is unremarkable for a partnership."],
        ],
        "decision": ("Close with no SAR. The alert fired because many different payers paid in, which is exactly how a business taking card "
                     "payments looks. Recommend tuning: exclude incoming card payments under $1,000 from the funnel rule, or require a "
                     "minimum total, so it stops alerting on ordinary merchants."),
        "_accounts": [A],
    }


def case_d(con) -> dict:
    A, P = "6179:8041FFB60", "18015:8041FFB10"
    ev = E.build(con, A)
    t = ev["transactions"]
    with_p = [x for x in t if x["cp"] == P]
    reg = [x for x in t if x["cp_entity"] == "Partnership #8049"]
    big = max((x for x in t if x["dir"] == "OUT"), key=lambda x: x["usd"])
    s = ev["summary"]
    return {
        "id": "D", "title": "Two businesses paying each other",
        "subject": ev["profile"],
        "alert": {"rule": "round_trip", "name": "Round-tripping", "detail": "Money left this account and came back from the same counterparty within 7 days, with every leg over $5,000."},
        "disposition": "CLOSED", "disposition_label": "Closed · no SAR",
        "summary": ("Money did go out and come back, but between two partnerships trading with each other: uneven amounts in both directions "
                    "alongside a steady pattern of ordinary customer receipts. The account's largest payment went out before its main inflows "
                    "arrived, which is the opposite of money passing through."),
        "facts": [
            ["With Partnership #14878", "; ".join(f"{x['ts'][5:10]} {'in' if x['dir'] == 'IN' else 'out'} ${x['usd']:,.2f}" for x in with_p)],
            ["Regular receipts", f"{len(reg)} payments from Partnership #8049, in recurring pairs of ${reg[0]['usd']:,.2f} and ${reg[1]['usd']:,.2f}"],
            ["Largest payment", f"${big['usd']:,.2f} to {big['cp_entity']} on {big['ts'][:10]}, before most inflows arrived"],
            ["In and out, whole period", f"{usd(s['usd_in'])} in · {usd(s['usd_out'])} out"],
            ["Payment types", ", ".join(f"{k} {v}" for k, v in s["formats"].items())],
        ],
        "steps": [
            "Laid out every transfer with the counterparty to see whether the same money came back.",
            "Reviewed the account's other activity for context.",
            "Checked the order of events: did money arrive first and then leave (pass-through), or the other way round?",
        ],
        "mitigating": [
            ["Uneven, two-way trade", "Amounts differ in each direction and don't net to zero, which fits buying from and selling to the same partner, not cycling one sum."],
            ["Ordinary customer receipts", f"{len(reg)} recurring payments from another partnership in fixed amounts, like regular invoices or a service contract."],
            ["Wrong order for pass-through", f"The largest payment (${big['usd']:,.2f}) left on day one, before most money came in."],
            ["Mix of everyday payment types", "Cheques, cards, ACH and small cash amounts, without the concentration typical of layering."],
        ],
        "decision": ("Close with no SAR, and note the trading relationship on the customer profile so future alerts between these two "
                     "partnerships are reviewed with that context. If the pattern grew sharply, a request for invoices would be the next step."),
        "_accounts": [A],
    }


def build_all(con) -> list[dict]:
    out = []
    for fn in (case_a, case_b, case_c, case_d):
        c = fn(con)
        main = c["_accounts"][0]
        ev = E.build(con, main)
        c["evidence"] = {k: ev[k] for k in ("summary", "daily", "network")}
        c["transactions"] = ev["transactions"]
        if len(c["_accounts"]) > 1:
            ev2 = E.build(con, c["_accounts"][1])
            c["related_evidence"] = {k: ev2[k] for k in ("summary", "daily", "network")}
        truths = [E.ground_truth(con, a, E.transactions(con, a)) for a in c["_accounts"]]
        lab = sum(x["laundering_tx"] for x in truths)
        c["ground_truth"] = {"laundering_tx": lab, "total_tx": sum(x["total_tx"] for x in truths),
                             "schemes": max(x["schemes"] for x in truths), "typologies": truths[0]["typologies"],
                             "is_laundering": lab > 0, "decision_correct": (lab > 0) == (c["disposition"] == "SAR")}
        out.append(c)
    return out
