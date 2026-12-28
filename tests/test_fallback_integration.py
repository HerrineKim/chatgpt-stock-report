from types import SimpleNamespace

import pytest

import llm
import scrap_and_summary as app


def test_main_passes_successful_models_to_report_and_telegram(monkeypatch, tmp_path):
    class Run:
        def __init__(self):
            self.used_models = {}

        def generate(self, provider, task, *args, **kwargs):
            self.used_models.setdefault("openai", set()).add(llm.MODELS["openai"][task])
            return "## Company" if task == "summary" else "Insight"

    captured = {}
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app.llm, "Run", Run)
    monkeypatch.setattr(app, "collect_reports", lambda day: [({"itemName": "Company"}, "body")])
    monkeypatch.setattr(app, "write_outputs", lambda today, folder, markdown: captured.update(markdown=markdown))
    monkeypatch.setattr(app.telegram_notify, "build_messages", lambda *args, **kwargs: captured.update(label=kwargs["ai_label"]) or [])
    monkeypatch.setattr(app.telegram_notify, "send_messages", lambda *args: None)
    app.main(SimpleNamespace(date="2026-12-28", provider="claude", api_key="key", telegram_token="t", telegram_chat_id="c", github_repo="o/r"))
    assert "> 요약: ChatGPT (gpt-6-luna, gpt-6.2-sol)" in captured["markdown"]
    assert captured["label"] == "ChatGPT"


def test_fallback_client_disables_sdk_retries(monkeypatch):
    class Credit(Exception):
        status_code = 402
        body = {"error": {"code": "all_credit_keys_exhausted"}}

    options = []
    def client(provider, api_key=None, **kwargs):
        options.append((provider, kwargs))
        if provider == "claude":
            return SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(Credit())))
        return SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: SimpleNamespace(output_text="ok")))
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm, "default_client", client)
    assert llm.Run().generate("claude", "summary", "s", "u") == "ok"
    assert options[-1] == ("openai", {"max_retries": 0})


def test_direct_model_recorded_after_gateway_block(monkeypatch):
    monkeypatch.setattr(llm, "_gateway_blocked", True)
    monkeypatch.setenv("OPEN_API_KEY", "test")
    monkeypatch.setattr(llm, "direct_client", lambda *args: SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: SimpleNamespace(output_text="ok"))))
    run = llm.Run()
    assert run.generate("openai", "summary", "s", "u") == "ok"
    assert run.used_models == {"openai": {"gpt-5-mini"}}


def test_direct_credit_error_does_not_switch_to_gateway_gpt(monkeypatch):
    class Credit(Exception):
        status_code = 402
        body = {"error": {"code": "all_credit_keys_exhausted"}}

    monkeypatch.setattr(llm, "_gateway_blocked", True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "direct_client", lambda *args: SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(Credit()))))
    monkeypatch.setattr(llm, "default_client", lambda *args, **kwargs: pytest.fail("gateway GPT must not be called"))
    with pytest.raises(Credit):
        llm.Run().generate("claude", "summary", "s", "u")


@pytest.mark.parametrize("task", ["summary", "insight"])
def test_failure_logs_do_not_expose_exception_body(task, capsys):
    class Run:
        def generate(self, *args, **kwargs):
            raise RuntimeError("secret-token raw response")

    if task == "summary":
        with pytest.raises(RuntimeError) as caught:
            app.summarize_reports([({"itemName": "A"}, "body")], "claude", "key", Run())
        assert "secret-token" not in str(caught.value)
    else:
        assert app.generate_insight(["summary"], "claude", "key", Run()) == ""
    assert "secret-token" not in capsys.readouterr().out
