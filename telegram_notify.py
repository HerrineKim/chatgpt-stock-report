import re
import time

import requests

from naver_research import format_amount, parse_price

MAX_MESSAGE_LENGTH = 4000  # 텔레그램 한도 4096자에서 여유를 둔다


def to_plain_text(markdown):
    """parse_mode 없이 보내므로 마크다운 기호(#, **, ---)를 걷어 낸다."""
    lines = []
    for line in markdown.splitlines():
        if re.fullmatch(r"\s*-{3,}\s*", line):
            continue
        line = re.sub(r"^\s*#{1,6}\s*", "", line)
        lines.append(line.replace("**", ""))
    return "\n".join(lines).strip()


def goal_text(items):
    goals = [price for price in (parse_price(i.get("goalPrice")) for i in items) if price]
    if not goals:
        return "목표가 없음"
    low, high = min(goals), max(goals)
    if low == high:
        return f"목표가 {format_amount(low)}원"
    return f"목표가 {format_amount(low)}~{format_amount(high)}원"


def report_line(item):
    opinion = item.get("opinionText") or "의견 없음"
    return f"• {item.get('itemName', '')} · {opinion}\n{goal_text([item])} ({item.get('brokerName', '')})"


def company_line(items):
    """같은 종목 리포트 여러 건은 한 줄로 묶어 목표주가 범위를 보여 준다."""
    if len(items) == 1:
        return report_line(items[0])
    brokers = ", ".join(i.get("brokerName", "") for i in items)
    return f"• {items[0].get('itemName', '')} · 리포트 {len(items)}건\n{goal_text(items)} ({brokers})"


def group_by_company(reports):
    groups = {}
    for item in reports:
        groups.setdefault(item.get("itemName", ""), []).append(item)
    return [groups[name] for name in sorted(groups)]


def split_text(text, limit=MAX_MESSAGE_LENGTH):
    """줄 경계를 지키며 limit 이하 조각으로 나눈다."""
    if limit <= 0:
        raise ValueError("메시지 길이 한도는 양수여야 한다")
    chunks, current = [], ""
    for line in text.splitlines():
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
        while len(current) > limit:
            chunks.append(current[:limit])
            current = current[limit:]
    if current:
        chunks.append(current)
    return chunks


def build_messages(today, insight_markdown, reports, page_url, ai_label=None):
    metadata = today + (f" · {ai_label}" if ai_label else "")
    if not reports:
        return [f"📈 오늘은 새 종목 리포트가 없어요\n{metadata}"]

    sections = [f"📈 오늘 증권사 리포트 {len(reports)}건을 정리했어요\n{metadata}"]
    if insight_markdown:
        sections.append(to_plain_text(insight_markdown))
    groups = group_by_company(reports)
    report_lines = "\n".join(company_line(items) for items in groups)
    sections.append(f"📋 종목별 목표가 · {len(groups)}개 종목\n{report_lines}")
    sections.append(f"🔗 종목별 요약 자세히 보기\n{page_url}")
    return split_text("\n\n".join(sections))


RETRY_DELAYS = (5, 15, 30)  # 실패 후 재시도 전 대기(초). 시도는 최대 len + 1번


def post_with_retry(session, url, payload, sleep=time.sleep):
    """텔레그램 API가 잠깐 응답하지 않거나(타임아웃·연결 오류) 429/5xx를 주면 기다렸다 다시 보낸다."""
    for attempt, delay in enumerate((*RETRY_DELAYS, None), start=1):
        try:
            response = session.post(url, json=payload, timeout=30)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as error:
            if delay is None:
                raise
            print(f"Telegram 발송 재시도 {attempt}/{len(RETRY_DELAYS)}: {type(error).__name__}")
        else:
            status = response.status_code
            if delay is None or not (status == 429 or status >= 500):
                response.raise_for_status()
                return response
            print(f"Telegram 발송 재시도 {attempt}/{len(RETRY_DELAYS)}: HTTP {status}")
        sleep(delay)


def send_messages(token, chat_id, messages, session=requests, sleep=time.sleep):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    for index, message in enumerate(messages):
        payload = {"chat_id": chat_id, "text": message, "disable_web_page_preview": True}
        if index == 0 and message.startswith("📈 "):
            title = message.partition("\n")[0]
            length = len(title.encode("utf-16-le")) // 2
            payload["entities"] = [{"type": "bold", "offset": 0, "length": length}]
        post_with_retry(session, url, payload, sleep=sleep)
