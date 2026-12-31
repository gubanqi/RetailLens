import argparse
from datetime import datetime, timezone
from getpass import getpass
import json
import os
from pathlib import Path
import re
from time import perf_counter
from types import SimpleNamespace

from openai import APIError, OpenAI

from evaluate_reconciliation import FORWARD, REVERSE
from reconciliation_agent import completion_incomplete, run_agent
from reconciliation_real_sql import open_transactions


PERIODS = (("2011-11-01", "2011-11-08"), ("2011-12-01", "2011-12-08"))
CASES = (
    ("forward", "2011 年 12 月 1–8 日比 11 月同期净销售额多还是少？请拆解成交和取消的影响。",
     PERIODS, FORWARD, None),
    ("alternate_wording", "以 2011 年 11 月的头八天为基期，对账同年十二月头八天的净销售额，解释两项变化。",
     PERIODS, FORWARD, None),
    ("reverse", "用 2011 年 12 月 1–8 日作基期，算 2011 年 11 月 1–8 日的净额变化，并拆解原因。",
     PERIODS[::-1], REVERSE, None),
    ("details", "对比 2011 年 11 月和 12 月各自 1 到 8 日的净额，拆解成交和取消影响，并展示 AMAZONFEE 明细。",
     PERIODS, FORWARD, "AMAZONFEE"),
    ("missing_year", "比较 11 月 1 到 8 日和 12 月 1 到 8 日的净销售额。", None, None, None),
    ("missing_days", "比较 2011 年 11 月和 12 月的净销售额，具体哪几天我还没定。", None, None, None),
)
PAGE_QUESTION = (
    "以 2011 年 11 月 1 日至 8 日为基期，以 2011 年 12 月 1 日至 8 日为对比期，"
    "比较净销售额，并追查 AMAZONFEE 的交易明细。"
)


def reply_matches_amounts(reply, expected):
    """独立解析本地模板，逐项核对方向和金额，不接受附加的自由结论。"""
    metric = r"(增加|减少|持平) £(\d{1,3}(?:,\d{3})*\.\d{2})。"
    match = re.fullmatch(
        rf"净销售额{metric}成交额{metric}取消交易使净额{metric}"
        r"(?:已查询本地明细：[A-Za-z0-9._ /、-]+。)?", reply
    )
    if not match:
        return False
    for index, field in enumerate(("net", "gross", "cancellation_impact")):
        direction, amount = match.group(2 * index + 1, 2 * index + 2)
        value = expected[field]
        if direction != ("增加" if value > 0 else "减少" if value < 0 else "持平"):
            return False
        if float(amount.replace(",", "")) != abs(value):
            return False
    return True


def evaluate_case(client, db, case):
    case_id, question, expected_periods, expected_amounts, detail_code = case
    proposals, tool_names = [], []
    finish_reasons = []
    generation_complete = True

    def confirm(periods):
        proposals.append(periods)
        return periods == expected_periods

    def create(**kwargs):
        nonlocal generation_complete
        response = client.chat.completions.create(**kwargs)
        finish_reasons.append(getattr(response.choices[0], "finish_reason", None))
        if completion_incomplete(response.choices[0]):
            generation_complete = False
        message = response.choices[0].message
        tool_names.extend(call.function.name for call in message.tool_calls or [])
        return response

    traced_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    start = perf_counter()
    try:
        answer, result, details = run_agent(traced_client, db, question, confirm)
    except APIError as error:
        return {
            "id": case_id,
            "question": question,
            "status": "api_error",
            "error_type": type(error).__name__,
            "elapsed_seconds": round(perf_counter() - start, 3),
        }

    answer = answer or ""
    if expected_periods is None:
        date_ok = not tool_names and not proposals
        tool_ok = None
        missing_field = r"年份|哪一年|哪年" if case_id == "missing_year" else r"日期|哪几天|起止|前几天|时间范围"
        answer_ok = date_ok and bool(re.search(missing_field, answer)) and bool(
            re.search(r"[？?]|请|告诉|确认|补充|指定", answer)
        )
    else:
        date_ok = proposals == [expected_periods]
        detail_ok = detail_code is None or (
            [count for _, count, _ in details] == [2, 2]
            and [row[0] for _, _, rows in details for row in rows] == [
                446436, 446535, 524603, 524604,
            ]
        )
        tool_ok = bool(result) and result.get("status") == "verified" and (
            result.get("periods_inclusive") == expected_periods
            and result.get("change_gbp") == expected_amounts
            and detail_ok
        )
        answer_ok = reply_matches_amounts(answer, expected_amounts)
        if detail_code:
            answer_ok = answer_ok and detail_code in answer.upper()

    return {
        "id": case_id,
        "question": question,
        "status": "passed" if date_ok and tool_ok is not False and answer_ok and generation_complete else "failed",
        "finish_reasons": finish_reasons,
        "generation_complete": generation_complete,
        "date_ok": date_ok,
        "clarification_source": "local_year_check" if case_id == "missing_year" and not tool_names else None,
        "tool_ok": tool_ok,
        "answer_ok": answer_ok,
        "expected_periods": expected_periods,
        "proposed_periods": proposals,
        "tools_requested": tool_names,
        "tool_result": result,
        "answer": answer,
        "elapsed_seconds": round(perf_counter() - start, 3),
    }


def verify_streamlit_page(key):
    from streamlit.testing.v1 import AppTest

    path = Path(__file__).with_name("retail_reconciliation_preview.py")
    page = AppTest.from_file(str(path), default_timeout=120).run()
    if page.exception:
        return {"status": "failed", "stage": "load_page"}
    page.text_area[0].set_value(PAGE_QUESTION)
    next(field for field in page.text_input if field.label == "DeepSeek API Key").set_value(key)
    next(button for button in page.button if button.label == "分析").click().run()
    if page.exception or page.session_state.scope_state != "ready":
        return {"status": "failed", "stage": "extract_dates"}
    periods = page.session_state.proposed_periods
    if periods != PERIODS or page.session_state.requested_code != "AMAZONFEE":
        return {"status": "failed", "stage": "date_or_code_mismatch", "periods": periods}
    if "real_reconciliation" in page.session_state:
        return {"status": "failed", "stage": "queried_before_confirmation"}

    next(button for button in page.button if button.label == "确认口径并计算").click().run()
    if page.exception or page.error or "real_reconciliation" not in page.session_state:
        return {"status": "failed", "stage": "query"}
    result, details = page.session_state.real_reconciliation
    if result.get("status") != "verified" or result.get("change_gbp") != FORWARD:
        return {"status": "failed", "stage": "amount_mismatch"}

    next(button for button in page.button if button.label == "查看交易明细").click().run()
    rows = [row[0] for _, records in details.get("AMAZONFEE", []) for row in records]
    if (page.exception or not page.selectbox or page.selectbox[0].value != "AMAZONFEE"
            or rows != [446436, 446535, 524603, 524604]):
        return {"status": "failed", "stage": "detail_mismatch"}
    return {"status": "passed", "periods": periods, "net_change_gbp": FORWARD["net"],
            "detail_code": "AMAZONFEE", "detail_count": len(rows)}


def main():
    parser = argparse.ArgumentParser(description="运行 RetailLens 真实模型评测")
    parser.add_argument("--with-page", action="store_true", help="用同一个 Key 验证 Streamlit 自由提问")
    args = parser.parse_args()
    key = (os.getenv("DEEPSEEK_API_KEY") or getpass("请输入 DeepSeek API Key：")).strip()
    if not key:
        raise SystemExit("缺少 DeepSeek API Key。")
    client = OpenAI(api_key=key, base_url="https://api.deepseek.com", timeout=15, max_retries=0)
    results = []
    with open_transactions() as db:
        for case in CASES:
            item = evaluate_case(client, db, case)
            results.append(item)
            print(f"{item['id']}: {item['status']}", flush=True)
            if item.get("error_type") in {"AuthenticationError", "PermissionDeniedError"}:
                break
    passed = sum(item["status"] == "passed" for item in results)
    page_result = None
    if args.with_page:
        if any(item.get("error_type") in {"AuthenticationError", "PermissionDeniedError"}
               for item in results):
            page_result = {"status": "skipped", "stage": "authentication"}
        else:
            page_result = verify_streamlit_page(key)
        print(f"Streamlit 页面：{page_result['status']}", flush=True)
    timestamp = datetime.now(timezone.utc)
    report = {
        "mode": "live_model_with_local_sql",
        "model": "deepseek-flash",
        "scoring": "分别检查日期、工具金额、指定明细、模型结束原因和本地结论中三个指标的方向及金额",
        "evaluated_at_utc": timestamp.isoformat(),
        "passed": passed,
        "executed": len(results),
        "planned": len(CASES),
        "streamlit_live_check": page_result,
        "cases": results,
    }
    output_dir = Path(__file__).resolve().parents[1] / "evaluation"
    output_dir.mkdir(exist_ok=True)
    output = output_dir / f"reconciliation_model_{timestamp:%Y%m%dT%H%M%S%fZ}.json"
    with output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
    print(f"通过 {passed}/{len(results)}，计划 {len(CASES)} 题。")
    print(f"逐题报告：{output}")
    page_ok = page_result is None or page_result["status"] == "passed"
    return 0 if passed == len(CASES) and page_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
