"""Read-only review of the same eligible lines used by the sales report."""
from datetime import date, timedelta
from math import fsum
from statistics import quantiles

from reconciliation_real_sql import SALES_AMOUNTS_SQL


MIN_SAMPLE = 20
INVOICES = SALES_AMOUNTS_SQL + """
SELECT InvoiceNo, SUM(gross_sales), SUM(cancellation_amount), COUNT(*)
FROM amounts
WHERE gross_sales > 0 OR cancellation_amount > 0
GROUP BY InvoiceNo
"""
COPIES = SALES_AMOUNTS_SQL + """
SELECT a.InvoiceNo, a.StockCode, a.InvoiceDate, a.Quantity, a.UnitPrice,
       t.Country, COUNT(*), GROUP_CONCAT(a.source_row)
FROM amounts a JOIN transactions t ON a.source_row = t.source_row
WHERE (a.gross_sales > 0 OR a.cancellation_amount > 0)
  AND TRIM(a.InvoiceNo) <> '' AND TRIM(a.StockCode) <> ''
GROUP BY a.InvoiceNo, a.StockCode, a.InvoiceDate, a.Description,
         a.Quantity, a.UnitPrice, t.Country
HAVING COUNT(*) > 1
ORDER BY COUNT(*) DESC, MIN(a.source_row)
"""
LINES = SALES_AMOUNTS_SQL + """
SELECT a.source_row, a.StockCode, a.Description, a.InvoiceDate, t.Country,
       a.Quantity, a.UnitPrice, a.gross_sales - a.cancellation_amount
FROM amounts a JOIN transactions t ON t.source_row = a.source_row
WHERE a.InvoiceNo = ? AND (a.gross_sales > 0 OR a.cancellation_amount > 0)
ORDER BY a.source_row
"""


def bounds(period):
    start, end = period
    return start, (date.fromisoformat(end) + timedelta(days=1)).isoformat()


def screen(records):
    # Compare invoice totals at displayed penny precision.
    limit = None
    hits = []
    if len(records) >= MIN_SAMPLE:
        q1, _, q3 = quantiles([amount for _, amount, _ in records], method="inclusive")
        limit = round(q3 + 3 * (q3 - q1), 2)
        hits = sorted((r for r in records if r[1] > limit), key=lambda r: (-r[1], r[0]))
    return {"sample": len(records), "limit": limit, "hits": hits}


def review_period(db, period, expected):
    dates = bounds(period)
    invoices = db.execute(INVOICES, dates).fetchall()
    report = {}
    for i, field in enumerate(("gross", "cancellation"), 1):
        if abs(fsum(row[i] for row in invoices) - expected[field]) > 0.005001:
            raise ValueError("复核范围与已确认金额不一致，请重新分析。")
        records = [(row[0], round(row[i], 2), row[3]) for row in invoices
                   if row[0] and row[0].strip() and row[i] > 0]
        report[field] = screen(records)
    report["missing"] = sum(row[3] for row in invoices if not (row[0] or "").strip())
    report["copies"] = [
        (*fields, tuple(sorted(map(int, ids.split(",")))))
        for *fields, ids in db.execute(COPIES, dates)
    ]
    return report


def invoice_lines(db, period, invoice):
    return db.execute(LINES, (*bounds(period), invoice)).fetchall()
