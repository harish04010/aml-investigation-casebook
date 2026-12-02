import gzip
import json
from pathlib import Path

import duckdb
import pytest

from aml import load
from aml.rules import BY_KEY, alerts, prepare
from aml.tuning import best_under_budget, precompute, score

HEADER = "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering"


def tx(ts, fb, fa, tb, ta, amt, cur="US Dollar", fmt="ACH", lab=0, amt_r=None, cur_r=None):
    return f"2022/09/{ts},{fb},{fa},{tb},{ta},{amt_r or amt},{cur_r or cur},{amt},{cur},{fmt},{lab}"


@pytest.fixture(scope="module")
def con(tmp_path_factory):
    """A tiny world in IBM's exact file formats, leading zeros and all."""
    raw = tmp_path_factory.mktemp("raw")
    rows = []
    # funnel: 6 senders pay account 010:F into one, then it moves the money on
    for i in range(6):
        rows.append(tx(f"02 0{i}:00", f"{100 + i}", f"S{i}", "010", "F", 1000, lab=1))
    rows.append(tx("03 09:00", "010", "F", "020", "X", 5500, lab=1))
    # a merchant: 6 small card payers, no money out
    for i in range(6):
        rows.append(tx(f"02 1{i}:00", f"{200 + i}", f"C{i}", "030", "M", 25, fmt="Credit Card"))
    # round trip A -> B -> A over $5,000, inside 7 days; and one outside 7 days
    rows.append(tx("01 08:00", "040", "A", "050", "B", 9000, lab=1))
    rows.append(tx("04 08:00", "050", "B", "040", "A", 8800, lab=1))
    rows.append(tx("01 08:00", "060", "P", "070", "Q", 9000))
    rows.append(tx("10 08:00", "070", "Q", "060", "P", 9000))
    # currency: 10 euro -> dollar transfers at 1.2
    for i in range(10):
        rows.append(tx(f"05 0{i}:00", "080", f"E{i}", "090", "U", 100, cur="Euro", amt_r=120, cur_r="US Dollar"))
    with gzip.open(raw / "HI-Small_Trans.csv.gz", "wt") as f:
        f.write(HEADER + "\n" + "\n".join(rows) + "\n")
    accts = {r.split(",")[i]: None for r in rows for i in (1, 3)}
    lines = ["Bank Name,Bank ID,Account Number,Entity ID,Entity Name"]
    for r in rows:
        for b, a in ((r.split(",")[1], r.split(",")[2]), (r.split(",")[3], r.split(",")[4])):
            lines.append(f"Test Bank #{b},{b.lstrip('0')},{a},E{a},Partnership #{a}")
    (raw / "HI-Small_accounts.csv").write_text("\n".join(dict.fromkeys(lines)) + "\n")
    patterns = ["BEGIN LAUNDERING ATTEMPT - FAN-IN:  Max 6-degree Fan-In"]
    patterns += [r for r in rows if r.endswith(",1") and ",F," in r and r.split(",")[3] == "010"]
    patterns += ["END LAUNDERING ATTEMPT - FAN-IN", "", "BEGIN LAUNDERING ATTEMPT - CYCLE:  Max 2 hops"]
    patterns += [r for r in rows if r.endswith(",1") and (",A," in r or ",B," in r)]
    patterns += ["END LAUNDERING ATTEMPT - CYCLE"]
    (raw / "HI-Small_Patterns.txt").write_text("\n".join(patterns) + "\n")
    c = duckdb.connect()
    load.build(c, raw)
    prepare(c)
    return c


def test_patterns_parse_into_named_attempts(con):
    rows = con.execute("SELECT typology, n_tx FROM attempts ORDER BY attempt_id").fetchall()
    assert rows == [("FAN-IN", 6), ("CYCLE", 2)]


def test_bank_ids_keep_leading_zeros_and_every_account_joins(con):
    assert con.execute("SELECT count(*) FROM raw_tx WHERE from_bank = '010'").fetchone()[0] == 1
    missing = con.execute("SELECT count(*) FROM (SELECT src a FROM txu UNION SELECT dst FROM txu) WHERE a NOT IN (SELECT account FROM accounts)").fetchone()[0]
    assert missing == 0


def test_exchange_rates_come_from_the_data(con):
    assert con.execute("SELECT usd_per_unit FROM fx WHERE currency = 'Euro'").fetchone()[0] == pytest.approx(1.2)


def test_funnel_fires_on_collect_and_move_not_on_a_merchant(con):
    hits = {a for a, _, _ in alerts(con, BY_KEY["funnel"], 6)}
    assert "10:F" in hits and "30:M" not in hits


def test_round_trip_needs_the_money_back_within_7_days(con):
    hits = {a for a, _, _ in alerts(con, BY_KEY["round_trip"], 5000)}
    # the alert lands on the account the money left and came back to; B received first, so its own money didn't round-trip
    assert hits == {"40:A"}       # P's money came back after 9 days, outside the window
    assert not {a for a, _, _ in alerts(con, BY_KEY["round_trip"], 10000)}


def test_tuning_respects_the_budget_and_prefers_more_schemes(con):
    pre = precompute(con)
    th, s = best_under_budget(pre, 4)
    assert s["alerts"] <= 4 and s["schemes"] == 2
    th1, s1 = best_under_budget(pre, 1)
    assert s1["alerts"] <= 1 and s1["schemes"] == 1
    assert score(pre, set())["alerts"] == 0


SITE = Path(__file__).resolve().parent.parent / "site" / "data.json"


@pytest.mark.skipif(not SITE.exists(), reason="site/data.json not built")
def test_published_results_are_internally_consistent():
    d = json.loads(SITE.read_text())
    assert d["dataset"]["transactions"] == 5078345 and d["dataset"]["laundering"] == 5177 and d["dataset"]["schemes"] == 370
    chosen = next(t for t in d["tuning"] if t["budget"] == d["chosen_budget"])
    assert chosen["tune"]["alerts"] <= d["chosen_budget"]
    assert chosen["thresholds"] == d["chosen"]
    q = d["queue"]["summary"]
    assert q["true"] / q["alerts"] == pytest.approx(q["precision"], abs=1e-4)
    assert all(c["ground_truth"]["decision_correct"] for c in d["cases"])
    assert [c["disposition"] for c in d["cases"]] == ["SAR", "SAR", "CLOSED", "CLOSED"]
    b = next(c for c in d["cases"] if c["id"] == "B")
    assert "to within a cent" in dict(b["facts"])["Match"]
    for c in d["cases"]:      # every case's SAR or memo is labeled as a training exercise
        if c.get("sar"):
            assert c["sar"].startswith("Training exercise")
