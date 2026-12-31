from contextlib import closing
from math import fsum
import sqlite3

import pytest

from reconciliation_agent import compare_sales
from sales_attribution import attribution


def calculate(rows, reverse=False, tamper=False):
    periods = [("2011-01-01", "2011-01-01"), ("2011-01-02", "2011-01-02")]
    if reverse:
        periods.reverse()
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE transactions(source_row INTEGER PRIMARY KEY,
            StockCode TEXT, InvoiceNo TEXT, InvoiceDate TEXT, Description TEXT,
            Quantity INTEGER, UnitPrice REAL, is_cancelled INTEGER, Country TEXT)""")
        db.executemany("INSERT INTO transactions VALUES(NULL,?,?,?,NULL,?,?,?,?)", [
            (code, inv, f"2011-01-0{day} 23:59:59", qty, price, int(inv.startswith("C")), country)
            for day, code, inv, qty, price, country in rows
        ])
        result, _ = compare_sales(db, periods, None)
        if tamper:
            result["change_gbp"]["net"] += 1
        return attribution(db, result)


ROWS = [(1, "A", "101", 1, 10, "UK"), (1, "B", "101", 2, 5, "UK"),
        (2, "A", "102", 1, 20, "UK"), (2, "D", "103", 1, 10, "NL"),
        (2, "B", "C104", -1, 8, None), (2, "D", "105", 1, 0, "NL")]


@pytest.mark.parametrize("reverse,sign", [(False, 1), (True, -1)])
def test_reversible_bridge_and_missing_groups(reverse, sign):
    data = calculate(ROWS, reverse)
    assert data["orders"]["volume"] == sign * 17.5
    assert data["orders"]["ticket"] == sign * -7.5
    for key in ("countries", "codes"):
        assert fsum(r[3] for r in data[key]) == sign * 2
    assert (None, 0, -8 * sign, -8 * sign) in data["countries"]
    assert ("B", -10 * sign, -8 * sign, -18 * sign) in data["codes"]


def test_cancellation_only_and_missing_invoice():
    assert calculate([ROWS[0], ROWS[4]])["orders"] is None
    assert calculate([ROWS[0], (2, "X", "", 1, 5, "UK")])["orders"] is None


def test_unchanged_and_tamper():
    data = calculate([(d, "X", str(d), 1, 1, "UK") for d in (1, 2)])
    assert data["orders"]["volume"] == data["orders"]["ticket"] == 0
    with pytest.raises(ValueError, match="归因金额"):
        calculate(ROWS, tamper=True)

