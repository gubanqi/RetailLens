"""Interactive 20-case evaluation. Only --send-batch opens the password dialog."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

import evaluate_web_scope as ev
import native_scope

OUT = ev.ROOT.parent / "outputs" / "RetailLens网页评测_05"


def evaluate(key, record, *, cases=ev.CASES, limit=18):
    responses = []
    send = native_scope.scope_client(key, responses.append).chat.completions.create
    def log(event):
        if event.get("called") and responses:
            event["transport"] = responses.pop()
        record(event)
    result = ev.run(send, True, log, gate=True, cases=cases, limit=limit)
    result["transport"] = "native_https"
    result["sha256"] = {p.name: sha256(p.read_bytes()).hexdigest()
                        for p in map(Path, [__file__, ev.__file__, ev.agent.__file__, native_scope.__file__])}
    return result


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--send-batch", action="store_true")
    if not parser.parse_args().send_batch:
        return ev.run(None)
    if (len(ev.CASES) != 20 or len({c[0] for c in ev.CASES}) != 20
            or [c[0] for c in ev.CASES[:3]] != ["Y1", "Y2", "D1"]
            or [i for i,q,_ in ev.CASES if ev.agent.year_clarification(q)] != ["Y1","Y2"]):
        raise RuntimeError("case set changed")
    from d1_input import ask_key
    key = ask_key("RetailLens · DeepSeek 网页评测",
                  "请粘贴 DeepSeek 密钥，点 OK 开始。取消则不发送。\n"
                  "仅发送自编题、提示词和工具定义，最多 18 次，可能计费。\n"
                  "首题未通过或接口异常即停止，不重试。")
    if not key:
        return
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with (OUT / f"progress_{stamp}.jsonl").open("x", encoding="utf8") as journal:
        def record(event):
            print(json.dumps(event, ensure_ascii=False), file=journal, flush=True)
        result = evaluate(key, record)
    with (OUT / f"native_{stamp}.json").open("x", encoding="utf8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
