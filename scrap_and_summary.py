import argparse
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests
from tqdm import tqdm
import fitz  # PyMuPDF

import llm
import naver_research
import report_index
import telegram_notify

KST = timezone(timedelta(hours=9))
AI_LABELS = {"openai": "ChatGPT", "claude": "Claude"}
# 워크플로 cron이 도는 시각(KST 13:00). GitHub 예약 실행은 몇 시간에서 하루 가까이 늦게 뜨기도 해서
# (12/1 실행이 12/2 07:17 KST에 떠서 아직 리포트가 없는 12/2를 찾다가 실패했다)
# 실행 시각이 아니라 "가장 최근에 지난 예약 시각"의 날짜를 대상 날짜로 삼는다.
SCHEDULE_HOUR_KST = 13


def target_date(now_kst, date_arg=""):
    """요약할 날짜. --date가 있으면 그 날, 없으면 now_kst 이전 가장 최근 13:00 KST의 날짜."""
    if date_arg:
        return datetime.strptime(date_arg, "%Y-%m-%d").replace(tzinfo=KST)
    return now_kst - timedelta(hours=SCHEDULE_HOUR_KST)


def extract_text_from_pdf(pdf_url, session=requests):
    """PDF를 내려받아 본문 텍스트를 돌려준다. 실패하면 None."""
    try:
        response = session.get(pdf_url, headers=naver_research.HEADERS, timeout=30)
        response.raise_for_status()
        with fitz.open(stream=response.content, filetype="pdf") as doc:
            return "".join(page.get_text() for page in doc)
    except Exception as e:
        print(f"PDF extraction failed: {e}")
        return None


def extract_company_name(summary_text):
    """'## [회사명]' 제목에서 회사명을 꺼낸다. 없으면 'Unknown'."""
    match = re.search(r"##\s*\[?([^\]]+?)\]?(?:\s*\n|$)", summary_text)
    if match:
        return match.group(1).strip()

    match = re.search(r"##\s+(.+?)(?:\s*\n|$)", summary_text)
    if match:
        return match.group(1).strip()

    return "Unknown"


def normalize_heading(summary):
    """첫 ## 제목을 '## 회사명'으로 맞춘다. 대괄호와 종목코드 괄호('(112610)')는 뗀다."""
    def clean(match):
        name = re.sub(r"\s*\([^)]*\d{6}[^)]*\)", "", match.group(1)).strip()
        return f"## {name}"

    return re.sub(r"^##\s*\[?(.+?)\]?[ \t]*$", clean, summary, count=1, flags=re.M)


def set_company_heading(summary, company):
    """첫 ## 제목을 API가 준 종목명으로 바꾼다. 종목명이 없으면 LLM 제목을 그대로 둔다.

    LLM은 제목에 영문이 섞인 종목코드('(0013V0)')나 증권사·설명을 붙이기도 해서,
    제목에서 회사명을 뽑으면 같은 종목이 서로 다른 회사로 갈려 (1), (2) 번호가 빠진다.
    """
    if not company:
        return summary
    return re.sub(r"^##(?!#).*$", lambda _: f"## {company}", summary, count=1, flags=re.M)


def process_and_sort_summaries(summaries):
    """제목을 정리하고 회사명순으로 정렬한다. 같은 회사가 여러 건이면 제목에 (1), (2)… 번호를 붙인다."""
    items = sorted(
        ((extract_company_name(summary), summary) for summary in map(normalize_heading, summaries)),
        key=lambda item: item[0],
    )
    totals = Counter(company for company, _ in items)
    seen = Counter()

    processed = []
    for company, content in items:
        seen[company] += 1
        if totals[company] > 1:
            content = re.sub(
                r"(##\s*\[?)(" + re.escape(company) + r")(\]?)",
                rf"\1\2 ({seen[company]})\3",
                content,
                count=1,
            )
        processed.append(content)
    return processed


def collect_reports(day):
    """day(YYYY-MM-DD)의 종목 리포트를 모아 (메타데이터, LLM 입력 본문) 목록으로 돌려준다."""
    items = naver_research.fetch_company_reports(day)
    print(f"Found {len(items)} reports for {day}")

    reports = []
    for item in tqdm(items):
        pdf_text = None
        try:
            pdf_url = naver_research.fetch_attach_url(item["nid"])
            if pdf_url:
                pdf_text = extract_text_from_pdf(pdf_url)
        except requests.RequestException as e:
            print(f"✗ Failed to fetch detail {item['nid']}: {e}")
        reports.append((item, naver_research.build_report_input(item, pdf_text)))
    return reports


def load_prompt(filename):
    with open(os.path.join(os.path.dirname(__file__), filename), encoding="utf-8") as f:
        return f.read()


def summarize_reports(reports, provider, api_key):
    """리포트마다 요약을 만든다. 일부 실패는 건너뛰지만 전부 실패하면 예외를 낸다."""
    prompt = load_prompt("prompt.txt")
    summaries = []
    for item, report in tqdm(reports):
        try:
            summary = llm.generate(provider, "summary", prompt, report, api_key=api_key)
            summaries.append(set_company_heading(summary, item.get("itemName")))
        except Exception as e:
            print(f"✗ Summary failed for {item.get('itemName')}: {e}")

    if reports and not summaries:
        raise RuntimeError(f"All summaries failed. Check the {provider} API key and model access.")
    return summaries


def generate_insight(summaries, provider, api_key):
    """전체 요약을 바탕으로 시장 인사이트를 만든다. 실패하면 빈 문자열."""
    if not summaries:
        return ""
    try:
        return llm.generate(
            provider, "insight", load_prompt("insight_prompt.txt"), "\n\n---\n\n".join(summaries), api_key=api_key
        )
    except Exception as e:
        print(f"Failed to generate market insight: {e}")
        return ""


def build_report_markdown(today, provider, insight, summaries):
    """일일 리포트 README: 제목, 요약 모델, (있으면) 시장 인사이트, 종목별 요약."""
    models = ", ".join(dict.fromkeys(llm.MODELS[provider].values()))
    sections = [f"# {today} stock report", f"> 요약: {AI_LABELS[provider]} ({models})"]
    if insight:
        sections += [insight, "---\n\n## 📋 개별 종목 리포트"]
    sections += summaries
    return "\n\n".join(sections)


def write_outputs(today, folder_path, report_markdown):
    with open(os.path.join(folder_path, "README.md"), "w") as file:
        file.write(report_markdown)

    # 루트 README는 프로젝트 소개라서 최신 리포트 링크 구간만 바꾼다
    with open("README.md", encoding="utf-8") as file:
        readme = file.read()
    with open("README.md", "w", encoding="utf-8") as file:
        file.write(report_index.update_latest(readme, today, folder_path))


def main(args):
    day = target_date(datetime.now(KST), getattr(args, "date", ""))
    today = day.strftime("%Y.%m.%d")
    folder_path = today.replace(".", "/")

    reports = collect_reports(day.strftime("%Y-%m-%d"))
    if not reports:
        # 평일에 0건이면 네이버 쪽 구조가 바뀌었을 수 있다(2025년 말에 그렇게 조용히 0건이 됐다).
        # 빈 요약을 커밋하고 성공으로 끝내지 않고, 실패로 끝내 워크플로의 실패 알림이 나가게 한다.
        # 증시 휴장일에도 0건이라 이 알림이 간다. 그날은 무시하면 된다.
        raise RuntimeError(f"No reports found for {today}. Expected on a market holiday; otherwise check the Naver API.")
    os.makedirs(folder_path, exist_ok=True)

    print(f"\n{'='*80}")
    print(f"Total reports collected for {today}: {len(reports)}")
    print(f"{'='*80}\n")

    summaries = process_and_sort_summaries(summarize_reports(reports, args.provider, args.api_key))
    insight = generate_insight(summaries, args.provider, args.api_key)
    write_outputs(today, folder_path, build_report_markdown(today, args.provider, insight, summaries))

    if args.telegram_token and args.telegram_chat_id:
        page_url = f"https://github.com/{args.github_repo}/blob/main/{folder_path}/README.md"
        messages = telegram_notify.build_messages(
            today, insight, [item for item, _ in reports], page_url, ai_label=AI_LABELS[args.provider]
        )
        telegram_notify.send_messages(args.telegram_token, args.telegram_chat_id, messages)
        print(f"Sent {len(messages)} Telegram message(s)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--provider", choices=sorted(llm.MODELS), default=os.environ.get("AI_PROVIDER") or "openai"
    )
    parser.add_argument(
        "--date", type=str, default=os.environ.get("REPORT_DATE", ""), help="YYYY-MM-DD. 기본값: 가장 최근 예약 실행일"
    )
    parser.add_argument("--api_key", type=str, default="", help="기본값: provider에 맞는 환경 변수")
    parser.add_argument("--telegram_token", type=str, default=os.environ.get("TELEGRAM_BOT_TOKEN", ""))
    parser.add_argument("--telegram_chat_id", type=str, default=os.environ.get("TELEGRAM_CHAT_ID", ""))
    parser.add_argument(
        "--github_repo", type=str, default=os.environ.get("GITHUB_REPOSITORY", "HerrineKim/chatgpt_stock_report")
    )
    args = parser.parse_args()
    args.api_key = args.api_key or os.environ.get(llm.API_KEY_ENV[args.provider], "")
    if not args.api_key:
        parser.error(f"{llm.API_KEY_ENV[args.provider]} is not set for provider '{args.provider}'")

    main(args)
