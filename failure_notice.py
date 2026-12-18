import os
import re
import sys
from pathlib import Path

STEPS = {
    "checkout": "Checkout",
    "setup": "Set up Python",
    "install": "Install dependencies",
    "test": "Test",
    "run": "Run Scripts",
    "commit": "Commits",
}


def reason(log):
    for line in reversed(log.splitlines()):
        if line.startswith("RuntimeError: No reports found for "):
            return "수집한 리포트 0건"
        if line.startswith("RuntimeError: All summaries failed"):
            return "모든 리포트 요약 실패"
        if line.startswith("fatal: unable to access"):
            return "원격 저장소 접근 실패"
        if "[rejected]" in line:
            return "원격 저장소가 푸시를 거부함"
        if line.startswith("ERROR: No matching distribution"):
            return "설치 가능한 패키지 버전 없음"
        if re.match(r"=+ \d+ failed|\d+ failed|FAILED ", line):
            return "테스트 실패"
        if match := re.search(r"(?:HTTPError: |Error code: |HTTP )([45]\d\d)\b", line):
            return f"HTTP {match[1]}"
        if match := re.search(r"\b(ConnectionError|ReadTimeout|TimeoutError|ValueError|ModuleNotFoundError|PermissionError):", line):
            return match[1]
        if line.startswith("error: failed to push some refs"):
            continue
        if re.match(r"^(?:fatal|error|ERROR|[\w.]+(?:Error|Exception)):", line):
            break
    return ""


def notice(failed, directory, url):
    causes = []
    run_detail = ""
    sent = False
    for step in failed:
        try:
            log = (directory / f"{step}.log").read_text(errors="replace")
        except OSError:
            log = ""
        detail = reason(log)
        causes.append(STEPS[step] + (f" ({detail})" if detail else ""))
        if step == "run":
            run_detail = detail
            sent = "in send_messages" in log
    if "run" in failed:
        impact = "요약 저장 완료, 일부 발송 가능." if sent else "요약 저장·발송 여부 미확인."
        if run_detail in ("수집한 리포트 0건", "모든 리포트 요약 실패"):
            impact = "요약을 저장하거나 발송하지 않았습니다."
        impact += " 원격 반영 여부 미확인." if "commit" in failed else " 커밋 단계 완료."
    elif "commit" in failed:
        impact = "요약 저장 완료, 이미 발송했을 수 있습니다. 원격 반영 여부 미확인."
    else:
        impact = "요약 저장·발송·커밋을 시작하지 않았습니다."
    return f"⚠️ 주식 리포트 작업 실패\n원인: {' · '.join(causes)}\n영향: {impact}\n다음: 사람 확인 필요: {url}"


if __name__ == "__main__":
    print(notice(sys.argv[1:], Path(os.environ["RUNNER_TEMP"]), os.environ["RUN_URL"]))
