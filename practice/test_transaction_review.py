from contextlib import closing
import sqlite3

import pytest

from transaction_review import invoice_lines, review_period, screen


def test_insufficient_and_equal_threshold():
    regular = [(str(i), 10, 1) for i in range(20)]
    assert screen(regular[:19])["limit"] is None
    assert screen(regular)["hits"] == []
    hits = screen(regular + [("x", 12, 1), ("z", 13, 1)])["hits"]
    assert hits == [("z", 13, 1), ("x", 12, 1)]


def test_invoice_signs_duplicates_and_cutoff():
    period = ("2011-12-01", "2011-12-08")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("""CREATE TABLE transactions(source_row INTEGER PRIMARY KEY, InvoiceNo TEXT,
            StockCode TEXT, InvoiceDate TEXT, Description TEXT, Quantity INTEGER,
            UnitPrice REAL, is_cancelled INTEGER, Country TEXT)""")
        def add(inv, qty, price, code="A", country="UK", day="08"):
            db.execute("INSERT INTO transactions VALUES(NULL,?,?,?,NULL,?,?,?,?)",
                       (inv, code, f"2011-12-{day} 23:59:59", qty, price,
                        int((inv or "").startswith("C")), country))
        for i in range(20):
            add(str(i), 1, 10)
            add("C" + str(i), -1, 2)
        add("X", 1, 50)
        add("X", 1, 50)
        add("X", 1, 50, code="B")
        add("X", 1, 50, country="NL")
        add("CX", -1, 60)
        add("CX", 1, 60)
        add("X", -1, 50)
        add("X", 1, 50, day="09")
        add(None, 1, 3)
        report = review_period(db, period, {"gross": 403, "cancellation": 100})
        assert report["gross"]["hits"] == [("X", 200, 4)]
        assert report["cancellation"]["hits"] == [("CX", 60, 1)]
        assert report["missing"] == 1
        assert [row[-1] for row in report["copies"]] == [(41, 42)]
        assert invoice_lines(db, period, "CX")[0][-1] == -60
        with pytest.raises(ValueError, match="不一致"):
            review_period(db, period, {"gross": 403, "cancellation": 99})
        assert db.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 49
