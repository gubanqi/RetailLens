import json
from unittest.mock import Mock
import pytest
import evaluate_native_scope as batch
import reconciliation_agent as agent
from evaluate_web_scope import CASES, mock_reply


def test_reversed_months_blocked_without_silent_repair():
    client = Mock()
    create = client.chat.completions.create
    dates = ("2011-04-01", "2011-04-05", "2011-05-01", "2011-05-05")
    create.return_value = mock_reply(dates)
    q = "2011年4月前五天比5月前五天的净额如何？"
    periods, code, message = agent.propose_comparison(client, q)
    assert not periods and not code and "比较方向不一致" in message
    create.return_value = mock_reply(dates[2:] + dates[:2])
    assert agent.propose_comparison(client, q)[0] == (dates[2:], dates[:2])


def test_product_total_not_detail():
    client = Mock()
    create = client.chat.completions.create
    q = "2011年3月和4月各前五天，请仅汇总SKU AB-39的成交额"
    assert "全表" in agent.propose_comparison(client, q)[2]
    create.assert_not_called()
    create.return_value = mock_reply(("2011-03-01","2011-03-05","2011-04-01","2011-04-05","AB-39"))
    assert agent.propose_comparison(client, "2011年3月和4月各前五天全店对账，只查编码AB-39的明细")[1] == "AB-39"


@pytest.mark.real_data
def test_native_streamlit_roundtrip(monkeypatch):
    from evaluate_reconciliation import BASE_ARGS
    from evaluate_reconciliation_model import verify_streamlit_page
    args = {**BASE_ARGS, "detail_code": "AMAZONFEE"}
    fn = dict(name="compare_sales", arguments=json.dumps(args))
    msg = dict(tool_calls=[dict(type="function", function=fn)])
    body = dict(choices=[dict(message=msg, finish_reason="tool_calls")])
    send = Mock(return_value=(200, json.dumps(body).encode()))
    monkeypatch.setattr("native_scope.post", send)
    assert verify_streamlit_page("offline-key")["status"] == "passed"
    send.assert_called_once()


def test_native_batch(monkeypatch):
    pending = iter(case for case in CASES if case[0][0] in "DCI")
    def post(body, key):
        label, question, expected = next(pending)
        assert json.loads(body)["messages"][-1]["content"] == question
        response = mock_reply(expected)
        for call in response.choices[0].message.tool_calls:
            call.type = "function"
        return 200, json.dumps(response, default=vars).encode()
    send = Mock(side_effect=post)
    monkeypatch.setattr("native_scope.post", send)
    events = []
    report = batch.evaluate("PRIVATE", events.append)
    assert report["passed"] == 20 and send.call_count == report["requests"] == 12
    assert sum("transport" in row for row in report["rows"]) == 12
    assert [r["id"] for r in report["rows"] if not r["called"]] == [
        "Y1", "Y2", "M1", "M2", "M3", "S1", "S2", "S3"]
    assert "PRIVATE" not in str(events) + str(report)


@pytest.mark.parametrize("status", [400, 307, 200])
def test_batch_stops(monkeypatch, status):
    send = Mock(return_value=(status, b"PRIVATE"))
    monkeypatch.setattr("native_scope.post", send)
    report = batch.evaluate("PRIVATE", lambda row: None)
    send.assert_called_once()
    assert report["stopped"] and report["rows"][2]["transport"]["http_status"] == status
    assert "PRIVATE" not in str(report)
