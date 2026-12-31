"""One direct HTTPS request for web scope extraction, without redirects or retries."""
from http.client import HTTPException, HTTPSConnection
import json
from types import SimpleNamespace as NS


def encode(*, model, messages, tools, max_tokens, extra_body):
    payload = dict(model=model, messages=messages, max_tokens=max_tokens,
                   tools=tools, **extra_body)
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def post(body, key):
    conn = HTTPSConnection("api.deepseek.com", timeout=20)
    try:
        conn.request("POST", "/chat/completions", body, {
            "Content-Type": "application/json", "Authorization": "Bearer " + key})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def decode(status, raw, report):
    report.update(http_status=status, response_bytes=len(raw))
    text = raw.decode("utf-8", errors="replace").strip()
    try:
        obj = json.loads(text)
        kind = "json"
    except json.JSONDecodeError:
        kind = "empty" if not text else "html" if text.startswith("<") else "text"
    report["response_kind"] = kind
    if status != 200 or kind != "json":
        report["hints"] = [word for word in (
            "invalid", "unsupported", "model", "messages", "tools", "schema",
            "thinking", "max_tokens", "format", "json", "additionalproperties",
            "header", "authorization", "api key", "balance", "proxy", "nginx",
            "cloudflare", "bad request", "无效", "模型", "参数", "余额"
        ) if word in text.lower()]
        raise ValueError("response")
    return obj


class ScopeRequestError(Exception):
    pass


def scope_client(key, record=None):
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ScopeRequestError("key format")

    def create(**kwargs):
        info = {}
        try:
            status, raw = post(encode(**kwargs), key)
            obj = decode(status, raw, info)
            choice, = obj["choices"]
            msg = choice["message"]
            calls = []
            for call in msg.get("tool_calls") or []:
                if call["type"] != "function":
                    raise ValueError("tool type")
                fn = call["function"]
                if not isinstance(fn["arguments"], str):
                    raise ValueError("arguments")
                calls.append(NS(function=NS(name=fn["name"], arguments=fn["arguments"])))
            finish = choice["finish_reason"]
            if not isinstance(finish, str) or not isinstance(msg.get("content") or "", str):
                raise ValueError("message")
            message = NS(tool_calls=calls, content=msg.get("content"))
            usage = obj.get("usage") or {}
            return NS(choices=[NS(message=message, finish_reason=finish)],
                      usage=NS(**{k: usage.get(k) for k in
                                  ("prompt_tokens", "completion_tokens", "total_tokens")}))
        except (HTTPException, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            info["failure"] = type(exc).__name__
            raise ScopeRequestError("request failed") from None
        finally:
            if record:
                record(info)

    return NS(chat=NS(completions=NS(create=create)))
