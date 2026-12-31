"""Read aggregate results from the local RetailLens API."""

import argparse
from datetime import date
import json
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


def iso_date(value: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("日期必须是有效日期，格式为 YYYY-MM-DD。")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("first_start", "first_end", "second_start", "second_end"):
        parser.add_argument(field, type=iso_date)
    args = parser.parse_args()

    request = Request(
        "http://127.0.0.1:8504/reconciliation",
        data=json.dumps(vars(args)).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=20) as response:
            data = json.load(response)
    except HTTPError as exc:
        if exc.code == 422:
            problem = json.load(exc)
            parser.exit(2, f"RetailLens 拒绝日期参数：{problem['detail']}\n")
        parser.exit(2, f"RetailLens 查询失败，HTTP {exc.code}。\n")
    except (URLError, TimeoutError):
        parser.exit(2, "无法连接本地 RetailLens API，请先启动 127.0.0.1:8504。\n")
    except (ValueError, UnicodeError):
        parser.exit(2, "RetailLens 返回了无法读取的结果。\n")

    fields = ("status", "periods_inclusive", "period_totals_gbp", "change_gbp")
    print(json.dumps({key: data[key] for key in fields if key in data}, ensure_ascii=False))


if __name__ == "__main__":
    main()
