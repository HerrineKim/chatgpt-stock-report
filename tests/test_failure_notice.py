import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest


from failure_notice import notice


def test_only_safe_last_error_and_commit_status_reach_telegram(tmp_path):
    (tmp_path / "run.log").write_text(
        'RuntimeError: No reports found for yesterday\n  File "telegram_notify.py", line 5, in send_messages\n'
        'requests.exceptions.HTTPError: 403 Client Error: token private@example.org\n'
    )
    (tmp_path / "commit.log").write_text("fatal: unable to access private@example.org\n")
    text = notice(["run", "commit"], tmp_path, "https://run")
    assert text == (
        "⚠️ 주식 리포트 작업 실패\n원인: Run Scripts (HTTP 403) · Commits (원격 저장소 접근 실패)\n"
        "영향: 요약 저장 완료, 일부 발송 가능. 원격 반영 여부 미확인.\n다음: 사람 확인 필요: https://run"
    )


def test_missing_log_keeps_stage_and_link(tmp_path):
    text = notice(["setup"], tmp_path, "https://run")
    assert "원인: Set up Python\n영향: 요약 저장·발송·커밋을 시작하지 않았습니다." in text
    assert text.endswith("사람 확인 필요: https://run")


def test_empty_collection_did_not_send_or_save(tmp_path):
    (tmp_path / "run.log").write_text("RuntimeError: No reports found for 2026.12.19.\n")
    text = notice(["run"], tmp_path, "https://run")
    assert "수집한 리포트 0건" in text
    assert "요약을 저장하거나 발송하지 않았습니다." in text


def test_push_summary_preserves_rejection(tmp_path):
    (tmp_path / "commit.log").write_text(
        "To /tmp/r\n"
        " ! [rejected]        main -> main (non-fast-forward)\n"
        "error: failed to push some refs to '/tmp/r'\n"
        "hint: Updates were rejected because a pushed branch tip is behind its remote\n"
    )
    assert "Commits (원격 저장소가 푸시를 거부함)" in notice(["commit"], tmp_path, "https://run")


@pytest.mark.parametrize(("failure", "detail"), [
    ("All summaries failed", "모든 리포트 요약 실패"),
    ("No reports found for yesterday", "수집한 리포트 0건"),
])
def test_run_command_preserves_final_failure(tmp_path, failure, detail):
    workflow = Path(__file__).parents[1] / ".github/workflows/python-app.yml"
    command = next(line for line in workflow.read_text().splitlines()
                   if line.strip().endswith(" scrap_and_summary.py"))
    (tmp_path / "scrap_and_summary.py").write_text(
        "import traceback\n"
        "print('Error code: 401')\n"
        "try:\n"
        f"    raise RuntimeError({failure!r})\n"
        "except RuntimeError:\n"
        "    traceback.print_exc()\n"
        "    raise SystemExit(1)\n"
    )
    with (tmp_path / "run.log").open("w") as log:
        env = os.environ.copy()
        env.pop("PYTHONUNBUFFERED", None)
        # 워크플로 명령의 python이 이 테스트를 돌리는 인터프리터를 가리키도록 한다(venv를 활성화하지 않은 로컬 실행용).
        env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
        result = subprocess.run(
            shlex.split(command), cwd=tmp_path, env=env, stdout=log, stderr=subprocess.STDOUT
        )
    assert result.returncode == 1
    text = notice(["run"], tmp_path, "https://run")
    assert f"Run Scripts ({detail})" in text
    assert "요약을 저장하거나 발송하지 않았습니다." in text
