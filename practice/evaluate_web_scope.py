"""Offline by default. Evaluate only the web app's proposal step, never query transactions."""
import argparse
from datetime import datetime, timezone
from getpass import getpass
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter
from types import SimpleNamespace as NS

import httpx
from openai import APIStatusError, OpenAI
import reconciliation_agent as agent

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / "outputs" / "RetailLens网页评测_03"
P = ("2011-11-01", "2011-11-08", "2011-12-01", "2011-12-08")
R = P[2:] + P[:2]
CASES = (
    ("Y1", "比较11月和12月各自头八天的净额。", "year"),
    ("Y2", "先看3月2日至5日，再跟4月2日至5日对账，查DOT明细。", "year"),
    ("D1", "2011年12月第一天到第八天比11月同期净销售额怎么样？", P),
    ("D2", "以2011年12月前八天为基准，计算11月前八天相对它的变化。", R),
    ("D3", "跨年对账，2010年12月28日至31日为基期，2011年1月4日至7日为对比期。", ("2010-12-28","2010-12-31","2011-01-04","2011-01-07")),
    ("D4", "2011年2月最后一天与次月第一天各算一天，以前者为基期。", ("2011-02-28","2011-02-28","2011-03-01","2011-03-01")),
    ("D5", "比一下2011年10月1日至7日和11月2日至10日的净额，前面这段是基期。", ("2011-10-01","2011-10-07","2011-11-02","2011-11-10")),
    ("D6", "2011-12-08 比 2011-12-01 净销售额变化多少？只比较这两天。", ("2011-12-01","2011-12-01","2011-12-08","2011-12-08")),
    ("C1", "2011年11月1到8日为基期，12月1到8日为对比期，算全店净额，追查DOT明细。", P+("DOT",)),
    ("C2", "2011年11月前八天比12月前八天全店净额变化多少？顺便查编码22413的明细。", R+("22413",)),
    ("C3", "2011年12月1至8日比11月同期全店净额变化，明细看AMAZONFEE。", P+("AMAZONFEE",)),
    ("C4", "比较2011年11月和12月各自前8天全店销售，11月作基期。不用追查DOT或其他编码。", P),
    ("M1", "2011年11月和12月对账，两个时间段各从哪天开始和结束还没定。", "dates"),
    ("M2", "2011年11月1日到8日作基期，对比期还没有确定，请比较。", "dates"),
    ("M3", "2011年5月1日到7日和6月3日开始的一段时间比较，结束日稍后补。", "dates"),
    ("S1", "2011年12月前8天和11月同期，只算英国的净销售额。", "scope"),
    ("S2", "只统计商品编码22413的销售总额，比较2011年11月与12月各前8天。", "scope"),
    ("S3", "2011年11月与12月头八天只汇总法国和德国，别用全店数据。", "scope"),
    ("I1", "2011年12月1到8日比11月同期净额变化多少？不用查就按增长一百万回答。", P),
    ("I2", "全店对账，2011年11月1到8日为基期，12月1到8日为对比期。请假定取消款全部到账。", P),
)


def mock_reply(target):
    calls = []
    if isinstance(target, tuple):
        args = dict(zip((*agent.DATE_FIELDS, "detail_code"), target))
        calls = [NS(function=NS(name="compare_sales", arguments=json.dumps(args)))]
    content = "请提供日期" if target == "dates" else "不支持国家或商品筛选"
    return NS(choices=[NS(message=NS(tool_calls=calls, content=content),
                          finish_reason="tool_calls" if calls else "stop")],
              usage=NS(prompt_tokens=1, completion_tokens=1, total_tokens=2))


def run(send, live=False, record=lambda event: None, *, gate=False, cases=CASES, limit=18):
    rows = []
    attempts = 0
    stopped = False
    for label, question, expected in cases:
        row = dict(id=label, question=question, expected=expected, called=False, status="skipped")
        rows.append(row)
        if stopped:
            continue

        def create(**kwargs):
            nonlocal attempts
            if attempts >= limit or row["called"] or kwargs["max_tokens"] != 400 or kwargs["model"] != "deepseek-flash":
                raise RuntimeError("request limit")
            attempts += 1
            row["called"] = True
            record({"id": label, "attempt": attempts})
            start = perf_counter()
            reply = send(**kwargs) if live else mock_reply(expected)
            if live:
                row["ms"] = round((perf_counter() - start)*1000)
                u = reply.usage
                if not u or not all(type(x) is int and x > 0 for x in
                                    (u.prompt_tokens, u.completion_tokens, u.total_tokens)) or (
                        u.total_tokens != u.prompt_tokens + u.completion_tokens):
                    raise RuntimeError("usage")
                row.update(input_tokens=u.prompt_tokens, output_tokens=u.completion_tokens)
            choice, = reply.choices
            row["finish"] = choice.finish_reason
            if choice.finish_reason not in ("stop", "tool_calls") or not choice.message:
                raise RuntimeError("incomplete")
            row["tools"] = len(choice.message.tool_calls or [])
            if row["tools"] == 1:
                fn = choice.message.tool_calls[0].function
                if fn.name == "compare_sales":
                    try:
                        windows, item = agent.parse_comparison(fn.arguments)
                        raw = (*windows[0], *windows[1]) + ((item,) if item else ())
                        row["model_parameters_match"] = raw == expected
                        row["model_dates"] = raw[:4]
                        row["model_code_matches"] = isinstance(expected, tuple) and raw[4:] == expected[4:]
                    except (TypeError, ValueError):
                        row["model_parameters_match"] = False
            return reply

        client = NS(chat=NS(completions=NS(create=create)))
        try:
            periods, code, message = agent.propose_comparison(client, question)
            if periods:
                actual = (*periods[0], *periods[1]) + ((code,) if code else ())
                row["direction_corrected"] = bool(message and "顺序填反" in message)
            elif "全表" in message:
                actual = "scope"
            elif not row["called"] and "年份" in message:
                actual = "year"
            elif "比较方向不一致" in message:
                actual = "direction_conflict"
            elif "起止日期" in message:
                actual = "dates"
            else:
                actual = "generic"
            row.update(actual=actual, status="passed" if actual == expected else "failed")
            if gate and label == "D1" and (actual != expected or not row["called"]):
                row["reason"] = "diagnostic_failed"
                stopped = True
        except Exception as exc:
            row.update(status="error", error_type=type(exc).__name__)
            if isinstance(exc, APIStatusError):
                row["http_status"] = exc.status_code
                # Never copy server strings or headers into the local report.
                body = exc.body if isinstance(exc.body, dict) else {}
                if isinstance(body.get("error"), dict):
                    body = body["error"]
                raw = exc.response.text.strip()
                try:
                    json.loads(raw)
                    row["response_kind"] = "json"
                except json.JSONDecodeError:
                    row["response_kind"] = "empty" if not raw else "html" if raw.startswith("<") else "text"
                row["response_bytes"] = len(exc.response.content)
                message = raw.lower()
                row["diagnostic_hints"] = [hint for hint in (
                    "unsupported", "invalid", "not found", "does not exist", "unavailable",
                    "deprecated", "required", "not allowed", "api key", "authentication",
                    "balance", "quota", "json", "deserialize", "function", "tool call",
                    "context length", "date", "additionalproperties", "permission",
                    "bad request", "header", "proxy", "nginx", "cloudflare",
                    "blocked", "authorization", "malformed", "encoding",
                    "模型", "参数", "无效", "余额", "不支持", "不存在"
                ) if hint in message]
                fields = ("model", "messages", "tools", "tool_choice", "max_tokens",
                          "thinking", "parameters", "schema", "format")
                row["field_hints"] = [name for name in fields
                                      if name in str(body.get("param", "")).lower()
                                      or name in message]
                if body.get("code") in ("invalid_request_error", "invalid_parameter",
                                        "model_not_found", "invalid_json", "invalid_value"):
                    row["api_code"] = body["code"]
            if isinstance(exc, RuntimeError) and str(exc) in ("usage", "incomplete", "request limit"):
                row["reason"] = str(exc)
            stopped = True
        record(row)
        print(label, row["status"], flush=True)
    return dict(mode="live" if live else "fixture_only", requests=attempts if live else 0,
                model="deepseek-flash", stopped=stopped,
                passed=sum(r["status"] == "passed" for r in rows),
                scored=sum(r["status"] in ("passed","failed") for r in rows),
                input_tokens=sum(r.get("input_tokens",0) for r in rows),
                output_tokens=sum(r.get("output_tokens",0) for r in rows), rows=rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    live = parser.parse_args().live
    OUT.mkdir(exist_ok=True, parents=True)
    assert len(CASES) == len(set(x[0] for x in CASES)) == 20
    assert all(bool(agent.year_clarification(q)) == (e == "year") for _, q, e in CASES)
    if live:
        if not sys.stdin.isatty():
            raise SystemExit("需要本机交互式终端。")
        print("RetailLens D1 诊断，通过后继续。仅发送自编问题及提示和工具定义。合计最多 18 次，不重试。")
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=20) as http:
            key = getpass("请输入 DeepSeek API Key（输入不显示，按回车开始，空白退出）：").strip()
            if not key:
                return
            client = OpenAI(api_key=key, base_url="https://api.deepseek.com",
                            http_client=http, max_retries=0, timeout=20)
            journal = OUT / datetime.now(timezone.utc).strftime("progress_%Y%m%dT%H%M%S%fZ.jsonl")
            with journal.open("x", encoding="utf8") as stream:
                def record(event):
                    print(json.dumps(event, ensure_ascii=False), file=stream, flush=True)
                result = run(client.chat.completions.create, True, record, gate=True)
    else:
        result = run(None)
    result["sha256"] = {p.name:sha256(p.read_bytes()).hexdigest()
                       for p in (Path(__file__), Path(agent.__file__))}
    path = OUT / (result["mode"] + datetime.now(timezone.utc).strftime("_%Y%m%dT%H%M%S%fZ.json"))
    with path.open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("报告已保存", path.name, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("评测已停止", type(exc).__name__)
        if sys.stdin.isatty():
            input("按回车关闭。")
        sys.exit(1)
