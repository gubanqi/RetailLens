from datetime import date, timedelta
from getpass import getpass
import json
import os
import re

from openai import OpenAI

from reconciliation_real_sql import (
    open_transactions,
    query_product_changes,
    query_product_details,
    query_totals,
)


DATE_FIELDS = ("first_start", "first_end", "second_start", "second_end")
TOOL = {
    "type": "function",
    "function": {
        "name": "compare_sales",
        "description": (
            "比较两个明确日期区间的成交、取消和净销售额。"
            "四个日期按用户原话填写，起始日和结束日都包含。"
            "例如 2011 年 11 月 1–8 日填 2011-11-01 和 2011-11-08。"
            "可指定一个商品编码同时取回本地明细。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                **{field: {"type": "string", "format": "date"} for field in DATE_FIELDS},
                "detail_code": {"type": "string", "description": "用户明确指定的商品编码"},
            },
            "required": list(DATE_FIELDS),
            "additionalProperties": False,
        },
    },
}

SYSTEM_PROMPT = (
    "你是 RetailLens。使用简体中文。缺少年份、日期边界或两期范围时先澄清。"
    "不要猜测日期或默认比较整月。工具的起止日期都包含，直接照用户给出的日期填写。"
    "不用加减一天。比较 12 月比 11 月的变化时，11 月填 first，12 月填 second。"
    "2011 年 12 月最后一个可比较的完整日期是 8 日。"
    "用户要求看明细但未给编码时，可先查询两期差额，再用查询结果中的编码请求明细。"
    "工具返回已核对的 GBP 金额；只根据工具结果解释，指出涨跌实际方向。"
    "明细由本机展示，禁止编造发票或推断退款到账。"
)


def year_clarification(question):
    has_year = re.search(r"(?<!\d)\d{4}(?=\s*年|\s*[-/.]\s*\d)", question)
    if not has_year:
        return "请补充要比较的年份，例如 2011 年 11 月 1–8 日和 12 月 1–8 日。"
    return None


def parse_comparison(raw_args):
    try:
        args = json.loads(raw_args)
    except json.JSONDecodeError as error:
        raise ValueError("工具参数必须是有效的 JSON。") from error
    if not isinstance(args, dict) or set(args) - {*DATE_FIELDS, "detail_code"}:
        raise ValueError("工具参数包含未知字段或格式无效。")
    dates = []
    for field in DATE_FIELDS:
        value = args.get(field)
        if not isinstance(value, str):
            raise ValueError("日期必须写成 YYYY-MM-DD。")
        try:
            parsed = date.fromisoformat(value)
        except ValueError as error:
            raise ValueError("日期必须是有效日期，格式为 YYYY-MM-DD。") from error
        if parsed.isoformat() != value:
            raise ValueError("日期必须写成 YYYY-MM-DD。")
        dates.append(value)
    first_start, first_end, second_start, second_end = dates
    if not ("2010-12-01" <= first_start <= first_end <= "2011-12-08"
            and "2010-12-01" <= second_start <= second_end <= "2011-12-08"):
        raise ValueError("日期区间必须有序且位于数据的完整日期范围。")
    code = args.get("detail_code")
    if code is not None and (not isinstance(code, str) or not code.strip() or len(code) > 32):
        raise ValueError("商品编码必须是 1 至 32 个字符的文本。")

    return (tuple(dates[:2]), tuple(dates[2:])), code.strip() if code else None


def propose_comparison(client, question):
    clarification = year_clarification(question)
    if clarification:
        return None, None, clarification
    response = client.chat.completions.create(
        model="deepseek-flash",
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT + (
                "本轮只提取日期，尚未查询。明确提出两期对账且未要求限定总额范围时，按全表处理。"
                "国家、地区、商品筛选后再汇总等超出范围的问题，请直接说明。"
                "detail_code 只用于追查明细，不能作为两期总额的筛选条件。"
            )},
            {"role": "user", "content": question},
        ],
        tools=[TOOL],
        max_tokens=400,
        extra_body={"thinking": {"type": "disabled"}},
    )
    message = response.choices[0].message
    calls = message.tool_calls or []
    if not calls:
        return None, None, message.content or "请给出两期的完整起止日期。"
    if len(calls) != 1 or calls[0].function.name != "compare_sales":
        raise ValueError("日期提取应返回一次 compare_sales 工具调用。")
    periods, code = parse_comparison(calls[0].function.arguments)
    return periods, code, None


def compare_sales(db, periods, code):
    sql_periods = [
        (start, (date.fromisoformat(end) + timedelta(days=1)).isoformat())
        for start, end in periods
    ]
    first_dates, second_dates = sql_periods
    totals = [query_totals(db, *period) for period in (first_dates, second_dates)]
    if any(row[0] == 0 for row in totals):
        return {"status": "no_data", "periods_inclusive": periods}, []
    first, second = totals
    changes = query_product_changes(db, first_dates, second_dates, totals)
    details = []
    if code:
        for period, sql_dates in zip(periods, sql_periods):
            rows = query_product_details(db, *sql_dates, code)
            details.append((period, len(rows), rows[:10]))
    return {
        "status": "verified",
        "periods_inclusive": periods,
        "period_totals_gbp": [
            {"gross": round(row[1], 2), "cancellation": round(row[2], 2), "net": round(row[3], 2)}
            for row in totals
        ],
        "change_gbp": {
            "gross": round(second[1] - first[1], 2),
            "cancellation_impact": round(first[2] - second[2], 2),
            "net": round(second[3] - first[3], 2),
        },
        "top_code_changes": [
            {"code": item[0], "net_change_gbp": round(item[3], 2)}
            for item in changes[:5]
        ],
        "local_detail_count": sum(item[1] for item in details),
    }, details


def run_agent(client, db, question, confirm_periods):
    clarification = year_clarification(question)
    if clarification:
        return clarification, None, []
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    local_details = []
    verified_result = None
    confirmed_periods = None
    last_tool_error = None
    answer = "已达到模型调用上限。"
    for _ in range(4):
        response = client.chat.completions.create(
            model="deepseek-flash",
            messages=messages,
            tools=[TOOL],
            max_tokens=600,
            extra_body={"thinking": {"type": "disabled"}},
        )
        message = response.choices[0].message
        if not message.tool_calls:
            answer = message.content
            break
        messages.append({
            "role": "assistant",
            "content": message.content,
            "tool_calls": [call.model_dump(exclude_none=True) for call in message.tool_calls],
        })
        for call in message.tool_calls:
            try:
                if call.function.name != "compare_sales":
                    raise ValueError("工具未登记。")
                periods, code = parse_comparison(call.function.arguments)
                if confirmed_periods is None:
                    if not confirm_periods(periods):
                        return "已取消查询，请重新输入正确的日期范围。", None, []
                    confirmed_periods = periods
                elif periods != confirmed_periods:
                    raise ValueError("后续工具调用必须沿用已确认的两个日期区间。")
                result, details = compare_sales(db, confirmed_periods, code)
                last_tool_error = None
                if result["status"] == "verified":
                    verified_result = result
                local_details.extend(details)
            except ValueError as error:
                last_tool_error = str(error)
                result = {"status": "error", "message": last_tool_error}
            messages.append({
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, ensure_ascii=False),
            })
    if verified_result is None and last_tool_error is not None:
        answer = f"对账未完成：{last_tool_error}"
    return answer, verified_result, local_details


def confirm_in_terminal(periods):
    first, second = periods
    print(f"基期：{first[0]} 至 {first[1]}（含首尾）")
    print(f"对比期：{second[0]} 至 {second[1]}（含首尾）")
    return input("核对日期和比较方向后，输入 y 才执行查询：").strip().lower() == "y"


def main():
    question = input("请输入两个期间的销售对账问题：").strip()
    if not question:
        raise SystemExit("请先输入问题。")
    key = os.environ.get("DEEPSEEK_API_KEY") or getpass("请输入 DeepSeek API Key：")
    if not key.strip():
        raise SystemExit("缺少 DeepSeek API Key。")
    client = OpenAI(api_key=key, base_url="https://api.deepseek.com", timeout=15, max_retries=0)
    with open_transactions() as db:
        answer, verified_result, details = run_agent(client, db, question, confirm_in_terminal)
    if verified_result:
        print("已核对的本地计算：", json.dumps(verified_result, ensure_ascii=False))
    print("对账回复：", answer or "没有返回文字。")
    for period, count, rows in details:
        print(f"本地交易明细 {period[0]} 至 {period[1]}（含首尾）｜展示 {len(rows)}/{count} 条")
        for row in rows:
            print(*row, sep=" | ")


if __name__ == "__main__":
    main()
