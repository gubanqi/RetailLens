import pytest
import httpx
from openai import OpenAI

from evaluate_web_scope import CASES, mock_reply, run


@pytest.mark.parametrize("content,kind", [
    ("", "empty"), ("<html>400 Bad Request nginx PRIVATE</html>", "html"),
    ("invalid header PRIVATE", "text"), ('{"error":"invalid model PRIVATE"}', "json"),
])
def test_nonstandard_error_body(content, kind):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(400, text=content))) as http:
        client = OpenAI(api_key="offline", http_client=http, max_retries=0)
        report = run(client.chat.completions.create, True, gate=True)
    failure = report["rows"][2]
    assert report["requests"] == 1 and failure["response_kind"] == kind
    assert bool(failure["diagnostic_hints"]) == bool(content)
    assert "PRIVATE" not in str(report)


def test_live_gate_and_serialized_payload():
    def respond(request):
        import json
        body = json.loads(request.content)
        assert request.url.host == "api.deepseek.com"
        assert set(body) == {"model", "messages", "tools", "max_tokens", "thinking"}
        assert body["messages"][1] == {"role": "user", "content": CASES[2][1]}
        assert body["tools"][0]["function"]["name"] == "compare_sales"
        assert body["thinking"] == {"type": "disabled"}
        return httpx.Response(200, json={
            "choices": [{"finish_reason": "stop", "index": 0,
                         "message": {"role": "assistant", "content": "请提供日期"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}})
    with httpx.Client(transport=httpx.MockTransport(respond), trust_env=False) as http:
        client = OpenAI(api_key="offline", base_url="https://api.deepseek.com", http_client=http, max_retries=0)
        report = run(client.chat.completions.create, True, gate=True)
    assert report["requests"] == 1 and report["stopped"]
    assert report["rows"][2]["reason"] == "diagnostic_failed"
    assert report["rows"][3]["status"] == "skipped"
    targets = iter(e for label, _, e in CASES if label[0] in "DCI")
    report = run(lambda **kw: mock_reply(next(targets)), True, gate=True)
    assert report["requests"] == 12 and report["passed"] == 20


def test_bad_request_hints_without_raw_body():
    def respond(request):
        return httpx.Response(400, json={"error": {"message": "invalid tools schema PRIVATE",
                                                   "param": "tools", "code": "invalid_parameter"}})
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        client = OpenAI(api_key="offline", http_client=http, max_retries=0)
        report = run(client.chat.completions.create, True)
    failure = report["rows"][2]
    assert report["requests"] == 1 and failure["http_status"] == 400
    assert failure["field_hints"] == ["tools", "schema"]
    assert "PRIVATE" not in str(report)


def test_fixture_route_and_request_cap():
    offline = run(None)
    assert offline["passed"] == 20 and offline["requests"] == 0
    events = []
    def wrong(**kwargs):
        assert kwargs["messages"][-1]["content"] in {q for _, q, _ in CASES}
        return mock_reply("dates")
    report = run(wrong, True, events.append)
    assert report["requests"] == 12
    assert report["passed"] == 8
    assert [e["attempt"] for e in events if "attempt" in e] == list(range(1, 13))


@pytest.mark.parametrize("fault", ["usage", "length", "timeout"])
def test_stop_and_separate_unscored(fault):
    def send(**kwargs):
        if fault == "timeout":
            raise TimeoutError("sensitive placeholder")
        response = mock_reply("dates")
        if fault == "usage":
            response.usage = None
        else:
            response.choices[0].finish_reason = "length"
        return response
    report = run(send, True)
    assert report["requests"] == 1 and report["stopped"]
    assert report["scored"] == 2
    assert "sensitive placeholder" not in str(report)
    assert [r["status"] for r in report["rows"]] == ["passed"] * 2 + ["error"] + ["skipped"] * 17
