import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import personal_claude
from naver_research import build_report_input
from personal_claude import ClaudeError, ClaudeExitError, ClaudeUnavailable, ask

ANSWER = "## 가짜회사\n\n### 핵심 요약\n- 본문"


@pytest.fixture
def cli(monkeypatch):
    state = SimpleNamespace(calls=[], result=(0, ANSWER, ""), error=None)

    def run(command, **options):
        state.calls.append(SimpleNamespace(command=command, files=os.listdir(options["cwd"]), **options))
        if state.error:
            raise state.error
        return subprocess.CompletedProcess(command, *state.result)

    monkeypatch.setattr(personal_claude.subprocess, "run", run)
    return state


def test_should_run_claude_without_tools_settings_or_session(cli):
    assert ask("claude-haiku-5-5", "고정 지시문", "리포트 본문") == ANSWER

    call = cli.calls[0]
    assert call.command == [
        "claude", "-p", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
        "--safe-mode", "--restricted", "--setting-sources", "",
        "--model", "claude-haiku-5-5", "--system-prompt", "고정 지시문",
    ]
    assert call.input == "리포트 본문"
    assert call.timeout == 150


def test_should_run_in_an_empty_temporary_folder_that_is_removed(cli):
    ask("m", "s", "u")

    call = cli.calls[0]
    assert call.files == []
    assert Path(call.cwd).resolve() != Path.cwd()
    assert not os.path.exists(call.cwd)


def test_should_pass_only_login_environment(cli, monkeypatch):
    for name in ("TAPLY_API_KEY", "ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN", "CLAUDE_CONFIG_DIR"):
        monkeypatch.setenv(name, "secret")
    allowed = {"HOME": "/home/me", "PATH": "/usr/bin", "LANG": "ko_KR.UTF-8", "USER": "me"}
    for name, value in allowed.items():
        monkeypatch.setenv(name, value)

    ask("m", "s", "u")

    assert cli.calls[0].env == allowed


def test_should_fill_in_user_when_schedule_does_not_set_it(cli, monkeypatch):
    monkeypatch.delenv("USER", raising=False)

    ask("m", "s", "u")

    assert cli.calls[0].env["USER"]


@pytest.mark.parametrize("mention", ["@/tmp/secret.txt", "@~/secret.txt", '@"/tmp/with space/secret.txt"'])
@pytest.mark.parametrize("field", ["title", "itemName", "brokerName", "opinionText", "pdf"])
def test_should_neutralize_file_mentions_in_every_external_field(cli, mention, field):
    text = f"앞 문장 {mention} 뒤 문장"
    item = {"itemName": "가짜회사", "title": "제목", "brokerName": "증권사"}
    report = build_report_input(item, text) if field == "pdf" else build_report_input({**item, field: text})
    assert mention in report

    ask("m", "고정 지시문", report)

    call = cli.calls[0]
    assert "@" not in call.input
    assert mention.replace("@", "＠") in call.input
    assert not any("secret.txt" in argument for argument in call.command)


def test_should_neutralize_file_mentions_in_insight_input(cli):
    ask("m", "s", "## A\n@/tmp/a\n\n---\n\n## B\n본문@~/b")

    assert cli.calls[0].input == "## A\n＠/tmp/a\n\n---\n\n## B\n본문＠~/b"


@pytest.mark.parametrize("result,error,kind,message", [
    ((1, "Not logged in · Please run /login", ""), None, ClaudeUnavailable, "로그인 필요"),
    ((1, "", "OAuth token expired"), None, ClaudeUnavailable, "로그인 필요"),
    ((1, "You've hit your session limit · resets 3pm", ""), None, ClaudeUnavailable, "사용 한도"),
    ((1, "Claude usage limit reached", ""), None, ClaudeUnavailable, "사용 한도"),
    ((2, "secret body", "secret key"), None, ClaudeExitError, "종료 상태 2"),
    ((0, " \n", ""), None, ClaudeError, "빈 응답"),
    ((0, "요약할 내용이 없습니다. /login", ""), None, ClaudeError, "응답 형식 오류"),
    (None, FileNotFoundError("secret"), ClaudeUnavailable, "CLI 없음"),
    (None, subprocess.TimeoutExpired("secret", 150, output="secret"), ClaudeError, "응답 시간 초과"),
    (None, PermissionError("secret"), ClaudeError, "실행 실패"),
    (None, UnicodeDecodeError("utf-8", b"secret", 0, 1, "secret"), ClaudeError, "실행 실패"),
])
def test_should_report_failure_kind_without_raw_output(cli, result, error, kind, message):
    cli.result, cli.error = result, error

    with pytest.raises(ClaudeError) as caught:
        ask("m", "s", "secret report")

    assert type(caught.value) is kind
    assert str(caught.value) == message


def test_should_accept_login_words_in_a_successful_answer(cli):
    cli.result = (0, ANSWER + "\n- 신작 /login 화면, usage limit 상향", "")

    assert ask("m", "s", "u").endswith("상향")
