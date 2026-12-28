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
