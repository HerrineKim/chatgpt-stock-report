from types import SimpleNamespace

import pytest

import llm


class FakeOpenAI:
    def __init__(self):
        self.calls = []
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(output_text="openai 요약")


def test_should_call_openai_summary_model_and_return_text():
    client = FakeOpenAI()

    text = llm.generate("openai", "summary", "시스템", "리포트", client=client)

    assert text == "openai 요약"
    assert client.calls[0]["model"] == "gpt-6-luna"
    assert client.calls[0]["instructions"] == "시스템"
    assert client.calls[0]["input"] == "리포트"


def test_should_use_larger_openai_model_for_insight():
    client = FakeOpenAI()

    llm.generate("openai", "insight", "시스템", "요약들", client=client)

    assert client.calls[0]["model"] == "gpt-6.2-sol"


def test_should_reject_unknown_provider():
    with pytest.raises(ValueError):
        llm.generate("gemini", "summary", "s", "u", client=object())


class FakeAnthropic:
    def __init__(self, stop_reason="end_turn"):
        self.calls = []
        self.stop_reason = stop_reason
        self.messages = SimpleNamespace(create=self._create("messages"))

    def _create(self, endpoint):
        def create(**kwargs):
            self.calls.append((endpoint, kwargs))
            content = [
                SimpleNamespace(type="thinking", thinking=""),
                SimpleNamespace(type="text", text="claude "),
                SimpleNamespace(type="text", text="요약"),
            ]
            return SimpleNamespace(content=content, stop_reason=self.stop_reason, stop_details=None)

        return create


def test_should_call_claude_summary_model_with_system_prompt():
    client = FakeAnthropic()

    text = llm.generate("claude", "summary", "시스템", "리포트", client=client)

    assert text == "claude 요약"
    endpoint, kwargs = client.calls[0]
    assert endpoint == "messages"
    assert kwargs["model"] == "claude-haiku-5-5"
    assert kwargs["system"] == "시스템"
    assert kwargs["messages"] == [{"role": "user", "content": "리포트"}]


def test_should_use_haiku_for_claude_insight_too():
    client = FakeAnthropic()

    llm.generate("claude", "insight", "시스템", "요약들", client=client)

    endpoint, kwargs = client.calls[0]
    assert endpoint == "messages"
    assert kwargs["model"] == "claude-haiku-5-5"


def test_should_raise_when_claude_refuses():
    with pytest.raises(RuntimeError):
        llm.generate("claude", "summary", "s", "u", client=FakeAnthropic(stop_reason="refusal"))


def test_should_read_gateway_api_key_from_taply_env():
    assert llm.API_KEY_ENV == "TAPLY_API_KEY"


def test_should_send_openai_calls_through_gateway():
    client = llm.default_client("openai", api_key="test-key")

    assert str(client.base_url).rstrip("/") == "https://api.songseungwoon.com/v1"
    assert client.api_key == "test-key"


def test_should_send_claude_calls_through_gateway():
    client = llm.default_client("claude", api_key="test-key")

    assert str(client.base_url).rstrip("/") == "https://api.songseungwoon.com"
    assert client.api_key == "test-key"


class ChallengedClient:
    """게이트웨이 앞 Cloudflare가 챌린지 페이지를 돌려주는 상황을 흉내 낸다."""

    def __init__(self, log):
        def create(**kwargs):
            log.append("gateway")
            error = RuntimeError("<title>Just a moment...</title>")
            error.response = SimpleNamespace(headers={"cf-mitigated": "challenge"})
            raise error

        self.messages = SimpleNamespace(create=create)


@pytest.fixture
def blocked_gateway(monkeypatch):
    log = []
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None: ChallengedClient(log))
    return log


def test_should_fall_back_to_direct_api_when_gateway_returns_cloudflare_challenge(monkeypatch, blocked_gateway):
    direct = FakeAnthropic()
    direct_keys = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "direct-key")
    monkeypatch.setattr(llm, "direct_client", lambda provider, api_key: direct_keys.append(api_key) or direct)

    text = llm.generate("claude", "summary", "시스템", "리포트", api_key="taply-key")

    assert text == "claude 요약"
    assert direct_keys == ["direct-key"]
    assert direct.calls[0][1]["model"] == "claude-haiku-5-5"


def test_should_skip_gateway_after_it_was_blocked_once(monkeypatch, blocked_gateway):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "direct-key")
    monkeypatch.setattr(llm, "direct_client", lambda provider, api_key: FakeAnthropic())

    llm.generate("claude", "summary", "s", "u", api_key="taply-key")
    llm.generate("claude", "summary", "s", "u", api_key="taply-key")

    assert blocked_gateway == ["gateway"]


def test_should_raise_gateway_error_when_no_direct_key_is_set(monkeypatch, blocked_gateway):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="Just a moment"):
        llm.generate("claude", "summary", "s", "u", api_key="taply-key")


def test_should_not_fall_back_on_ordinary_api_errors(monkeypatch):
    class FailingClient:
        messages = SimpleNamespace(create=lambda **kwargs: (_ for _ in ()).throw(RuntimeError("invalid model")))

    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "direct-key")
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None: FailingClient())

    with pytest.raises(RuntimeError, match="invalid model"):
        llm.generate("claude", "summary", "s", "u", api_key="taply-key")


def test_should_build_direct_clients_without_gateway_base_url():
    claude = llm.direct_client("claude", "direct-key")
    openai_client = llm.direct_client("openai", "direct-key")

    assert "songseungwoon" not in str(claude.base_url)
    assert "songseungwoon" not in str(openai_client.base_url)
    assert claude.api_key == "direct-key"


def test_should_use_provider_model_names_when_calling_openai_directly():
    assert llm.DIRECT_MODELS["openai"] == {"summary": "gpt-5-mini", "insight": "gpt-5"}


def test_should_switch_to_gateway_gpt_for_remaining_requests_after_claude_credit_exhaustion(monkeypatch):
    class CreditError(Exception):
        status_code = 402
        body = {"error": {"code": "all_credit_keys_exhausted"}}

    calls = []
    claude = FakeAnthropic()
    gpt = FakeOpenAI()

    def create(**kwargs):
        calls.append(kwargs)
        raise CreditError()

    claude.messages.create = create
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kwargs: claude if provider == "claude" else gpt)
    run = llm.Run()

    assert run.generate("claude", "summary", "s", "first", api_key="key") == "openai 요약"
    assert run.generate("claude", "insight", "s", "second", api_key="key") == "openai 요약"
    assert len(calls) == 1
    assert [call["model"] for call in gpt.calls] == ["gpt-6-luna", "gpt-6.2-sol"]


@pytest.mark.parametrize("status,body,expected", [
    (402, {"error": {"code": "all_credit_keys_exhausted"}}, True),
    (400, {"error": {"type": "invalid_request_error", "message": "Your credit balance is too low"}}, True),
    (402, {"error": {"code": "credit_exhausted"}}, False),
    (402, {"error": {"code": "budget_exhausted"}}, False),
    (402, {"error": {"code": "other"}}, False),
    (400, {"error": {"code": "credit_exhausted"}}, False),
    (400, {"error": {"type": "invalid_request_error", "message": "bad request"}}, False),
    (400, {"error": {"code": "client_not_supported_yet"}}, False),
    (401, {"error": {"code": "all_credit_keys_exhausted"}}, False),
    (403, {"error": {"code": "tier_not_allowed"}}, False),
    (500, {"error": {"type": "invalid_request_error", "message": "credit balance is too low"}}, True),
])
def test_credit_decision_matches_gateway(status, body, expected):
    assert llm.is_credit_exhausted(SimpleNamespace(status_code=status, body=body)) is expected


def test_both_failures_are_safe_and_only_one_gpt_attempt_is_made_for_credit_failure(monkeypatch, capsys):
    class Failure(Exception):
        def __init__(self, status, code):
            self.status_code = status
            self.body = {"error": {"code": code, "message": "secret-token raw response"}}
            super().__init__("secret-token raw response")

    calls = []
    def client(provider, api_key=None, **options):
        def fail(**kwargs):
            calls.append(provider)
            raise Failure(402, "all_credit_keys_exhausted")
        return SimpleNamespace(messages=SimpleNamespace(create=fail), responses=SimpleNamespace(create=fail))

    sleeps = []
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm, "default_client", client)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    run = llm.Run()
    for _ in range(3):
        with pytest.raises(RuntimeError) as caught:
            run.generate("claude", "summary", "s", "u", api_key="secret-token")
        assert str(caught.value) == "Claude HTTP 402 (all_credit_keys_exhausted); GPT HTTP 402 (all_credit_keys_exhausted)"
    assert calls == ["claude", "openai"]
    assert sleeps == []
    assert "secret-token" not in capsys.readouterr().out


@pytest.mark.parametrize("code", ["all_credit_keys_exhausted", "credit_exhausted"])
def test_gpt_credit_codes_do_not_wait_or_repeat(monkeypatch, code):
    class Error(Exception):
        status_code = 402
        body = {"error": {"code": code}}

    count = []
    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: (count.append(1), (_ for _ in ()).throw(Error()))))
    sleeps = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    with pytest.raises(Error):
        llm._openai("model", "s", "u", client, credit_fallback=True)
    assert count == [1]
    assert sleeps == []


def test_gpt_retry_log_redacts_error_message_and_untrusted_code(monkeypatch, capsys):
    class Error(Exception):
        status_code = 500
        body = {"error": {"code": "secret_token", "message": "secret-token"}}

    client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: (_ for _ in ()).throw(Error("secret-token"))))
    sleeps = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    with pytest.raises(Error):
        llm._openai("model", "s", "u", client)
    assert sleeps == [10, 15, 22.5]
    output = capsys.readouterr().out
    assert "secret" not in output
    assert "HTTP 500 (unknown)" in output


@pytest.mark.parametrize("status,body", [
    (402, {"error": {"code": "budget_exhausted"}}),
    (402, {"error": {"code": "credit_exhausted"}}),
    (402, {"error": {"code": "other"}}),
    (400, {"error": {"code": "client_not_supported_yet"}}),
    (400, {"error": {"type": "invalid_request_error", "message": "invalid"}}),
    (401, {"error": {"code": "authentication_error"}}),
    (403, {"error": {"code": "tier_not_allowed"}}),
])
def test_non_credit_errors_do_not_call_gpt_or_direct(monkeypatch, status, body):
    class Error(Exception):
        status_code = status
    error = Error("private response")
    error.body = body
    providers = []
    def client(provider, api_key=None, **options):
        providers.append(provider)
        return SimpleNamespace(messages=SimpleNamespace(create=lambda **kwargs: (_ for _ in ()).throw(error)))
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "direct-key")
    monkeypatch.setattr(llm, "default_client", client)
    monkeypatch.setattr(llm, "direct_client", lambda *args: pytest.fail("unexpected direct call"))
    with pytest.raises(Error):
        llm.Run().generate("claude", "summary", "s", "u")
    assert providers == ["claude"]


def test_claude_refusal_preserves_category():
    client = FakeAnthropic(stop_reason="refusal")
    client.messages.create = lambda **kw: SimpleNamespace(stop_reason="refusal", stop_details=SimpleNamespace(category="cyber"))
    with pytest.raises(llm.RefusalError) as caught:
        llm.generate("claude", "summary", "s", "u", client=client)
    assert llm.safe_error(caught.value) == "RefusalError (category: cyber)"


def test_safe_error_includes_class_and_sanitized_refusal_category():
    assert llm.safe_error(TimeoutError("secret")) == "TimeoutError"
    assert llm.safe_error(llm.RefusalError("cyber")) == "RefusalError (category: cyber)"
    assert llm.safe_error(llm.RefusalError("secret <tag>")) == "RefusalError (category: unknown)"


def test_openai_provider_does_not_fallback_to_claude(monkeypatch):
    class Error(Exception):
        status_code = 402
        body = {"error": {"code": "all_credit_keys_exhausted"}}

    providers = []
    def client(provider, api_key=None, **options):
        providers.append(provider)
        return SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: (_ for _ in ()).throw(Error())))
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm, "default_client", client)
    monkeypatch.setattr(llm.time, "sleep", lambda _: None)
    with pytest.raises(Error):
        llm.Run().generate("openai", "summary", "s", "u")
    assert providers == ["openai"]
