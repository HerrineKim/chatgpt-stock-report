import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest

import llm
import personal_claude
import scrap_and_summary as app
from test_sdk_fallback import sdk_client

BUDGET = (402, "budget_exhausted")
CREDIT = (402, "all_credit_keys_exhausted")
CLAUDE = "claude-haiku-5-5"


def claude_ok(text):
    return {"id": "m", "type": "message", "role": "assistant", "model": CLAUDE, "stop_reason": "end_turn",
            "content": [{"type": "text", "text": text}], "usage": {"input_tokens": 1, "output_tokens": 1}}


def gpt_ok(text):
    return {"id": "r", "object": "response", "created_at": 0, "model": "test", "output": [
        {"type": "message", "id": "m", "role": "assistant", "status": "completed",
         "content": [{"type": "output_text", "text": text, "annotations": []}]}]}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(claude=["ok"], gpt=["ok"], personal=["ok"], calls=[], sleeps=[], prompts=[])

    def answer(route):
        state.calls.append(route)
        plan = getattr(state, route)
        return plan.pop(0) if len(plan) > 1 else plan[0]

    def handler(request):
        route = "claude" if request.url.path.endswith("/messages") else "gpt"
        step = answer(route)
        if step == "ok":
            return httpx2.Response(200, json=(claude_ok if route == "claude" else gpt_ok)("## 제목\n본문"))
        status, code = step
        return httpx2.Response(status, json={"error": {"code": code, "type": code, "message": "secret-body"}})

    def ask(model, system_prompt, user_prompt):
        state.prompts.append((model, system_prompt, user_prompt))
        step = answer("personal")
        if isinstance(step, Exception):
            raise step
        return "## 제목\n개인"

    clients = {name: sdk_client(name, handler) for name in ("claude", "openai")}
    monkeypatch.setattr(llm, "default_client", lambda provider, api_key=None, **kw: clients[provider])
    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm.time, "sleep", state.sleeps.append)
    monkeypatch.setattr(personal_claude, "ask", ask)
    return state


def reports(count):
    return [({"itemName": f"회사{i}"}, f"본문{i}") for i in range(count)]


def titles(summaries):
    return [summary.splitlines()[0] for summary in summaries]


def all_titles(count):
    return [f"## 회사{i}" for i in range(count)]


def test_budget_exhausted_on_claude_goes_straight_to_personal(world):
    world.claude = [BUDGET]
    run = llm.Run()

    summaries = app.summarize_reports(reports(5), "claude", "key", run)

    assert titles(summaries) == all_titles(5)
    assert world.calls == ["claude"] + ["personal"] * 5
    assert world.prompts[0] == (CLAUDE, app.load_prompt("prompt.txt"), "본문0")
    assert run.used_models == {"claude": {CLAUDE}}


def test_gpt_budget_exhausted_after_claude_credit_goes_to_personal(world):
    world.claude, world.gpt = [CREDIT], [BUDGET]

    summaries = app.summarize_reports(reports(5), "claude", "key", llm.Run())

    assert titles(summaries) == all_titles(5)
    assert world.calls == ["claude", "gpt"] + ["personal"] * 5
    assert world.sleeps == []


@pytest.mark.parametrize("error", [(402, "credit_exhausted"), CREDIT, (401, "invalid_api_key"), (403, "tier_not_allowed")])
def test_blocked_gpt_after_claude_credit_goes_to_personal(world, error):
    world.claude, world.gpt = [CREDIT], [error]

    assert len(app.summarize_reports(reports(3), "claude", "key", llm.Run())) == 3
    assert world.calls == ["claude", "gpt"] + ["personal"] * 3


def test_claude_budget_running_out_mid_run_keeps_finished_summaries(world):
    world.claude = ["ok", "ok", BUDGET]
    run = llm.Run()

    summaries = app.summarize_reports(reports(5), "claude", "key", run)
    app.generate_insight(summaries, "claude", "key", run)

    assert titles(summaries) == all_titles(5)
    assert world.calls == ["claude"] * 3 + ["personal"] * 4
    assert [prompt for _, _, prompt in world.prompts[:3]] == ["본문2", "본문3", "본문4"]


def test_gpt_budget_running_out_mid_run_reports_both_models(world):
    world.claude, world.gpt = ["ok", CREDIT], ["ok", BUDGET]
    run = llm.Run()

    summaries = app.summarize_reports(reports(5), "claude", "key", run)

    assert titles(summaries) == all_titles(5)
    assert world.calls == ["claude", "claude", "gpt", "gpt"] + ["personal"] * 3
    header = app.build_report_markdown("day", "claude", "", summaries, run.used_models).splitlines()[2]
    assert header == "> 요약: Claude (claude-haiku-5-5), ChatGPT (gpt-6-luna)"


def test_header_names_personal_claude_when_only_gpt_answered_before(world):
    world.claude, world.gpt = [CREDIT], ["ok", BUDGET]
    run = llm.Run()

    app.summarize_reports(reports(2), "claude", "key", run)

    assert run.used_models == {"openai": {"gpt-6-luna"}, "claude": {CLAUDE}}


def test_budget_status_403_is_treated_like_gateway(world):
    world.claude = [(403, "budget_exhausted")]

    assert len(app.summarize_reports(reports(2), "claude", "key", llm.Run())) == 2
    assert world.calls == ["claude", "personal", "personal"]


def test_openai_provider_budget_exhausted_goes_to_personal_without_waiting(world):
    world.gpt = [BUDGET]

    assert len(app.summarize_reports(reports(2), "openai", "key", llm.Run())) == 2
    assert world.calls == ["gpt", "personal", "personal"]
    assert world.sleeps == []


def test_gpt_server_errors_keep_retry_schedule_until_third_failure_then_personal(world):
    world.claude, world.gpt = [CREDIT], [(500, "server_error")]

    summaries = app.summarize_reports(reports(5), "claude", "key", llm.Run())

    assert titles(summaries) == ["## 회사2", "## 회사3", "## 회사4"]
    assert world.calls == ["claude"] + ["gpt"] * 12 + ["personal"] * 3
    assert world.sleeps == [10, 15, 22.5] * 3


@pytest.mark.parametrize("claude,gpt,routes", [
    (BUDGET, "ok", "Claude HTTP 402 (budget_exhausted)"),
    (CREDIT, BUDGET, "Claude HTTP 402 (all_credit_keys_exhausted); GPT HTTP 402 (budget_exhausted)"),
])
@pytest.mark.parametrize("status", ["사용 한도", "로그인 필요", "CLI 없음"])
def test_unavailable_personal_claude_stops_at_once_with_every_route(world, claude, gpt, routes, status):
    world.claude, world.gpt = [claude], [gpt]
    world.personal = [personal_claude.ClaudeUnavailable(status)]

    with pytest.raises(RuntimeError) as caught:
        app.summarize_reports(reports(5), "claude", "key", llm.Run())

    assert str(caught.value) == f"All summaries failed. {routes}; 개인 Claude {status}"
    assert world.calls.count("personal") == 1


def test_partial_run_is_not_written_or_sent_when_personal_claude_is_unavailable(world, monkeypatch, tmp_path):
    world.claude = ["ok", BUDGET]
    world.personal = ["ok", personal_claude.ClaudeUnavailable("사용 한도")]
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app, "collect_reports", lambda day: reports(4))
    monkeypatch.setattr(app.telegram_notify, "send_messages", lambda *args: pytest.fail("must not send"))
    args = SimpleNamespace(date="2026-12-31", provider="claude", api_key="key", telegram_token="t",
                           telegram_chat_id="c", github_repo="o/r")

    with pytest.raises(RuntimeError) as caught:
        app.main(args)

    assert str(caught.value) == "Summaries incomplete. Claude HTTP 402 (budget_exhausted); 개인 Claude 사용 한도"
    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []


def test_personal_error_is_retried_once_for_the_same_report(world):
    world.claude = [BUDGET]
    world.personal = [personal_claude.ClaudeError("응답 형식 오류"), "ok"]

    assert titles(app.summarize_reports(reports(2), "claude", "key", llm.Run())) == all_titles(2)
    assert [prompt for _, _, prompt in world.prompts] == ["본문0", "본문0", "본문1"]


def test_single_report_failure_on_personal_claude_keeps_the_rest(world):
    world.claude = [BUDGET]
    world.personal = ["ok", personal_claude.ClaudeError("빈 응답"), personal_claude.ClaudeError("빈 응답"), "ok"]

    assert titles(app.summarize_reports(reports(4), "claude", "key", llm.Run())) == ["## 회사0", "## 회사2", "## 회사3"]


def test_three_failed_reports_in_a_row_stop_calling_personal_claude(world):
    world.claude = [BUDGET]
    world.personal = [personal_claude.ClaudeError("종료 상태 2")]

    with pytest.raises(RuntimeError) as caught:
        app.summarize_reports(reports(9), "claude", "key", llm.Run())

    assert str(caught.value) == "All summaries failed. Claude HTTP 402 (budget_exhausted); 개인 Claude 종료 상태 2"
    assert world.calls.count("personal") == 6


def test_success_resets_personal_failure_count(world):
    failed = [personal_claude.ClaudeError("빈 응답")] * 4
    world.claude = [BUDGET]
    world.personal = [*failed, "ok", *failed, "ok"]

    assert len(app.summarize_reports(reports(6), "claude", "key", llm.Run())) == 2


@pytest.mark.parametrize("status", ["사용 한도", "로그인 필요"])
def test_insight_failure_on_personal_claude_keeps_existing_policy(world, status):
    world.claude = ["ok", "ok", BUDGET]
    world.personal = [personal_claude.ClaudeUnavailable(status)]
    run = llm.Run()
    summaries = app.summarize_reports(reports(2), "claude", "key", run)

    assert app.generate_insight(summaries, "claude", "key", run) == ""


def test_uncaught_failure_ends_with_reason_and_hides_response_body():
    script = """
import sys
sys.path[:0] = ['tests']
import httpx2, llm, personal_claude, scrap_and_summary as app
from test_sdk_fallback import sdk_client
def ask(*args):
    raise personal_claude.ClaudeUnavailable('로그인 필요')
personal_claude.ask = ask
client = sdk_client('claude', lambda request: httpx2.Response(402, json={'error': {'code': 'budget_exhausted', 'message': 'secret-body'}}))
llm.default_client = lambda *args, **kwargs: client
app.summarize_reports([({'itemName': 'A'}, 'secret-report')], 'claude', 'secret-key', llm.Run())
"""
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(app.__file__).parent, capture_output=True, text=True,
                            env={"PATH": "/usr/bin:/bin", "PYTHONUTF8": "1"})

    assert result.returncode == 1
    assert result.stderr.splitlines()[-1] == (
        "RuntimeError: All summaries failed. Claude HTTP 402 (budget_exhausted); 개인 Claude 로그인 필요")
    assert "secret" not in result.stdout + result.stderr
