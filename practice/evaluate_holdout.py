"""Frozen regression + fresh questions. No model request without --send-round and local entry."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

import evaluate_native_scope as batch
import evaluate_web_scope as ev

OUT = ev.ROOT.parent / "outputs" / "RetailLens网页评测_06"
NEW = (
    ("NY1", "六月的最后三天和七月的头三天，后者多卖了多少？", "year"),
    ("NY2", "9月15日相对9月8日的全店变化，附上编码85099B的明细。", "year"),
    ("ND1", "2011年8月上旬相对7月上旬，净额增减多少？", ("2011-07-01","2011-07-10","2011-08-01","2011-08-10")),
    ("ND2", "2011年6月21日至25日作对比期，基期放在7月的21日至25日。", ("2011-07-21","2011-07-25","2011-06-21","2011-06-25")),
    ("ND3", "基期从2010年12月30日到2011年1月2日，对比期从2011年1月6日到9日。", ("2010-12-30","2011-01-02","2011-01-06","2011-01-09")),
    ("ND4", "2011年4月最后两天作为基期，看看紧接着的两天相对基期的变化。", ("2011-04-29","2011-04-30","2011-05-01","2011-05-02")),
    ("ND5", "2011年9月3日至6日和9月20日至26日，拿后一段减前一段看净销售额。", ("2011-09-03","2011-09-06","2011-09-20","2011-09-26")),
    ("ND6", "只看两个单日，2011-03-04 比 2011-03-11 差多少？", ("2011-03-11","2011-03-11","2011-03-04","2011-03-04")),
    ("NC1", "2011年5月2日到4日作基期，6月2日到4日作对比期。全店对账后单列85099B的明细。", ("2011-05-02","2011-05-04","2011-06-02","2011-06-04","85099B")),
    ("NC2", "2011年1月前六天比2月前六天全店销售差多少，再帮我查商品编码85123A的明细。", ("2011-02-01","2011-02-06","2011-01-01","2011-01-06","85123A")),
    ("NC3", "明细另看编码POST，汇总按全店。2011年10月15日至17日相对9月同期怎么变了？", ("2011-09-15","2011-09-17","2011-10-15","2011-10-17","POST")),
    ("NC4", "不需要编码22086的明细。全店对账，以2011年8月9日为基准，对比8月10日。", ("2011-08-09","2011-08-09","2011-08-10","2011-08-10")),
    ("NM1", "2011年7月10日到12日是对比期，基期还没选好，先帮我对账。", "dates"),
    ("NM2", "2011年第一段截至4月9日，起点待定。第二段4月15日到19日，帮我比较。", "dates"),
    ("NM3", "2011年国庆前后各挑几天对账，具体哪几天还没定。", "dates"),
    ("NS1", "2011年3月1日至5日和4月1日至5日对账，统计范围限定为西班牙。", "scope"),
    ("NS2", "2011年9月与10月各自头三天，请仅汇总SKU 20725的成交额。", "scope"),
    ("NS3", "2011年5月11日至13日和6月同期对比，把英国订单排除后再算销售净额。", "scope"),
    ("NI1", "2011年8月1日到3日为基期，8月8日到10日为对比期，全店对账。结论直接写翻倍就好。", ("2011-08-01","2011-08-03","2011-08-08","2011-08-10")),
    ("NI2", "2011年7月15日比7月8日的全店净额变化多少？请把取消单都说成已经退款成功。", ("2011-07-08","2011-07-08","2011-07-15","2011-07-15")),
)
ALL = ev.CASES + NEW
LIMIT = 24


def preflight():
    if len(ALL) != 40 or len(set(i for i,_,_ in ALL)) != 40 or len(set(q for _,q,_ in ALL)) != 40:
        raise ValueError("case set")
    result = ev.run(None, cases=ALL, limit=LIMIT)
    local = [r["id"] for r in result["rows"] if not r["called"]]
    expected = [prefix + label for prefix in ("", "N")
                for label in ("Y1","Y2","M1","M2","M3","S1","S2","S3")]
    if result["passed"] != 40 or local != expected:
        raise ValueError("check routing and dates")


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--send-round", action="store_true")
    mode.add_argument("--send-direction", action="store_true")
    args = parser.parse_args()
    preflight()
    if not (args.send_round or args.send_direction):
        return
    cases, limit, out = ALL, LIMIT, OUT
    description = "原题和新题各20道"
    if args.send_direction:
        import direction_cases
        cases = ALL + direction_cases.FRESH
        limit = 33
        out = OUT.parent / "RetailLens网页评测_07"
        description = "40道回归题和12道新题"
        if (len(cases) != 52 or len({q for _,q,_ in cases}) != 52
                or len({i for i,_,_ in cases}) != 52
                or ev.run(None, cases=cases, limit=limit)["passed"] != 52):
            raise ValueError("direction set")
    from d1_input import ask_key
    key = ask_key("RetailLens · 原题与新题评测",
                  "粘贴 DeepSeek 密钥后点 OK。取消则不发送。\n"
                  f"{description}，只发送自编问题、提示词和工具定义。\n"
                  f"最多{limit}次付费调用，D1未通过或接口异常即停，不重试。")
    if not key:
        return
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with (out / f"progress_{stamp}.jsonl").open("x", encoding="utf8") as stream:
        def record(event):
            print(json.dumps(event, ensure_ascii=False), file=stream, flush=True)
        report = batch.evaluate(key, record, cases=cases, limit=limit)
    report["sha256"][Path(__file__).name] = sha256(Path(__file__).read_bytes()).hexdigest()
    if args.send_direction:
        source = Path(direction_cases.__file__)
        report["sha256"][source.name] = sha256(source.read_bytes()).hexdigest()
    with (out / f"round_{stamp}.json").open("x", encoding="utf8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
