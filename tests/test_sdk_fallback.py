import json

import anthropic
import httpx2
import openai
import pytest

import llm
import scrap_and_summary as app
from failure_notice import reason


CREDIT = {"type": "invalid_request_error", "message": "credit balance is too low"}


def sdk_client(provider, handler, retries=0):
    transport = httpx2.MockTransport(handler)
    http_client = httpx2.Client(transport=transport)
    cls = anthropic.Anthropic if provider == "claude" else openai.OpenAI
    return cls(api_key="test-key", base_url="https://example.test/v1", http_client=http_client, max_retries=retries)


def sdk_error(provider, status, error, encoding):
    body = {"error": error}
    text = json.dumps(body)
    if encoding == "event":
        text = "event: error\ndata: " + text + "\n\n"
    client = sdk_client(provider, lambda request: httpx2.Response(status, text=text, headers={"content-type": "application/json" if encoding == "json" else "text/event-stream"}))
    with pytest.raises(Exception) as caught:
        llm._call(provider, "test-model", "s", "u", client)
    return caught.value


@pytest.mark.parametrize("provider", ["claude", "openai"])
@pytest.mark.parametrize("encoding", ["json", "event"])
@pytest.mark.parametrize("status,error,expected", [
    (402, {"code": "all_credit_keys_exhausted"}, True),
    (400, CREDIT, True),
    (500, CREDIT, True),
    (400, {"type": "invalid_request_error", "message": "bad request"}, False),
    (402, {"code": "budget_exhausted"}, False),
])
def test_sdk_error_body_credit_decisions(provider, encoding, status, error, expected, monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    exc = sdk_error(provider, status, error, encoding)
    assert llm.is_credit_exhausted(exc) is expected


@pytest.mark.parametrize("provider,status,code", [
    ("openai", 401, "invalid_api_key"),
    ("openai", 404, "model_not_found"),
    ("openai", 429, "rate_limit_exceeded"),
    ("openai", 500, "server_error"),
    ("openai", 400, "context_length_exceeded"),
    ("claude", 413, "request_too_large"),
    ("claude", 402, "billing_error"),
    ("claude", 504, "timeout_error"),
])
def test_sdk_error_code_is_shown_in_failure_notice(provider, status, code, monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    error = sdk_error(provider, status, {"type": "invalid_request_error", "code": code, "message": "secret"}, "json")
    detail = f"HTTP {status} ({code})"
    assert llm.safe_error(error) == detail
    assert reason(f"RuntimeError: All summaries failed. {detail}") == f"모든 리포트 요약 실패: {detail}"


@pytest.mark.parametrize("status,code", [(402, "budget_exhausted"), (401, "authentication_error"), (403, "permission_error"), (429, "insufficient_quota")])
def test_permanent_gpt_sdk_error_is_called_once_for_fourteen_reports(monkeypatch, status, code):
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        return httpx2.Response(status, json={"error": {"code": code, "message": "secret"}})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    reports = [({"itemName": str(i)}, "body") for i in range(14)]
    with pytest.raises(RuntimeError):
        app.summarize_reports(reports, "claude", "key", llm.Run())
    assert sum(path.endswith("/responses") for path in calls) == 1
    assert sleeps == []


@pytest.mark.parametrize("failure", ["500", "timeout", "connection"])
def test_gpt_transient_failures_stop_after_three_requests(monkeypatch, failure):
    calls = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        if failure == "timeout":
            raise httpx2.ReadTimeout("secret", request=request)
        if failure == "connection":
            raise httpx2.ConnectError("secret", request=request)
        return httpx2.Response(500, json={"error": {"type": "api_error"}})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    sleeps = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    run = llm.Run()
    for _ in range(14):
        with pytest.raises(RuntimeError):
            run.generate("claude", "summary", "s", "u")
    expected = 3 if failure == "timeout" else 12
    assert sum(path.endswith("/responses") for path in calls) == expected
    expected_sleeps = {"500": [10, 15, 22.5] * 3, "connection": [1, 2, 4] * 3, "timeout": []}
    assert sleeps == expected_sleeps[failure]
    if failure == "500":
        assert sum(sleeps) == 142.5


@pytest.mark.parametrize("status", [400, 402])
def test_anthropic_sdk_default_does_not_retry_client_errors(status, monkeypatch):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx2.Response(status, json={"error": {"type": "invalid_request_error"}})
    client = sdk_client("claude", handler, retries=2)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    with pytest.raises(anthropic.APIStatusError):
        llm._claude("test", "s", "u", client)
    assert len(calls) == 1


@pytest.mark.parametrize("status", [400, 408, 409, 429, 500])
def test_gpt_fallback_retries_only_transient_http_statuses(status, monkeypatch):
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request)
        return httpx2.Response(status, json={"error": {"type": "api_error"}})
    client = sdk_client("openai", handler)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    with pytest.raises(openai.APIStatusError):
        llm._openai("test", "s", "u", client, credit_fallback=True)
    assert len(calls) == (1 if status == 400 else 4)
    assert sleeps == ([] if status == 400 else [10, 15, 22.5])


def test_gpt_bad_request_does_not_block_following_request(monkeypatch):
    calls = []
    def handler(request):
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        calls.append(request)
        return httpx2.Response(400, json={"error": {"type": "invalid_request_error", "message": "bad request"}})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    run = llm.Run()
    for _ in range(2):
        with pytest.raises(llm.SafeFailure):
            run.generate("claude", "summary", "s", "u")
    assert len(calls) == 2


@pytest.mark.parametrize("encoding", ["json", "event"])
def test_gpt_credit_message_is_remembered(monkeypatch, encoding):
    calls = []
    def handler(request):
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        calls.append(request)
        body = json.dumps({"error": CREDIT})
        if encoding == "event":
            body = "event: error\ndata: " + body + "\n\n"
        return httpx2.Response(400, text=body, headers={"content-type": "application/json" if encoding == "json" else "text/event-stream"})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    run = llm.Run()
    for _ in range(2):
        with pytest.raises(llm.SafeFailure):
            run.generate("claude", "summary", "s", "u")
    assert len(calls) == 1


def test_openai_provider_connection_error_does_not_retry(monkeypatch):
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request)
        raise httpx2.ConnectError("secret", request=request)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    with pytest.raises(openai.APIConnectionError):
        llm._openai("test", "s", "u", sdk_client("openai", handler))
    assert len(calls) == 1
    assert sleeps == []


def test_openai_provider_keeps_original_retry_schedule(monkeypatch):
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request)
        return httpx2.Response(402, json={"error": {"code": "credit_exhausted"}})
    client = sdk_client("openai", handler)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    with pytest.raises(openai.APIStatusError):
        llm._openai("test", "s", "u", client)
    assert len(calls) == 4
    assert sleeps == [10, 15, 22.5]


def test_claude_sse_credit_switches_to_gpt(monkeypatch):
    calls = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, text='event: error\ndata: {"error":{"code":"all_credit_keys_exhausted"}}\n\n', headers={"content-type": "text/event-stream"})
        return httpx2.Response(200, json={"id": "resp", "object": "response", "created_at": 0, "model": "test", "output": [{"type": "message", "id": "m", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "ok", "annotations": []}]}]})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    run = llm.Run()
    assert run.generate("claude", "summary", "s", "u") == "ok"
    assert run.generate("claude", "summary", "s", "u") == "ok"
    assert sum(path.endswith("/messages") for path in calls) == 1
    assert sum(path.endswith("/responses") for path in calls) == 2


def test_gpt_fallback_connection_recovers_after_short_retry(monkeypatch):
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx2.ConnectError("secret", request=request)
        return httpx2.Response(200, json={"id": "resp", "object": "response", "created_at": 0, "model": "test", "output": [{"type": "message", "id": "m", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "ok", "annotations": []}]}]})
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    try:
        result = llm._openai("test", "s", "u", sdk_client("openai", handler), credit_fallback=True)
    except openai.APIConnectionError:
        result = None
    assert len(calls) == 2
    assert sleeps == [1]
    assert result == "ok"


def test_success_resets_consecutive_transient_failures(monkeypatch):
    calls = []
    def handler(request):
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        calls.append(request)
        if len(calls) == 9:
            return httpx2.Response(200, json={"id": "resp", "object": "response", "created_at": 0, "model": "test", "output": [{"type": "message", "id": "m", "role": "assistant", "status": "completed", "content": [{"type": "output_text", "text": "ok", "annotations": []}]}]})
        return httpx2.Response(500, json={"error": {"type": "api_error"}})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    run = llm.Run()
    for _ in range(2):
        with pytest.raises(llm.SafeFailure):
            run.generate("claude", "summary", "s", "u")
    assert run.generate("claude", "summary", "s", "u") == "ok"
    for _ in range(3):
        with pytest.raises(llm.SafeFailure):
            run.generate("claude", "summary", "s", "u")
    assert len(calls) == 21


def test_nontransient_error_resets_consecutive_transient_failures(monkeypatch):
    calls = []
    statuses = iter([500] * 4 + [500] * 4 + [400] + [500] * 4 + [400])
    def handler(request):
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        calls.append(request)
        return httpx2.Response(next(statuses), json={"error": {"type": "api_error"}})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    run = llm.Run()
    for _ in range(5):
        with pytest.raises(llm.SafeFailure):
            run.generate("claude", "summary", "s", "u")
    assert len(calls) == 14


@pytest.mark.parametrize("status", [403, 503])
def test_gpt_challenge_is_remembered_without_direct_fallback(monkeypatch, status):
    calls = []
    sleeps = []
    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/messages"):
            return httpx2.Response(402, json={"error": {"code": "all_credit_keys_exhausted"}})
        return httpx2.Response(status, text="secret challenge", headers={"cf-mitigated": "challenge"})
    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setenv("OPEN_API_KEY", "secret")
    monkeypatch.setattr(llm, "direct_client", lambda *args: pytest.fail("direct fallback is not allowed"))
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    run = llm.Run()
    for _ in range(3):
        with pytest.raises(llm.SafeFailure):
            run.generate("claude", "summary", "s", "u")
    assert sum(path.endswith("/responses") for path in calls) == 1
    assert sleeps == []
