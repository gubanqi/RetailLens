"""Local contribution analysis. Amounts use the same inclusion rules as reconciliation."""
from datetime import date, timedelta
from math import fsum, isclose

from reconciliation_real_sql import SALES_AMOUNTS_SQL, query_product_changes, query_totals


COUNTRIES = SALES_AMOUNTS_SQL + """
SELECT NULLIF(TRIM(t.Country), '') AS region, SUM(a.gross_sales), SUM(a.cancellation_amount)
FROM amounts a JOIN transactions t ON t.source_row = a.source_row
GROUP BY region
"""
ORDERS = SALES_AMOUNTS_SQL + """
SELECT COUNT(DISTINCT NULLIF(TRIM(InvoiceNo), '')),
       COUNT(*) FILTER (WHERE NULLIF(TRIM(InvoiceNo), '') IS NULL)
FROM amounts WHERE gross_sales > 0
"""


def check(actual, expected):
    if not isclose(actual, expected, abs_tol=1e-6, rel_tol=0):
        raise ValueError("归因金额与原始对账不一致，请重新核对。")


def country_changes(db, windows, totals):
    before, after = [
        {k: (g, c) for k, g, c in db.execute(COUNTRIES, dates)}
        for dates in windows
    ]
    rows = []
    for name in before.keys() | after.keys():
        g0, c0 = before.get(name, (0, 0))
        g1, c1 = after.get(name, (0, 0))
        rows.append((name, g1 - g0, c0 - c1, (g1 - g0) + (c0 - c1)))
    for i, sign in ((1, 1), (2, -1), (3, 1)):
        check(fsum(row[i] for row in rows), sign * (totals[1][i] - totals[0][i]))
    return sorted(rows, key=lambda row: (-abs(row[3]), row[0] or ""))


def split_orders(db, windows, totals):
    counts = [db.execute(ORDERS, dates).fetchone() for dates in windows]
    if any(not n or missing for n, missing in counts):
        return None
    (n0, _), (n1, _) = counts
    a0, a1 = totals[0][1] / n0, totals[1][1] / n1
    # Symmetric decomposition of gross = count * mean, sharing the interaction equally.
    volume = (n1 - n0) * (a0 + a1) / 2
    ticket = (a1 - a0) * (n0 + n1) / 2
    check(volume + ticket, totals[1][1] - totals[0][1])
    return {"counts": (n0, n1), "averages": (a0, a1), "volume": volume, "ticket": ticket}


def attribution(db, result):
    windows = [(s, (date.fromisoformat(e) + timedelta(days=1)).isoformat())
               for s, e in result["periods_inclusive"]]
    totals = [query_totals(db, *w) for w in windows]
    for row, expected in zip(totals, result["period_totals_gbp"], strict=True):
        if not row[0]:
            raise ValueError("缺少交易记录，无法归因。")
        for value, key in zip(row[1:], ("gross", "cancellation", "net"), strict=True):
            check(round(value, 2), expected[key])
    for i, key, sign in ((1, "gross", 1), (2, "cancellation_impact", -1), (3, "net", 1)):
        check(round(sign * (totals[1][i] - totals[0][i]), 2), result["change_gbp"][key])
    return {
        "codes": query_product_changes(db, *windows, totals),
        "countries": country_changes(db, windows, totals),
        "orders": split_orders(db, windows, totals),
    }
