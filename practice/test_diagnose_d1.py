import json
from unittest.mock import Mock

import httpx
import pytest

import diagnose_d1 as d
from evaluate_web_scope import run, OpenAI


def response():
    fn = dict(name="compare_sales", arguments=json.dumps(dict(zip(d.agent.DATE_FIELDS, d.EXPECTED))))
    message = dict(tool_calls=[dict(type="function", function=fn)])
    return dict(choices=[dict(message=message, finish_reason="tool_calls")],
                usage=dict(prompt_tokens=5, completion_tokens=3, total_tokens=8))


def test_same_body_one_post(monkeypatch):
    bodies = []
    def capture(request):
        assert str(request.url) == "https://api.deepseek.com/chat/completions"
        bodies.append(request.content)
        return httpx.Response(400)
    with httpx.Client(transport=httpx.MockTransport(capture), trust_env=False) as http:
        client = OpenAI(api_key="offline", base_url="https://api.deepseek.com",
                        http_client=http, max_retries=0)
        run(client.chat.completions.create, True, gate=True)
    connection = Mock()
    monkeypatch.setattr("native_scope.HTTPSConnection", connection)
    conn = connection.return_value
    conn.getresponse.return_value.status = 200
    conn.getresponse.return_value.read.return_value = json.dumps(response()).encode()
    assert d.diagnose()["attempts"] == 0
    assert d.diagnose("bad\nkey")["attempts"] == 0
    connection.assert_not_called()
    result = d.diagnose("PRIVATE")
    connection.assert_called_once_with("api.deepseek.com", timeout=20)
    conn.request.assert_called_once()
    assert conn.request.call_args.args[:3] == ("POST", "/chat/completions", bodies[0])
    assert result["status"] == "passed" and result["total_tokens"] == 8
    assert "PRIVATE" not in str(result)


@pytest.mark.parametrize("status,raw,kind", [
    (400,b"", "empty"), (400,b"<html>PRIVATE", "html"),
    (400,b"invalid header PRIVATE", "text"), (400,b'{"error":"PRIVATE"}', "json"),
    (307,b"PRIVATE", "text"), (200,b"PRIVATE", "text")
])
def test_http_stop(monkeypatch, status, raw, kind):
    send = Mock(return_value=(status,raw))
    monkeypatch.setattr(d, "post", send)
    result = d.diagnose("PRIVATE")
    send.assert_called_once()
    assert result["status"] == "error" and result["response_kind"] == kind
    assert result["http_status"] == status and "PRIVATE" not in str(result)


@pytest.mark.parametrize("fault", ["timeout","length","usage","reverse","code","double","name","json"])
def test_failure_stage(monkeypatch, fault):
    obj = response()
    choice = obj["choices"][0]
    calls = choice["message"]["tool_calls"]
    fn = calls[0]["function"]
    if fault == "length":
        choice["finish_reason"] = "length"
    elif fault == "usage":
        obj["usage"]["total_tokens"] = 9
    elif fault == "reverse":
        fn["arguments"] = json.dumps(dict(zip(d.agent.DATE_FIELDS, d.EXPECTED[2:]+d.EXPECTED[:2])))
    elif fault == "code":
        fn["arguments"] = json.dumps(dict(json.loads(fn["arguments"]), detail_code=None))
    elif fault == "double":
        calls.append(calls[0])
    elif fault == "name":
        fn["name"] = "PRIVATE"
    elif fault == "json":
        fn["arguments"] = "PRIVATE"
    send = Mock(return_value=(200,json.dumps(obj).encode()))
    if fault == "timeout":
        send.side_effect = TimeoutError("PRIVATE")
    monkeypatch.setattr(d, "post", send)
    result = d.diagnose("PRIVATE")
    send.assert_called_once()
    assert "PRIVATE" not in str(result)
    assert result["status"] == ("error" if fault in ("timeout","length","usage") else "failed")
