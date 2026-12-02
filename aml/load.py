"""
Loads IBM's AML dataset (HI-Small) into DuckDB.

Two traps, both handled the way IBM's reference code (IBM/Multi-GNN, format_kaggle_files.py) does:
  * every column is read as text, because bank IDs carry leading zeros ("010", "021174")
  * an account is identified by bank + account number together: account numbers repeat across banks
  * the accounts file writes bank IDs without leading zeros ("10" for "010"), so the key strips them on
    both sides; without that, almost none of the 497K sending accounts join to their account details
Amounts come in 15 currencies; they are converted to US dollars using exchange rates measured from
the dataset's own cross-currency transactions (median of amount paid / amount received).
"""
import re
from pathlib import Path

import duckdb

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
DB = Path(__file__).resolve().parent.parent / "data" / "aml.duckdb"


def connect(path: Path = DB) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(str(path))


def parse_patterns(path: Path) -> list[dict]:
    """HI-Small_Patterns.txt: blocks of 'BEGIN LAUNDERING ATTEMPT - <TYPE>: <detail>' ... 'END ...'."""
    attempts, cur = [], None
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith("BEGIN LAUNDERING ATTEMPT"):
            m = re.match(r"BEGIN LAUNDERING ATTEMPT - ([A-Z-]+):?\s*(.*)", line)
            cur = {"attempt_id": len(attempts) + 1, "typology": m.group(1), "detail": m.group(2).strip(), "rows": []}
        elif line.startswith("END LAUNDERING ATTEMPT"):
            attempts.append(cur)
            cur = None
        elif line and cur is not None:
            cur["rows"].append(line.split(","))
    return attempts


def build(con: duckdb.DuckDBPyConnection | None = None, raw: Path = RAW) -> duckdb.DuckDBPyConnection:
    con = con or connect()
    con.execute(f"""
        CREATE OR REPLACE TABLE raw_tx AS
        SELECT * FROM read_csv('{raw / "HI-Small_Trans.csv.gz"}', header=true, all_varchar=true,
            names=['ts','from_bank','from_acct','to_bank','to_acct','amt_received','cur_received','amt_paid','cur_paid','fmt','is_laundering'])
    """)
    con.execute("""
        CREATE OR REPLACE TABLE tx AS
        SELECT row_number() OVER () AS tx_id,
               strptime(ts, '%Y/%m/%d %H:%M') AS ts,
               ltrim(from_bank, '0') || ':' || from_acct AS src, ltrim(to_bank, '0') || ':' || to_acct AS dst,
               from_bank, to_bank,
               CAST(amt_paid AS DOUBLE) AS amt_paid, cur_paid,
               CAST(amt_received AS DOUBLE) AS amt_received, cur_received,
               fmt, CAST(is_laundering AS INTEGER) AS is_laundering
        FROM raw_tx
    """)
    # exchange rates to USD, measured from the data: X paid -> USD received
    con.execute("""
        CREATE OR REPLACE TABLE fx AS
        SELECT cur_paid AS currency, median(amt_received / amt_paid) AS usd_per_unit, count(*) AS n
        FROM tx WHERE cur_received = 'US Dollar' AND cur_paid <> 'US Dollar' AND amt_paid > 0
        GROUP BY 1
        UNION ALL SELECT 'US Dollar', 1.0, NULL
    """)
    con.execute("""
        CREATE OR REPLACE TABLE txu AS
        SELECT t.*, t.amt_paid * f.usd_per_unit AS usd, t.src = t.dst AS self_transfer
        FROM tx t JOIN fx f ON f.currency = t.cur_paid
    """)
    con.execute(f"""
        CREATE OR REPLACE TABLE accounts AS
        SELECT "Bank ID" AS bank_id, "Account Number" AS acct, ltrim("Bank ID", '0') || ':' || "Account Number" AS account,
               "Bank Name" AS bank_name, "Entity ID" AS entity_id, "Entity Name" AS entity_name,
               regexp_extract("Entity Name", '^(.*) #', 1) AS entity_type,
               regexp_extract("Bank Name", '^(.*) Bank', 1) AS bank_country
        FROM read_csv('{raw / "HI-Small_accounts.csv"}', header=true, all_varchar=true)
    """)
    rows = []
    for a in parse_patterns(raw / "HI-Small_Patterns.txt"):
        for r in a["rows"]:
            rows.append((a["attempt_id"], a["typology"], a["detail"], r[0], f"{r[1].lstrip('0')}:{r[2]}", f"{r[3].lstrip('0')}:{r[4]}", float(r[7]), r[8], r[9]))
    con.execute("CREATE OR REPLACE TABLE pattern_rows (attempt_id INT, typology TEXT, detail TEXT, ts TEXT, src TEXT, dst TEXT, amt_paid DOUBLE, cur_paid TEXT, fmt TEXT)")
    con.executemany("INSERT INTO pattern_rows VALUES (?,?,?,?,?,?,?,?,?)", rows)
    con.execute("""
        CREATE OR REPLACE TABLE attempts AS
        SELECT attempt_id, any_value(typology) AS typology, any_value(detail) AS detail, count(*) AS n_tx,
               list_distinct(list(src) || list(dst)) AS accounts
        FROM pattern_rows GROUP BY attempt_id
    """)
    return con


if __name__ == "__main__":
    import time
    t0 = time.time()
    con = build()
    print(f"built in {time.time() - t0:.0f}s")
    print(con.sql("SELECT count(*) n, sum(is_laundering) laundering, min(ts), max(ts), count(DISTINCT src) senders FROM txu"))
    print(con.sql("SELECT * FROM fx ORDER BY n DESC NULLS LAST"))
    print(con.sql("SELECT fmt, count(*) n, sum(is_laundering) l, round(100.0*sum(is_laundering)/count(*),3) pct FROM txu GROUP BY 1 ORDER BY n DESC"))
    print(con.sql("SELECT (SELECT count(*) FROM (SELECT src a FROM txu UNION SELECT dst FROM txu)) tx_accounts, (SELECT count(*) FROM (SELECT src a FROM txu UNION SELECT dst FROM txu) x WHERE a NOT IN (SELECT account FROM accounts)) unmatched"))
    print(con.sql("SELECT entity_type, count(*) FROM accounts GROUP BY 1 ORDER BY 2 DESC"))
    print(con.sql("""SELECT count(*) pattern_rows, count(t.tx_id) matched, sum(CASE WHEN t.is_laundering=1 THEN 1 ELSE 0 END) labeled
                     FROM pattern_rows p LEFT JOIN txu t ON t.src=p.src AND t.dst=p.dst AND strftime(t.ts,'%Y/%m/%d %H:%M')=p.ts AND abs(t.amt_paid-p.amt_paid)<0.005"""))
