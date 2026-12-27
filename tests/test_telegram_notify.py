import pytest
import requests

import telegram_notify


REPORTS = [
    {"itemName": "삼성전자", "brokerName": "미래에셋증권", "opinionText": "매수", "goalPrice": "400000"},
    {"itemName": "아모레퍼시픽", "brokerName": "하나증권", "opinionText": "Buy", "goalPrice": "170000"},
]


def test_should_strip_markdown_marks_for_plain_text():
    md = "## 📊 오늘의 시장 인사이트\n\n### 🔍 주요 트렌드\n- **반도체** 강세\n---"

    assert telegram_notify.to_plain_text(md) == "📊 오늘의 시장 인사이트\n\n🔍 주요 트렌드\n- 반도체 강세"


def test_should_include_date_insight_report_list_and_link():
    messages = telegram_notify.build_messages(
        "2026.10.30", "## 인사이트\n시장 강세", REPORTS, "https://github.com/x/y/blob/main/2026/10/30/README.md"
    )
    text = "\n".join(messages)

    assert "2026.10.30" in text
    assert "시장 강세" in text
    assert "📋 종목별 목표가 · 2개 종목" in text
    assert "삼성전자 · 매수\n목표가 400,000원 (미래에셋증권)" in text
    assert "https://github.com/x/y/blob/main/2026/10/30/README.md" in text


def test_should_group_multiple_reports_on_same_company():
    reports = [
        {"itemName": "KB금융", "brokerName": "하나증권", "opinionText": "Buy", "goalPrice": "235000"},
        {"itemName": "KB금융", "brokerName": "SK증권", "opinionText": "매수", "goalPrice": "213000"},
        {"itemName": "KB금융", "brokerName": "키움증권", "opinionText": "Buy", "goalPrice": "0"},
    ]

    text = "\n".join(telegram_notify.build_messages("2026.10.30", "", reports, "https://link"))

    assert "📋 종목별 목표가 · 1개 종목" in text
    assert "KB금융 · 리포트 3건\n목표가 213,000~235,000원 (하나증권, SK증권, 키움증권)" in text


def test_should_say_no_goal_price_for_single_report_without_one():
    item = {"itemName": "LG화학", "brokerName": "NH투자증권", "opinionText": "", "goalPrice": "0"}

    assert telegram_notify.company_line([item]) == "• LG화학 · 의견 없음\n목표가 없음 (NH투자증권)"


def test_should_show_single_goal_when_grouped_reports_agree():
    items = [
        {"itemName": "NAVER", "brokerName": "하나증권", "goalPrice": "300000"},
        {"itemName": "NAVER", "brokerName": "SK증권", "goalPrice": 300000},
    ]

    assert telegram_notify.company_line(items) == "• NAVER · 리포트 2건\n목표가 300,000원 (하나증권, SK증권)"


def test_should_say_no_goal_price_when_no_grouped_report_has_one():
    items = [
        {"itemName": "NAVER", "brokerName": "하나증권", "goalPrice": None},
        {"itemName": "NAVER", "brokerName": "SK증권"},
    ]

    assert telegram_notify.company_line(items) == "• NAVER · 리포트 2건\n목표가 없음 (하나증권, SK증권)"


def test_should_ignore_invalid_goal_prices_when_grouping():
    items = [
        {"itemName": "NAVER", "brokerName": "하나증권", "goalPrice": "abc"},
        {"itemName": "NAVER", "brokerName": "SK증권", "goalPrice": 0},
        {"itemName": "NAVER", "brokerName": "키움증권", "goalPrice": "300000"},
    ]

    assert telegram_notify.company_line(items) == "• NAVER · 리포트 3건\n목표가 300,000원 (하나증권, SK증권, 키움증권)"


def test_should_say_so_when_there_are_no_reports():
    messages = telegram_notify.build_messages("2026.10.31", "", [], "https://link")

    assert "📈 오늘은 새 종목 리포트가 없어요\n2026.10.31" == messages[0]


def test_should_split_long_text_under_telegram_limit():
    many = [{"itemName": f"회사{i}", "brokerName": "증권", "opinionText": "매수", "goalPrice": "1000"} for i in range(400)]

    messages = telegram_notify.build_messages("2026.10.30", "인사이트", many, "https://link")

    assert len(messages) > 1
    assert all(len(m) <= telegram_notify.MAX_MESSAGE_LENGTH for m in messages)
    joined = "\n".join(messages)
    assert "회사0 " in joined and "회사399 " in joined


def test_should_post_each_message_to_chat():
    sent = []

    class FakeSession:
        def post(self, url, json=None, timeout=None):
            sent.append((url, json))

            class R:
                status_code = 200

                def raise_for_status(self):
                    pass

            return R()

    telegram_notify.send_messages("TOKEN", "123", ["a", "b"], session=FakeSession())

    assert [s[0] for s in sent] == ["https://api.telegram.org/botTOKEN/sendMessage"] * 2
    assert [s[1]["text"] for s in sent] == ["a", "b"]
    assert sent[0][1]["chat_id"] == "123"


def test_should_show_which_ai_wrote_the_summary_in_header():
    messages = telegram_notify.build_messages("2026.10.30", "", REPORTS, "https://link", ai_label="Claude")

    assert messages[0].startswith("📈 오늘 증권사 리포트 2건을 정리했어요\n2026.10.30 · Claude")


class FakeResponse:
    def __init__(self, status_code=200):
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")


class FlakySession:
    """미리 정한 결과(예외 또는 상태 코드)를 차례로 돌려준다."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    def post(self, url, json=None, timeout=None):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)


def test_should_retry_when_telegram_times_out():
    session = FlakySession([requests.exceptions.ReadTimeout("timed out"), 200])
    waits = []

    telegram_notify.send_messages("TOKEN", "123", ["a"], session=session, sleep=waits.append)

    assert session.calls == 2
    assert waits == [telegram_notify.RETRY_DELAYS[0]]


def test_should_retry_on_server_error_and_rate_limit():
    session = FlakySession([502, 429, 200])

    telegram_notify.send_messages("TOKEN", "123", ["a"], session=session, sleep=lambda _: None)

    assert session.calls == 3


def test_should_give_up_after_last_retry():
    attempts = len(telegram_notify.RETRY_DELAYS) + 1
    session = FlakySession([requests.exceptions.ConnectionError("down")] * attempts)

    with pytest.raises(requests.exceptions.ConnectionError):
        telegram_notify.send_messages("TOKEN", "123", ["a"], session=session, sleep=lambda _: None)

    assert session.calls == attempts


def test_should_not_retry_on_client_error():
    session = FlakySession([400])

    with pytest.raises(requests.exceptions.HTTPError):
        telegram_notify.send_messages("TOKEN", "123", ["a"], session=session, sleep=lambda _: None)

    assert session.calls == 1


def test_should_split_single_line_longer_than_telegram_limit():
    line = "가" * (telegram_notify.MAX_MESSAGE_LENGTH + 1)

    messages = telegram_notify.split_text(line)

    assert all(len(message) <= telegram_notify.MAX_MESSAGE_LENGTH for message in messages)
    assert "".join(messages) == line


def test_should_keep_digest_deliverable_with_an_oversized_insight_line():
    insight = "힣" * (telegram_notify.MAX_MESSAGE_LENGTH + 1)

    messages = telegram_notify.build_messages("2026.12.11", insight, REPORTS, "https://link")

    assert all(len(message) <= telegram_notify.MAX_MESSAGE_LENGTH for message in messages)
    assert "".join(messages).count("힣") == len(insight)
    assert "https://link" in messages[-1]


def test_should_keep_bot_token_out_of_retry_logs(capsys):
    failure = requests.exceptions.ConnectionError("failed at /botTEST_TOKEN/sendMessage")
    session = FlakySession([failure, 200])

    telegram_notify.send_messages("TEST_TOKEN", "123", ["a"], session=session, sleep=lambda _: None)

    output = capsys.readouterr().out
    assert "TEST_TOKEN" not in output
    assert "ConnectionError" in output
    assert session.calls == 2


def test_only_title_is_bold_and_body_stays_literal():
    from unittest.mock import Mock

    special = '<b> & "A"'
    messages = telegram_notify.build_messages("오늘", special * 600, REPORTS, "https://link")
    session = Mock()
    session.post.return_value.status_code = 200
    telegram_notify.send_messages("", "", messages, session=session)
    payloads = [call.kwargs["json"] for call in session.post.call_args_list]
    assert [payload["text"] for payload in payloads] == messages
    assert "".join(messages).count(special) == 600
    title = messages[0].splitlines()[0]
    assert payloads[0]["entities"] == [
        {"type": "bold", "offset": 0, "length": len(title.encode("utf-16-le")) // 2}
    ]
    assert all("entities" not in payload for payload in payloads[1:])
