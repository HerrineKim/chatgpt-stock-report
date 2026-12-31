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
# 워크플로 cron 시각(KST 13:00). GitHub 예약 실행은 하루 가까이 늦게 뜨기도 해서 실행 시각 대신 이 시각으로 날짜를 정한다.
SCHEDULE_HOUR_KST = 13
NON_COMPANY_LABELS = {"산업", "속보"}
TICKER_CODE = r"(?:[A-Z]+:)?[0-9]{4}(?:[0-9][0-9A-Z]|[A-Z][0-9])"
FIRST_COMPANY_HEADING = re.compile(r"^##(?!#)[ \t]*([^\r\n]*?)[ \t]*(?=\r?$)", flags=re.M)
TICKER_PARENTHESES = rf"\s*\((?:{TICKER_CODE}|[^)]*\d{{6}}[^)]*)\)"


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
    """첫 ## 제목 줄에서 회사명을 꺼낸다. '## [회사명]'이면 대괄호를 벗기고, 제목이 없으면 'Unknown'."""
    heading = FIRST_COMPANY_HEADING.search(summary_text)
    if not heading:
        return "Unknown"

    title = heading.group(1)
    bracketed = re.fullmatch(r"\[?([^\]]+?)\]?", title)
    return (bracketed.group(1).strip() if bracketed else title) or title or "Unknown"


def normalize_heading(summary):
    """첫 ## 제목을 '## 회사명'으로 맞춘다. 대괄호 안의 이름만 남기고(뒤의 제목은 뗀다), 종목코드 괄호('(112610)', '(0013V0)')도 뗀다.

    대괄호 안이 회사명이 아니면(빈 값, 분류어, 종목코드뿐) 제목 줄을 그대로 둔다.
    """
    def clean(match):
        name = match.group(1) if match.group(1) is not None else match.group(2)
        name = re.sub(TICKER_PARENTHESES, "", name).strip()
        if not name or name in NON_COMPANY_LABELS or re.fullmatch(TICKER_CODE, name):
            return match.group(0)
        return f"## {name}"

    return re.sub(r"^##(?!#)[ \t]*(?:\[([^\]\n]+)\][^\n]*|(.+?))[ \t]*$", clean, summary, count=1, flags=re.M)


def set_company_heading(summary, company):
    """첫 ## 제목을 API가 준 종목명으로 바꾼다. 종목명이 없으면 LLM 제목을 그대로 둔다.

    LLM 제목에는 종목코드('(0013V0)')나 증권사·설명이 붙기도 해서, 제목으로 묶으면 같은 종목이 갈려 (1), (2) 번호가 빠진다.
    """
    if not company:
        return summary
    return re.sub(r"^##(?!#).*$", lambda _: f"## {company}", summary, count=1, flags=re.M)


def number_company_heading(summary, number):
    heading = FIRST_COMPANY_HEADING.search(summary)
    if not heading or not heading.group(1):
        return summary
    end = heading.end(1)
    return f"{summary[:end]} ({number}){summary[end:]}"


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
            content = number_company_heading(content, seen[company])
        processed.append(content)
    return processed


def collect_reports(day, session=requests):
    """day(YYYY-MM-DD)의 종목 리포트를 모아 (메타데이터, LLM 입력 본문) 목록으로 돌려준다."""
    items = naver_research.fetch_company_reports(day, session=session)
    print(f"Found {len(items)} reports for {day}")

    reports = []
    for item in tqdm(items):
        pdf_text = None
        try:
            pdf_url = naver_research.fetch_attach_url(item["nid"], session=session)
            if pdf_url:
                pdf_text = extract_text_from_pdf(pdf_url, session=session)
        except requests.RequestException as e:
            print(f"✗ Failed to fetch detail {item['nid']}: {e}")
        reports.append((item, naver_research.build_report_input(item, pdf_text)))
    return reports


def load_prompt(filename):
    with open(os.path.join(os.path.dirname(__file__), filename), encoding="utf-8") as f:
        return f.read()


def summarize_reports(reports, provider, api_key, run):
    """리포트마다 요약을 만든다. 일부 실패는 건너뛰지만 전부 실패하거나 llm.RunStopped가 나면 예외를 낸다."""
    prompt = load_prompt("prompt.txt")
    summaries = []
    failure = ""
    for item, report in tqdm(reports):
        try:
            summary = run.generate(provider, "summary", prompt, report, api_key=api_key)
            summaries.append(set_company_heading(summary, item.get("itemName")))
        except llm.RunStopped as e:
            result = "Summaries incomplete" if summaries else "All summaries failed"
            raise RuntimeError(f"{result}. {e}") from None
        except Exception as e:
            failure = llm.safe_error(e)
            print(f"✗ Summary failed for {item.get('itemName')}: {failure}")

    if reports and not summaries:
        raise RuntimeError(f"All summaries failed. {failure}")
    return summaries


def generate_insight(summaries, provider, api_key, run):
    """전체 요약을 바탕으로 시장 인사이트를 만든다. 실패하면 빈 문자열."""
    if not summaries:
        return ""
    try:
        return run.generate(
            provider, "insight", load_prompt("insight_prompt.txt"), "\n\n---\n\n".join(summaries), api_key=api_key
        )
    except Exception as e:
        failure = llm.safe_error(e)
        print(f"Failed to generate market insight: {failure}")
        return ""


def build_report_markdown(today, provider, insight, summaries, used_models=None):
    """일일 리포트 README: 제목, 요약 모델, (있으면) 시장 인사이트, 종목별 요약."""
    used_models = used_models if used_models is not None else {provider: set(llm.MODELS[provider].values())}
    labels = []
    for name, models in used_models.items():
        ordered = list(dict.fromkeys((*llm.MODELS[name].values(), *llm.DIRECT_MODELS[name].values())))
        labels.append(f"{AI_LABELS[name]} ({', '.join(model for model in ordered if model in models)})")
    sections = [f"# {today} stock report", f"> 요약: {', '.join(labels)}"]
    if insight:
        sections += [insight, "---\n\n## 📋 개별 종목 리포트"]
    sections += summaries
    return "\n\n".join(sections)


def write_outputs(today, folder_path, report_markdown):
    with open(os.path.join(folder_path, "README.md"), "w", encoding="utf-8") as file:
        file.write(report_markdown)

    report_index.update_latest_file(today, folder_path)


def main(args):
    day = target_date(datetime.now(KST), args.date)
    today = day.strftime("%Y.%m.%d")
    folder_path = today.replace(".", "/")

    reports = collect_reports(day.strftime("%Y-%m-%d"))
    if not reports:
        # 0건은 네이버 API가 조용히 바뀐 신호일 수 있어, 빈 요약을 커밋하지 않고 실패로 끝내 알림을 받는다.
        raise RuntimeError(f"No reports found for {today}. Expected on a market holiday; otherwise check the Naver API.")
    os.makedirs(folder_path, exist_ok=True)

    print(f"\n{'='*80}")
    print(f"Total reports collected for {today}: {len(reports)}")
    print(f"{'='*80}\n")

    run = llm.Run()
    summaries = process_and_sort_summaries(summarize_reports(reports, args.provider, args.api_key, run=run))
    insight = generate_insight(summaries, args.provider, args.api_key, run=run)
    write_outputs(today, folder_path, build_report_markdown(today, args.provider, insight, summaries, run.used_models))

    if args.telegram_token and args.telegram_chat_id:
        page_url = f"https://github.com/{args.github_repo}/blob/main/{folder_path}/README.md"
        messages = telegram_notify.build_messages(
            today, insight, [item for item, _ in reports], page_url,
            ai_label=", ".join(AI_LABELS[name] for name in run.used_models)
        )
        telegram_notify.send_messages(args.telegram_token, args.telegram_chat_id, messages)
        print(f"Sent {len(messages)} Telegram message(s)")


def build_parser():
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
        "--github_repo", type=str, default=os.environ.get("GITHUB_REPOSITORY", "HerrineKim/chatgpt-stock-report")
    )
    return parser


if __name__ == "__main__":
    parser = build_parser()
    args = parser.parse_args()
    args.api_key = args.api_key or os.environ.get(llm.API_KEY_ENV, "")
    if not args.api_key:
        parser.error(f"{llm.API_KEY_ENV} is not set for provider '{args.provider}'")

    main(args)
