from contextlib import closing, contextmanager
from hashlib import file_digest
from math import fsum, isclose
from pathlib import Path
import sqlite3

import pandas as pd


PERIODS = (
    ("2011 年 11 月 1–8 日", "2011-11-01", "2011-11-09"),
    ("2011 年 12 月 1–8 日", "2011-12-01", "2011-12-09"),
)

SALES_AMOUNTS_SQL = """
WITH amounts AS (
    SELECT
        source_row, StockCode, InvoiceNo, InvoiceDate, Description,
        Quantity, UnitPrice,
        CASE
            WHEN is_cancelled = 0 AND Quantity > 0 AND UnitPrice > 0
            THEN Quantity * UnitPrice
            ELSE 0
        END AS gross_sales,
        CASE
            WHEN is_cancelled = 1 AND Quantity < 0 AND UnitPrice > 0
            THEN -Quantity * UnitPrice
            ELSE 0
        END AS cancellation_amount
    FROM transactions
    WHERE InvoiceDate >= ? AND InvoiceDate < ?
)
"""

SALES_TOTALS_SQL = SALES_AMOUNTS_SQL + """
SELECT COUNT(*), SUM(gross_sales), SUM(cancellation_amount),
       SUM(gross_sales) - SUM(cancellation_amount)
FROM amounts
"""

PRODUCT_TOTALS_SQL = SALES_AMOUNTS_SQL + """
SELECT StockCode, SUM(gross_sales), SUM(cancellation_amount)
FROM amounts
GROUP BY StockCode
"""

PRODUCT_DETAILS_SQL = SALES_AMOUNTS_SQL + """
SELECT source_row, InvoiceNo, InvoiceDate, Description, Quantity, UnitPrice,
       gross_sales - cancellation_amount AS net_amount
FROM amounts
WHERE StockCode = ? AND (gross_sales > 0 OR cancellation_amount > 0)
ORDER BY InvoiceDate, source_row
"""


def query_totals(db, start, end):
    return db.execute(SALES_TOTALS_SQL, (start, end)).fetchone()


def query_product_totals(db, start, end):
    return {
        code: (gross, cancellation)
        for code, gross, cancellation in db.execute(
            PRODUCT_TOTALS_SQL, (start, end)
        )
    }


def query_product_details(db, start, end, code):
    return db.execute(PRODUCT_DETAILS_SQL, (start, end, code)).fetchall()


def print_detail_example(db, code):
    print(f"商品编码 {code} 的交易明细（每期最多展示 3 条）")
    for label, start, end in PERIODS:
        details = query_product_details(db, start, end, code)
        gross, cancellation = query_product_totals(db, start, end).get(code, (0, 0))
        net = fsum(row[-1] for row in details)
        if not isclose(net, gross - cancellation, rel_tol=0, abs_tol=0.000001):
            raise ValueError(f"{label} {code} 的明细与分组净额不一致")
        print(f"  {label}：{len(details)} 条，净额 {net:+,.2f} 英镑（核对通过）")
        for source_row, invoice, date, description, quantity, price, amount in details[:3]:
            print(
                f"    Excel 第 {source_row} 行 | {invoice} | {date}"
                f" | {description or ''} | 数量 {quantity} × {price:.4f}"
                f" | 净额 {amount:+,.2f} 英镑"
            )


def query_product_changes(db, first_dates, second_dates, period_totals):
    first = query_product_totals(db, *first_dates)
    second = query_product_totals(db, *second_dates)

    changes = []
    for code in first.keys() | second.keys():
        first_gross, first_cancel = first.get(code, (0, 0))
        second_gross, second_cancel = second.get(code, (0, 0))
        gross_change = second_gross - first_gross
        cancel_impact = first_cancel - second_cancel
        changes.append((code, gross_change, cancel_impact, gross_change + cancel_impact))

    (_, first_gross, first_cancel, first_net), (
        _, second_gross, second_cancel, second_net
    ) = period_totals
    expected = (second_gross - first_gross, first_cancel - second_cancel,
                second_net - first_net)
    actual = tuple(fsum(row[index] for row in changes) for index in (1, 2, 3))
    if not all(isclose(a, b, rel_tol=0, abs_tol=0.000001)
               for a, b in zip(actual, expected)):
        raise ValueError("商品分组的成交、取消或净额变化与总额不一致")

    changes.sort(key=lambda row: (-abs(row[3]), row[0] or ""))
    return changes


def print_product_changes(db, period_totals):
    changes = query_product_changes(
        db, PERIODS[0][1:], PERIODS[1][1:], period_totals
    )
    total = fsum(row[3] for row in changes)
    print(f"全商品分组合计净额变化：{total:+,.2f} 英镑（核对通过）")
    print("净销售额变化绝对值最大的 5 个商品编码")
    for code, gross_change, cancel_impact, net_change in changes[:5]:
        print(
            f"  {code or '（无商品编码）'}  成交 {gross_change:+,.2f}"
            f"  取消影响 {cancel_impact:+,.2f}  净额 {net_change:+,.2f} 英镑"
        )


WORKBOOK = Path(__file__).with_name("Online Retail.xlsx")
SNAPSHOT_DIR = WORKBOOK.parents[1] / "work" / "transactions"


def workbook_version(excel_path=WORKBOOK):
    with excel_path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _import_workbook(db, excel_path):
    fields = {"InvoiceNo", "StockCode", "Description", "InvoiceDate",
              "Quantity", "UnitPrice", "Country"}
    records = pd.read_excel(
        excel_path,
        usecols=fields.__contains__,
        dtype={"InvoiceNo": "string", "StockCode": "string"},
    )
    records["is_cancelled"] = records["InvoiceNo"].str.startswith(
        "C", na=False
    )
    records["InvoiceDate"] = records["InvoiceDate"].dt.strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    records["source_row"] = records.index + 2
    if "Country" not in records:
        records["Country"] = None

    db.execute("""
        CREATE TABLE transactions (
            source_row INTEGER PRIMARY KEY, StockCode TEXT, InvoiceNo TEXT,
            InvoiceDate TEXT, Description TEXT, Quantity INTEGER,
            UnitPrice REAL, is_cancelled INTEGER, Country TEXT
        )
    """)
    columns = ["source_row", "StockCode", "InvoiceNo", "InvoiceDate",
               "Description", "Quantity", "UnitPrice", "is_cancelled", "Country"]
    values = records[columns].astype(object)
    db.executemany(
        "INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?)",
        values.where(values.notna(), None).itertuples(index=False, name=None),
    )
    db.execute("CREATE INDEX by_date ON transactions(InvoiceDate)")
    db.execute("CREATE INDEX by_code_date ON transactions(StockCode, InvoiceDate)")


@contextmanager
def open_transactions(excel_path=WORKBOOK, snapshot_dir=SNAPSHOT_DIR, *, expected_version=None):
    """One immutable snapshot per workbook and import schema, one connection per caller."""
    version = workbook_version(excel_path)
    if expected_version is not None and expected_version != version:
        raise ValueError("原始工作簿已更新，请重新分析。")
    snapshot_dir.mkdir(parents=True, exist_ok=True)
    snapshot = snapshot_dir / f"v2-{version}.sqlite3"
    # 同时启动两个入口时由 SQLite 串行构建。中断后未提交的数据不会成为可读快照。
    with closing(sqlite3.connect(snapshot, timeout=120)) as writer:
        if writer.execute("PRAGMA user_version").fetchone()[0] == 0:
            with writer:
                writer.execute("BEGIN IMMEDIATE")
                if writer.execute("PRAGMA user_version").fetchone()[0] == 0:
                    _import_workbook(writer, excel_path)
                    if workbook_version(excel_path) != version:
                        raise ValueError("导入期间工作簿已更新，请重新分析。")
                    writer.execute("PRAGMA user_version = 2")
    with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only = ON")
        yield db


def main():
    with open_transactions() as db:
        period_totals = []
        for label, start, end in PERIODS:
            totals = query_totals(db, start, end)
            period_totals.append(totals)
            row_count, gross, cancellation, net = totals
            print(f"{label}明细数：{row_count:,}")
            if row_count == 0:
                print("这段日期没有明细，无法汇总。")
                continue
            print(f"  成交额：{gross:,.2f} 英镑")
            print(f"  取消金额：{cancellation:,.2f} 英镑")
            print(f"  净销售额：{net:,.2f} 英镑")

        if all(totals[0] > 0 for totals in period_totals):
            print_product_changes(db, period_totals)
            for code in ("AMAZONFEE", "DOT"):
                print_detail_example(db, code)


if __name__ == "__main__":
    main()
