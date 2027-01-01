from datetime import datetime
import sqlite3
from unittest.mock import Mock

import pytest
from openpyxl import Workbook

import reconciliation_real_sql as sql
from reconciliation_agent import compare_sales


def make_sheet(path, price=3.5, country=True):
    book = Workbook()
    sheet = book.active
    header = ["InvoiceNo", "StockCode", "Description", "InvoiceDate", "Quantity", "UnitPrice"]
    sheet.append(header + (["Country"] if country else []))
    for invoice, day, quantity, unit in [
        ("100", 1, 3, price), ("C101", 1, -1, price),
        ("102", 1, -2, price), ("C103", 1, 1, price),
        ("104", 1, 3, 0), ("105", 2, 4, price),
    ]:
        sheet.append([invoice, "001", "Cup", datetime(2011, 1, day), quantity, unit]
                     + (["UK"] if country else []))
    book.save(path)
    book.close()
    return path


def test_import_and_source_rows(tmp_path):
    path = make_sheet(tmp_path / "orders.xlsx")
    with sql.open_transactions(path, tmp_path) as db:
        window = ("2011-01-01", "2011-01-02")
        assert sql.query_totals(db, *window) == (5, 10.5, 3.5, 7.0)
        rows = sql.query_product_details(db, *window, "001")
        assert [(r[0], r[1], r[-1]) for r in rows] == [(2, "100", 10.5), (3, "C101", -3.5)]
        assert sql.query_totals(db, "2011-01-02", "2011-01-03") == (1, 14, 0, 14)
        assert db.execute("SELECT DISTINCT Country FROM transactions").fetchall() == [("UK",)]


def test_missing_optional_country_and_empty_period(tmp_path):
    path = make_sheet(tmp_path / "orders.xlsx", country=False)
    with sql.open_transactions(path, tmp_path) as db:
        assert db.execute("SELECT COUNT(Country) FROM transactions").fetchone() == (0,)
        result, details = compare_sales(db, (("2011-01-01",)*2, ("2011-01-03",)*2), "001")
        assert result["status"] == "no_data" and not details


def test_snapshot_reuse_and_read_only(tmp_path, monkeypatch):
    path = make_sheet(tmp_path / "orders.xlsx")
    importer = Mock(wraps=sql._import_workbook)
    monkeypatch.setattr(sql, "_import_workbook", importer)
    for _ in range(2):
        with sql.open_transactions(path, tmp_path) as db:
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                db.execute("INSERT INTO transactions(source_row) VALUES(99)")
    importer.assert_called_once()


def test_changed_workbook_requires_reconfirmation(tmp_path):
    path = make_sheet(tmp_path / "first.xlsx")
    version = sql.workbook_version(path)
    other = make_sheet(tmp_path / "changed.xlsx", price=5)
    with pytest.raises(ValueError, match="已更新"):
        with sql.open_transactions(other, tmp_path, expected_version=version):
            pytest.fail("accepted outdated confirmation")
    with sql.open_transactions(other, tmp_path) as db:
        assert sql.query_totals(db, "2011-01-01", "2011-01-02")[-1] == 10


def test_mid_import_change_rolls_back_and_allows_retry(tmp_path, monkeypatch):
    path = make_sheet(tmp_path / "orders.xlsx")
    version = sql.workbook_version(path)
    with monkeypatch.context() as patch:
        patch.setattr(sql, "workbook_version", Mock(side_effect=[version, "changed"]))
        with pytest.raises(ValueError, match="导入期间"):
            with sql.open_transactions(path, tmp_path):
                pytest.fail("published partial import")
    with sql.open_transactions(path, tmp_path) as db:
        assert db.execute("SELECT COUNT(*) FROM transactions").fetchone() == (6,)


@pytest.mark.parametrize("empty", [False, True])
def test_terminal_summary_only_compares_complete_periods(tmp_path, monkeypatch, capsys, empty):
    path = make_sheet(tmp_path / "orders.xlsx")
    original = sql.open_transactions
    monkeypatch.setattr(sql, "open_transactions", lambda: original(path, tmp_path))
    second = ("2011-01-03", "2011-01-04") if empty else ("2011-01-02", "2011-01-03")
    monkeypatch.setattr(sql, "PERIODS", (("基期", "2011-01-01", "2011-01-02"), ("对比期", *second)))
    sql.main()
    output = capsys.readouterr().out
    assert "净销售额：7.00" in output
    if empty:
        assert "无法汇总" in output and "分组合计" not in output
    else:
        assert "全商品分组合计净额变化：+7.00" in output
        with original(path, tmp_path) as db:
            sql.print_detail_example(db, "001")
        detail = capsys.readouterr().out
        assert "Excel 第 3 行 | C101" in detail and "净额 -3.50" in detail


def test_reconciliation_rejects_inconsistent_breakdowns(tmp_path, monkeypatch):
    path = make_sheet(tmp_path / "orders.xlsx")
    first, second = ("2011-01-01", "2011-01-02"), ("2011-01-02", "2011-01-03")
    with sql.open_transactions(path, tmp_path) as db:
        totals = [sql.query_totals(db, *first), sql.query_totals(db, *second)]
        monkeypatch.setattr(sql, "query_product_totals", lambda *args: {})
        with pytest.raises(ValueError, match="与总额不一致"):
            sql.query_product_changes(db, first, second, totals)
        monkeypatch.setattr(sql, "PERIODS", (("基期", *first),))
        with pytest.raises(ValueError, match="明细与分组净额不一致"):
            sql.print_detail_example(db, "001")
