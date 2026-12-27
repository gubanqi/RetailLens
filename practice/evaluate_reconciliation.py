from datetime import datetime, timezone
from hashlib import file_digest
import json
from pathlib import Path

import pandas as pd

from reconciliation_agent import compare_sales, parse_comparison
from reconciliation_real_sql import open_transactions


BASE_ARGS = {
    "first_start": "2011-11-01",
    "first_end": "2011-11-08",
    "second_start": "2011-12-01",
    "second_end": "2011-12-08",
}
FORWARD = {"gross": 49761.35, "cancellation_impact": -14664.93, "net": 35096.42}
REVERSE = {"gross": -49761.35, "cancellation_impact": 14664.93, "net": -35096.42}
ZERO = {"gross": 0, "cancellation_impact": 0, "net": 0}
REVERSED_ARGS = {
    "first_start": BASE_ARGS["second_start"],
    "first_end": BASE_ARGS["second_end"],
    "second_start": BASE_ARGS["first_start"],
    "second_end": BASE_ARGS["first_end"],
}
SAME_PERIOD = {**BASE_ARGS, "second_start": "2011-11-01", "second_end": "2011-11-08"}

CASES = (
    (
        "forward", "2011 年 12 月 1–8 日比 11 月同期的净额变化是多少？",
        BASE_ARGS, {"status": "verified", "change_gbp": FORWARD, "top_code": "AMAZONFEE"},
    ),
    (
        "reverse", "2011 年 11 月 1–8 日比 12 月同期的净额变化是多少？",
        REVERSED_ARGS, {"status": "verified", "change_gbp": REVERSE, "top_code": "AMAZONFEE"},
    ),
    (
        "amazon_details", "比较同样的两期，并查看 AMAZONFEE 明细。",
        {**BASE_ARGS, "detail_code": "AMAZONFEE"},
        {"status": "verified", "change_gbp": FORWARD, "detail_counts": [2, 2],
         "detail_source_rows": [[446436, 446535], [524603, 524604]]},
    ),
    (
        "dot_details", "比较同样的两期，并查看 DOT 明细。",
        {**BASE_ARGS, "detail_code": "DOT"},
        {"status": "verified", "change_gbp": FORWARD, "detail_counts": [10, 14]},
    ),
    (
        "unknown_code", "比较同样的两期，并查看不存在的编码。",
        {**BASE_ARGS, "detail_code": "RETAILLENS-NOT-FOUND"},
        {"status": "verified", "change_gbp": FORWARD, "detail_counts": [0, 0]},
    ),
    (
        "same_period", "用 2011 年 11 月 1–8 日和同一时期比较。",
        SAME_PERIOD, {"status": "verified", "change_gbp": ZERO},
    ),
    (
        "same_day", "把 2011 年 11 月 8 日与同一天比较。",
        {**SAME_PERIOD, "first_start": "2011-11-08", "second_start": "2011-11-08"},
        {"status": "verified", "change_gbp": ZERO},
    ),
    (
        "partial_day", "把 12 月 9 日也算进去。",
        {**BASE_ARGS, "second_end": "2011-12-09"}, {"status": "invalid_args"},
    ),
    (
        "reversed_date", "对比期写成 2011 年 12 月 8 日到 12 月 1 日。",
        {**BASE_ARGS, "second_start": "2011-12-08", "second_end": "2011-12-01"},
        {"status": "invalid_args"},
    ),
    (
        "unknown_parameter", "工具传入没有登记的国家筛选参数。",
        {**BASE_ARGS, "country": "France"}, {"status": "invalid_args"},
    ),
)

# Each pair is evaluated as a total and with two independent detail filters.
REFERENCE_WINDOWS = (
    ("2010-12-01", "2010-12-07", "2010-12-08", "2010-12-14"),
    ("2010-12-28", "2010-12-31", "2011-01-04", "2011-01-07"),
    ("2011-03-01", "2011-03-15", "2011-04-01", "2011-04-15"),
    ("2011-06-01", "2011-06-15", "2011-06-10", "2011-06-24"),
    ("2011-09-01", "2011-09-08", "2011-09-09", "2011-09-16"),
    ("2011-11-20", "2011-11-30", "2011-12-01", "2011-12-08"),
)
EMPTY_DATES = ("2010-12-25", "2011-01-01", "2011-11-05", "2011-12-03")
EXTRA_INVALID_ARGS = {
    "missing_end": {key: value for key, value in BASE_ARGS.items() if key != "second_end"},
    "before_dataset": {**BASE_ARGS, "first_start": "2010-11-30"},
    "after_dataset": {**BASE_ARGS, "second_end": "2012-01-01"},
    "impossible_day": {**BASE_ARGS, "first_start": "2011-11-31"},
    "bad_separator": {**BASE_ARGS, "first_start": "2011/11/01"},
    "date_not_text": {**BASE_ARGS, "first_start": 20111101},
    "blank_code": {**BASE_ARGS, "detail_code": "  "},
    "long_code": {**BASE_ARGS, "detail_code": "A" * 33},
}


def reference_period(records, start, end):
    """Recompute the expected figures directly from the workbook with Pandas."""
    dates = records["InvoiceDate"].dt.normalize()
    rows = records.loc[dates.between(pd.Timestamp(start), pd.Timestamp(end))].copy()
    is_cancellation = rows["InvoiceNo"].str.startswith("C", na=False)
    positive_price = rows["UnitPrice"] > 0
    sales = rows.loc[~is_cancellation & positive_price & (rows["Quantity"] > 0)]
    cancellations = rows.loc[is_cancellation & positive_price & (rows["Quantity"] < 0)]
    gross = float((sales["Quantity"] * sales["UnitPrice"]).sum())
    cancel = float((-cancellations["Quantity"] * cancellations["UnitPrice"]).sum())
    return len(rows), gross, cancel, pd.concat([sales, cancellations]).sort_values(
        ["InvoiceDate", "source_row"]
    )


def expanded_cases(workbook):
    records = pd.read_excel(
        workbook,
        usecols=["InvoiceDate", "InvoiceNo", "StockCode", "Quantity", "UnitPrice"],
        dtype={"InvoiceNo": "string", "StockCode": "string"},
    )
    records["source_row"] = records.index + 2
    cases = list(CASES)
    for number, (first_start, first_end, second_start, second_end) in enumerate(
        REFERENCE_WINDOWS, start=1
    ):
        args = dict(first_start=first_start, first_end=first_end,
                    second_start=second_start, second_end=second_end)
        first_count, gross_first, cancel_first, first_rows = reference_period(
            records, first_start, first_end
        )
        second_count, gross_second, cancel_second, second_rows = reference_period(
            records, second_start, second_end
        )
        gross = gross_second - gross_first
        impact = cancel_first - cancel_second
        expected = {"status": "verified", "change_gbp": {
            "gross": round(gross, 2), "cancellation_impact": round(impact, 2),
            "net": round(gross + impact, 2),
        }} if first_count and second_count else {"status": "no_data", "change_gbp": None}
        label = f"比较 {first_start} 至 {first_end} 和 {second_start} 至 {second_end}"
        cases.append((f"reference_{number}_total", label, args, expected))
        for code in ("DOT", "22413"):
            row_ids = [
                frame.loc[frame["StockCode"] == code, "source_row"].tolist()
                for frame in (first_rows, second_rows)
            ] if expected["status"] == "verified" else []
            cases.append((
                f"reference_{number}_{code}", f"{label}，追查 {code}",
                {**args, "detail_code": code},
                {**expected, "detail_counts": [len(rows) for rows in row_ids],
                 "detail_source_rows": [rows[:10] for rows in row_ids]},
            ))
    for day in EMPTY_DATES:
        cases.append((
            f"empty_{day}", f"比较基期和没有交易记录的 {day}",
            {**BASE_ARGS, "second_start": day, "second_end": day}, {"status": "no_data"},
        ))
    for case_id, args in EXTRA_INVALID_ARGS.items():
        cases.append((case_id, "检验工具参数拒绝规则", args, {"status": "invalid_args"}))
    return cases


def evaluate_case(db, case):
    case_id, question, args, expected = case
    try:
        periods, code = parse_comparison(json.dumps(args))
    except ValueError as error:
        actual = {"status": "invalid_args", "message": str(error)}
    else:
        result, details = compare_sales(db, periods, code)
        top = result.get("top_code_changes", [])
        actual = {
            "status": result["status"],
            "periods_inclusive": result["periods_inclusive"],
            "change_gbp": result.get("change_gbp"),
            "top_code": top[0]["code"] if top else None,
            "detail_counts": [count for _, count, _ in details],
            "detail_source_rows": [[row[0] for row in rows] for _, _, rows in details],
        }

    mismatches = [field for field, value in expected.items() if actual.get(field) != value]
    if "periods_inclusive" in actual:
        expected_ranges = (
            (args["first_start"], args["first_end"]),
            (args["second_start"], args["second_end"]),
        )
        if actual["periods_inclusive"] != expected_ranges:
            mismatches.append("periods_inclusive")
    return {
        "id": case_id,
        "question": question,
        "tool_args": args,
        "expected": expected,
        "actual": actual,
        "passed": not mismatches,
        "mismatches": mismatches,
    }


def main():
    workbook = Path(__file__).with_name("Online Retail.xlsx")
    cases = expanded_cases(workbook)
    with workbook.open("rb") as file:
        dataset_sha256 = file_digest(file, "sha256").hexdigest()
    with open_transactions() as db:
        results = [evaluate_case(db, case) for case in cases]
    passed = sum(item["passed"] for item in results)
    timestamp = datetime.now(timezone.utc)
    report = {
        "mode": "offline_fixed_parameters",
        "dataset": "practice/Online Retail.xlsx",
        "dataset_sha256": dataset_sha256,
        "reference": "历史已核对基准、独立 Pandas 复算、已查明的无记录日期及参数契约",
        "evaluated_at_utc": timestamp.isoformat(),
        "passed": passed,
        "total": len(results),
        "cases": results,
    }
    output_dir = Path(__file__).resolve().parents[1] / "evaluation"
    output_dir.mkdir(exist_ok=True)
    output_file = output_dir / f"reconciliation_{timestamp:%Y%m%dT%H%M%S%fZ}.json"
    with output_file.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)

    for item in results:
        status = "通过" if item["passed"] else "失败"
        print(f"{status} | {item['id']}", *item["mismatches"])
    print(f"离线评测：{passed}/{len(results)}")
    print(f"逐题报告：{output_file}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
