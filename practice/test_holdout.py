import json
from unittest.mock import Mock
import pytest
import evaluate_holdout as h


@pytest.mark.parametrize("text,expected", [
    ("仅保留来自加拿大的订单", "全表"), ("去掉荷兰交易", "全表"),
    ("只看 UK 订单", "全表"), ("对比期尚未确定", "起止日期"),
    ("基期还没定", "起止日期"), ("起止日期待定", "起止日期"),
])
def test_local_clarification(text, expected):
    client = Mock()
    periods, code, msg = h.ev.agent.propose_comparison(client, "2011年两期销售额，" + text)
    assert not periods and not code and expected in msg
    client.chat.completions.create.assert_not_called()


@pytest.mark.parametrize("text", [
    "不是只算英国", "不要排除德国", "别把法国排除", "不只是英国",
    "只算净销售额", "只看编码POST的明细", "基期已经确定",
])
def test_keep_whole_store(text):
    assert h.ev.agent.web_clarification("2011年1月和2月各前3天全店对账，" + text) is None


def test_duplicate_dates_blocked():
    client = Mock()
    client.chat.completions.create.return_value = h.ev.mock_reply(("2011-01-01",)*4)
    assert "完全相同" in h.ev.agent.propose_comparison(client, "2011年1月2日比1月1日如何？")[2]


def test_web_local_before_key(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from pathlib import Path
    client = Mock()
    monkeypatch.setattr("native_scope.scope_client", client)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    page = AppTest.from_file(str(Path(__file__).with_name("retail_reconciliation_preview.py"))).run()
    for question, hint in [("2011年3月和4月各前两天，只看意大利", "全表"),
                           ("2011年8月1日到5日是基期，对比期未确定", "起止日期")]:
        page.text_area[0].set_value(question)
        next(b for b in page.button if b.label == "分析").click().run()
        assert not page.exception and any(hint in t.value for t in page.text)
        assert all(b.label != "确认口径并计算" for b in page.button)
    client.assert_not_called()


@pytest.mark.parametrize("stop_at", [1,13,None])
def test_round_boundary(monkeypatch, stop_at):
    h.preflight()
    targets = {q: e for _,q,e in h.ALL}
    def post(body, key):
        payload = json.loads(body)
        assert set(payload) == {"model","messages","tools","max_tokens","thinking"}
        system, question = payload["messages"]
        assert system == {"role":"system","content":h.ev.agent.WEB_PROMPT}
        if send.call_count == stop_at:
            return 400, b"PRIVATE"
        reply = h.ev.mock_reply(targets[question["content"]])
        for call in reply.choices[0].message.tool_calls:
            call.type = "function"
        return 200, json.dumps(reply, default=vars).encode()
    send = Mock(side_effect=post)
    monkeypatch.setattr("native_scope.post", send)
    events = []
    r = h.batch.evaluate("PRIVATE", events.append, cases=h.ALL, limit=h.LIMIT)
    assert send.call_count == r["requests"] == (stop_at or 24)
    assert r["stopped"] == bool(stop_at)
    assert "PRIVATE" not in str(events) + str(r)
    if not stop_at:
        assert r["passed"] == 40
