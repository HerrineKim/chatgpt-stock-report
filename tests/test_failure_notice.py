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
