"""One D1 proposal only. Default: local fixture. No database or batch runner."""
import argparse
from datetime import datetime, timezone
from getpass import getpass
from hashlib import sha256
from native_scope import encode, post, decode
import json
import sys
from types import SimpleNamespace as NS

from evaluate_web_scope import CASES, ROOT, agent, mock_reply

(_, QUESTION, EXPECTED), = [case for case in CASES if case[0] == "D1"]
OUT = ROOT.parent / "outputs" / "RetailLens_D1_04"
# Pin the reviewed SDK body. Recheck against MockTransport if the prompt changes.
BODY_SHA = "311e9637630222f0e1408b797b10a811f23ae8184596bfe00aa1ddb36a0e8206"


def diagnose(key=None):
    report = dict(case="D1", mode="fixture" if key is None else "native",
                  attempts=0, status="error", stage="prepare")

    def create(**kwargs):
        body = encode(**kwargs)
        report.update(body_bytes=len(body), body_sha256=sha256(body).hexdigest())
        if report["body_sha256"] != BODY_SHA or report["attempts"]:
            raise ValueError("unexpected request")
        if key is None:
            return mock_reply(EXPECTED)
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("key format")
        report.update(stage="transport", attempts=1)
        status, raw = post(body, key)
        report["stage"] = "response"
        obj = decode(status, raw, report)
        report["stage"] = "usage"
        u = obj["usage"]
        a, b, total = (u[k] for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
        if not all(type(n) is int and n > 0 for n in (a, b, total)) or a+b != total:
            raise ValueError("usage")
        report.update(input_tokens=a, output_tokens=b, total_tokens=total, stage="completion")
        choice, = obj["choices"]
        finish = choice["finish_reason"]
        if finish not in ("stop", "tool_calls"):
            raise ValueError("incomplete")
        msg = choice["message"]
        calls = msg.get("tool_calls") or []
        report.update(finish=finish, tools=len(calls), stage="arguments")
        if len(calls) != 1 or calls[0]["type"] != "function":
            raise ValueError("tool count or type")
        fn = NS(**calls[0]["function"])
        if not isinstance(fn.arguments, str) or "detail_code" in json.loads(fn.arguments):
            raise ValueError("unexpected arguments")
        message = NS(tool_calls=[NS(function=fn)], content=None)
        return NS(choices=[NS(finish_reason=finish, message=message)])

    try:
        client = NS(chat=NS(completions=NS(create=create)))
        periods, code, _ = agent.propose_comparison(client, QUESTION)
        if not periods:
            report.update(status="blocked", stage="local")
        else:
            dates = (*periods[0], *periods[1])
            ok = dates == EXPECTED and code is None
            report.update(stage="dates", dates=dates, status="passed" if ok else "failed")
    except Exception as exc:
        # Exception text can contain credentials or server-provided content.
        report["error_type"] = type(exc).__name__
        if report["stage"] == "arguments":
            report["status"] = "failed"
    return report


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--send-d1", action="store_true", help="仅发送 D1 一次，可能计费")
    live = parser.parse_args().send_d1
    key = None
    if live:
        if not sys.stdin.isatty():
            parser.error("请使用交互终端")
        key = getpass("仅发送 D1 一次，可能计费。输入 DeepSeek Key，留空取消：").strip()
        if not key:
            return
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = OUT / (("native_" if live else "fixture_") + stamp + ".json")
    with path.open("x", encoding="utf8") as stream:
        result = diagnose(key)
        json.dump(result, stream, indent=2)
    print(result, path)
    if result["status"] != "passed":
        sys.exit(1)


if __name__ == "__main__":
    main()
