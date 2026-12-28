from html import escape
import os
import re
import sys
from pathlib import Path

from error_codes import ERROR_CODES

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
            codes = "|".join(sorted(ERROR_CODES | {"unknown"}))
            http = rf"HTTP [1-5]\d{{2}} \((?:{codes})\)"
            name = r"[A-Za-z][A-Za-z0-9_]{0,63}"
            refusal = r"RefusalError \(category: [a-z][a-z0-9_]{0,63}\)"
            detail = rf"(?:{http}|{refusal}|{name})"
            match = re.fullmatch(rf"RuntimeError: All summaries failed\. (?:Claude ({detail}); GPT ({detail})|({detail}))", line)
            if match:
                detail = f"Claude {match[1]}, GPT {match[2]}" if match[1] else match[3]
                return f"모든 리포트 요약 실패: {detail}"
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
    unknown = ""
    run_detail = ""
    sent = False
    for step in failed:
        try:
            log = (directory / f"{step}.log").read_text(errors="replace")
        except OSError:
            log = ""
        detail = reason(log)
        if not detail:
            unknown = "오류 유형을 확인할 수 없어요." if log else "로그가 없어요."
        causes.append(STEPS[step] + (f" ({detail})" if detail else ""))
        if step == "run":
            run_detail = detail
            sent = "in send_messages" in log
    if "run" in failed:
        impact = "요약을 저장했어요. 일부는 이미 보냈을 수 있어요." if sent else "요약을 저장하거나 보냈는지 알 수 없어요."
        if run_detail == "수집한 리포트 0건" or run_detail.startswith("모든 리포트 요약 실패"):
            impact = "요약을 저장하거나 보내지 않았어요."
        impact += " 원격 저장소에 반영됐는지는 알 수 없어요." if "commit" in failed else " 커밋 단계는 끝났어요."
    elif "commit" in failed:
        impact = "요약을 저장했고 이미 보냈을 수 있어요. 원격 저장소에 반영됐는지는 알 수 없어요."
    else:
        impact = "요약 저장·발송·커밋을 시작하지 않았어요."
    logs = f"로그: {escape(url)}"
    if unknown:
        logs += f"\n마지막 오류: {unknown}"
    return (
        "<b>🙋 사람 확인 필요 · 증권사 리포트</b>\n"
        f"이유: {' · '.join(causes)}\n영향: {impact}\n"
        "할 일: 실패한 단계를 확인해 주세요.\n"
        f"<blockquote expandable>{logs}</blockquote>"
    )


if __name__ == "__main__":
    print(notice(sys.argv[1:], Path(os.environ["RUNNER_TEMP"]), os.environ["RUN_URL"]))
