import os
import subprocess
import sys
from pathlib import Path

import pytest
import requests

import scrap_and_summary


def test_should_number_same_company_even_when_heading_has_ticker_code():
    summaries = [
        "## 씨에스윈드 (112610)\n\n본문 A",
        "## 씨에스윈드\n\n본문 B",
    ]

    processed = scrap_and_summary.process_and_sort_summaries(summaries)

    assert [s.splitlines()[0] for s in processed] == ["## 씨에스윈드 (1)", "## 씨에스윈드 (2)"]


def test_should_drop_ticker_code_from_single_company_heading():
    processed = scrap_and_summary.process_and_sort_summaries(["## [해성디에스 (195870)]\n\n본문"])

    assert processed[0].splitlines()[0] == "## 해성디에스"


@pytest.mark.parametrize(
    "heading, expected",
    [
        ("## [삼성전자(0013V0)] 실적", "## 삼성전자"),
        ("## 삼성전자 (00104K)", "## 삼성전자"),
        ("## 삼성전자 (005930)", "## 삼성전자"),
        ("## 삼성전자 (KRX:005930)", "## 삼성전자"),
        ("## 삼성전자 (KRX:0013V0)", "## 삼성전자"),
        ("## 채비 (0011T0)", "## 채비"),
        ("## 삼성전자 (2026FY)", "## 삼성전자 (2026FY)"),
        ("## 삼성전자(주)", "## 삼성전자(주)"),
        ("## [삼성전자 (SAMSUNG)]", "## 삼성전자 (SAMSUNG)"),
        ("## 포스코 (POSCO1)", "## 포스코 (POSCO1)"),
        ("## 에이비엘 (ABL)", "## 에이비엘 (ABL)"),
    ],
)
def test_should_drop_only_ticker_code_parentheses_from_heading(heading, expected):
    processed = scrap_and_summary.process_and_sort_summaries([f"{heading}\n\n본문"])

    assert processed[0].splitlines()[0] == expected


@pytest.mark.parametrize(
    "summary, expected",
    [
        ("## [삼성전자]\n\n본문", "삼성전자"),
        ("## 삼성전자\n\n본문", "삼성전자"),
        ("## [속보] 삼성전자\n\n### 투자 포인트\n- 본문", "[속보] 삼성전자"),
        ("### 투자 포인트\n\n## 삼성전자\n본문", "삼성전자"),
        ("### 투자 포인트\n- 본문", "Unknown"),
        ("## [ ]\n\n### 투자 포인트", "[ ]"),
    ],
)
def test_should_read_company_name_only_from_first_company_heading(summary, expected):
    assert scrap_and_summary.extract_company_name(summary) == expected


def test_should_not_turn_subheading_into_company_heading():
    summary = "### 핵심 요약\n- 본문"

    assert scrap_and_summary.normalize_heading(summary) == summary


def test_should_normalize_first_company_heading_after_leading_subheading():
    summary = "### 핵심 요약\n\n## [삼성전자] 목표가 상향\n본문"

    assert scrap_and_summary.normalize_heading(summary) == "### 핵심 요약\n\n## 삼성전자\n본문"


def test_should_keep_company_name_when_heading_has_bracket_and_title_text():
    processed = scrap_and_summary.process_and_sort_summaries(["## [삼성전자] 목표가 상향\n\n본문"])

    assert processed[0].splitlines()[0] == "## 삼성전자"


def test_should_number_same_company_when_bracketed_headings_carry_titles():
    summaries = [
        "## [삼성전자] 실적 개선\n\n본문 A",
        "## [삼성전자] 목표가 상향\n\n본문 B",
    ]

    processed = scrap_and_summary.process_and_sort_summaries(summaries)

    assert [s.splitlines()[0] for s in processed] == ["## 삼성전자 (1)", "## 삼성전자 (2)"]


@pytest.mark.parametrize(
    "heading",
    ["## [ ] 삼성전자", "## [005930] 삼성전자", "## [0013V0] 삼성전자", "## [(005930)] 삼성전자", "## [속보] 삼성전자", "## [산업] 반도체"],
)
def test_should_keep_heading_line_when_bracket_does_not_hold_company_name(heading):
    processed = scrap_and_summary.process_and_sort_summaries([f"{heading}\n\n### 투자 포인트\n- 본문"])

    assert processed[0].splitlines()[0] == heading


def test_should_keep_bracketed_label_headings_as_separate_companies():
    summaries = [
        "## [속보] 현대차\n\n### 투자 포인트\n- 본문 A",
        "## [속보] 삼성전자\n\n### 투자 포인트\n- 본문 B",
    ]

    processed = scrap_and_summary.process_and_sort_summaries(summaries)

    assert [s.splitlines()[0] for s in processed] == ["## [속보] 삼성전자", "## [속보] 현대차"]


def test_should_number_repeated_label_heading_on_the_heading_line():
    summaries = ["## [속보] 삼성전자\n\n### 투자 포인트\n- 본문 A", "## [속보] 삼성전자\n\n### 투자 포인트\n- 본문 B"]

    processed = scrap_and_summary.process_and_sort_summaries(summaries)

    assert [s.splitlines()[0] for s in processed] == ["## [속보] 삼성전자 (1)", "## [속보] 삼성전자 (2)"]
    assert all(s.count("(1)") + s.count("(2)") == 1 for s in processed)


@pytest.mark.parametrize(
    "summary, expected",
    [
        (
            "### 삼성전자 전망\n## 삼성전자\n본문",
            ["### 삼성전자 전망\n## 삼성전자 (1)\n본문", "### 삼성전자 전망\n## 삼성전자 (2)\n본문"],
        ),
        (
            "### [속보] 삼성전자\n## [속보] 삼성전자",
            ["### [속보] 삼성전자\n## [속보] 삼성전자 (1)", "### [속보] 삼성전자\n## [속보] 삼성전자 (2)"],
        ),
        (
            "## [속보] 삼성전자\r\n\r\n본문",
            ["## [속보] 삼성전자 (1)\r\n\r\n본문", "## [속보] 삼성전자 (2)\r\n\r\n본문"],
        ),
    ],
)
def test_should_number_only_the_company_heading_line_when_same_summary_repeats(summary, expected):
    assert scrap_and_summary.process_and_sort_summaries([summary, summary]) == expected


def test_should_group_crlf_heading_with_lf_heading_of_same_company():
    summaries = ["## [속보] 삼성전자\r\n본문 A", "## [속보] 삼성전자\n본문 B"]

    processed = scrap_and_summary.process_and_sort_summaries(summaries)

    assert processed == ["## [속보] 삼성전자 (1)\r\n본문 A", "## [속보] 삼성전자 (2)\n본문 B"]


def test_should_leave_untitled_heading_unnumbered_when_it_repeats():
    summaries = ["## \n본문 A", "## \n본문 B"]

    assert scrap_and_summary.process_and_sort_summaries(summaries) == summaries


def test_should_number_every_report_on_same_company_even_when_llm_decorates_heading(monkeypatch):
    llm_headings = {
        "1": "## 에이피알",
        "2": "## 에이피알 (Issue Comment: 브랜드501 인수 관련)",
        "3": "## 에이피알 (교보증권 Spot Brief, 2026.11.27)",
        "4": "## 삼진식품 (0013V0)",
    }
    monkeypatch.setattr(
        scrap_and_summary.llm,
        "generate",
        lambda provider, task, prompt, report, api_key=None: f"{llm_headings[report]}\n\n### 핵심 요약\n- 본문",
    )
    reports = [({"nid": "1", "itemName": "에이피알"}, "1"), ({"nid": "2", "itemName": "에이피알"}, "2")]
    reports += [({"nid": "3", "itemName": "에이피알"}, "3"), ({"nid": "4", "itemName": "삼진식품"}, "4")]

    processed = scrap_and_summary.process_and_sort_summaries(
        scrap_and_summary.summarize_reports(reports, "claude", "key", scrap_and_summary.llm.Run())
    )

    assert [s.splitlines()[0] for s in processed] == [
        "## 삼진식품",
        "## 에이피알 (1)",
        "## 에이피알 (2)",
        "## 에이피알 (3)",
    ]


def test_should_replace_llm_heading_with_api_company_name():
    summary = "## 삼진식품 (0013V0)\n\n### 핵심 요약\n- 본문"

    assert scrap_and_summary.set_company_heading(summary, "삼진식품") == "## 삼진식품\n\n### 핵심 요약\n- 본문"


def test_should_replace_only_the_first_heading():
    summary = "## 삼진식품 (0013V0)\n\n본문\n\n## 참고\n- 확인 필요"

    assert scrap_and_summary.set_company_heading(summary, "삼진식품") == "## 삼진식품\n\n본문\n\n## 참고\n- 확인 필요"


def test_should_not_take_subheading_as_company_heading():
    summary = "### 핵심 요약\n- 본문"

    assert scrap_and_summary.set_company_heading(summary, "삼진식품") == summary


@pytest.mark.parametrize("company", [None, ""])
def test_should_keep_llm_heading_when_api_company_name_is_missing(company):
    summary = "## 삼진식품 (0013V0)\n\n본문"

    assert scrap_and_summary.set_company_heading(summary, company) == summary


def test_should_put_insight_before_company_summaries():
    markdown = scrap_and_summary.build_report_markdown("2026.11.10", "claude", "인사이트", ["## A", "## B"])

    assert markdown.split("\n\n") == [
        "# 2026.11.10 stock report",
        "> 요약: Claude (claude-haiku-5-5)",
        "인사이트",
        "---",
        "## 📋 개별 종목 리포트",
        "## A",
        "## B",
    ]


def test_should_omit_insight_section_when_insight_is_empty():
    markdown = scrap_and_summary.build_report_markdown("2026.11.10", "openai", "", ["## A"])

    assert markdown == "# 2026.11.10 stock report\n\n> 요약: ChatGPT (gpt-6-luna, gpt-6.2-sol)\n\n## A"


def test_report_header_lists_only_models_that_succeeded():
    used = {"claude": {"claude-haiku-5-5"}, "openai": {"gpt-6-luna", "gpt-6.2-sol"}}
    markdown = scrap_and_summary.build_report_markdown("2026.12.28", "claude", "insight", ["## A"], used_models=used)
    assert "> 요약: Claude (claude-haiku-5-5), ChatGPT (gpt-6-luna, gpt-6.2-sol)" in markdown


def test_all_failed_notice_contains_both_safe_failure_reasons(monkeypatch, capsys):
    class Run:
        def generate(self, *args, **kwargs):
            raise scrap_and_summary.llm.SafeFailure("Claude HTTP 402 (all_credit_keys_exhausted); GPT HTTP 402 (budget_exhausted)")

    with pytest.raises(RuntimeError) as caught:
        scrap_and_summary.summarize_reports([({"itemName": "A"}, "body")], "claude", "key", run=Run())
    assert "All summaries failed" in str(caught.value)
    assert "Claude HTTP 402 (all_credit_keys_exhausted); GPT HTTP 402 (budget_exhausted)" in str(caught.value)


@pytest.mark.parametrize("used,expected", [
    ({"claude": {"claude-haiku-5-5"}}, "> 요약: Claude (claude-haiku-5-5)"),
    ({"openai": {"gpt-6-luna"}}, "> 요약: ChatGPT (gpt-6-luna)"),
    ({"claude": {"claude-haiku-5-5"}, "openai": {"gpt-6.2-sol"}}, "> 요약: Claude (claude-haiku-5-5), ChatGPT (gpt-6.2-sol)"),
])
def test_header_shows_actual_successful_models(used, expected):
    assert expected in scrap_and_summary.build_report_markdown("day", "claude", "", ["## A"], used)


@pytest.mark.parametrize("credit_call", [2, 4])
def test_run_switches_mid_reports_or_only_on_insight(monkeypatch, credit_call):
    from types import SimpleNamespace
    import llm

    class CreditError(Exception):
        status_code = 402
        body = {"error": {"code": "all_credit_keys_exhausted"}}

    calls = []
    def client(provider, api_key=None, **options):
        def create(**kwargs):
            calls.append((provider, kwargs["model"]))
            if provider == "claude" and sum(name == "claude" for name, _ in calls) == credit_call:
                raise CreditError()
            if provider == "claude":
                return SimpleNamespace(content=[SimpleNamespace(type="text", text="## company")], stop_reason="end_turn")
            return SimpleNamespace(output_text="## gpt")
        return SimpleNamespace(messages=SimpleNamespace(create=create), responses=SimpleNamespace(create=create))

    monkeypatch.setattr(llm, "_gateway_blocked", False)
    monkeypatch.setattr(llm, "default_client", client)
    run = llm.Run()
    reports = [({"itemName": str(i)}, "body") for i in range(3)]
    summaries = scrap_and_summary.summarize_reports(reports, "claude", "key", run)
    scrap_and_summary.generate_insight(summaries, "claude", "key", run)
    assert len(summaries) == 3
    assert [name for name, _ in calls] == ["claude"] * credit_call + ["openai"] * (5 - credit_call)
    assert calls[-1] == ("openai", "gpt-6.2-sol")
    assert set(run.used_models) == {"claude", "openai"}


def test_should_extract_text_from_downloaded_pdf():
    import fitz

    doc = fitz.open()
    doc.new_page().insert_text((72, 72), "hello report")
    pdf_bytes = doc.tobytes()

    class FakeSession:
        def get(self, url, headers=None, timeout=None):
            class R:
                content = pdf_bytes

                def raise_for_status(self):
                    pass

            return R()

    assert "hello report" in scrap_and_summary.extract_text_from_pdf("https://pdf", session=FakeSession())


def test_should_return_none_when_pdf_download_fails():
    class FailingSession:
        def get(self, url, headers=None, timeout=None):
            raise OSError("down")

    assert scrap_and_summary.extract_text_from_pdf("https://pdf", session=FailingSession()) is None


def test_should_keep_report_in_list_when_pdf_download_fails():
    class SessionWithBrokenPdf:
        def get(self, url, params=None, headers=None, timeout=None):
            class R:
                def raise_for_status(self):
                    pass

                def json(self):
                    if url.endswith("/company"):
                        return {"items": [{"nid": "1", "itemName": "A"}], "hasNext": False}
                    return {"attachUrl": "https://pdf"}

            if url == "https://pdf":
                raise OSError("pdf down")
            return R()

    reports = scrap_and_summary.collect_reports("2026-12-18", session=SessionWithBrokenPdf())

    assert [item["nid"] for item, _ in reports] == ["1"]


@pytest.mark.parametrize("detail_body", ["{", "null", "[]", "{}", '{"attachUrl": null}'])
def test_should_collect_next_report_when_detail_response_is_not_a_usable_object(detail_body):
    def real_response(body):
        response = requests.Response()
        response.status_code = 200
        response._content = body.encode()
        return response

    class SessionWithBadFirstDetail:
        def get(self, url, params=None, headers=None, timeout=None):
            if url.endswith("/company"):
                return real_response('{"items": [{"nid": "1"}, {"nid": "2"}], "hasNext": false}')
            if url.endswith("/1"):
                return real_response(detail_body)
            return real_response('{"attachUrl": null}')

    reports = scrap_and_summary.collect_reports("2026-12-18", session=SessionWithBadFirstDetail())

    assert [item["nid"] for item, _ in reports] == ["1", "2"]


def test_should_stop_when_every_summary_fails(monkeypatch):
    import pytest

    def fail(*args, **kwargs):
        raise RuntimeError("no access")

    monkeypatch.setattr(scrap_and_summary.llm, "generate", fail)

    with pytest.raises(RuntimeError, match="All summaries failed"):
        scrap_and_summary.summarize_reports([({"itemName": "A"}, "본문")], "claude", "key", scrap_and_summary.llm.Run())


def test_should_stop_before_writing_anything_when_no_reports_are_collected(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import pytest

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(scrap_and_summary, "collect_reports", lambda day: [])
    args = SimpleNamespace(
        provider="claude", api_key="k", date="", telegram_token="", telegram_chat_id="", github_repo="o/r"
    )

    with pytest.raises(RuntimeError, match="No reports"):
        scrap_and_summary.main(args)

    assert list(tmp_path.iterdir()) == []



def test_should_target_previous_day_when_delayed_schedule_fires_next_morning():
    from datetime import datetime

    KST = scrap_and_summary.KST
    # 12/1 13:00 KST 예약이 12/2 07:17 KST에 늦게 떴다
    assert scrap_and_summary.target_date(datetime(2026, 12, 2, 7, 17, tzinfo=KST)).date().isoformat() == "2026-12-01"
    # 제때(또는 몇 시간 늦게) 뜨면 그날
    assert scrap_and_summary.target_date(datetime(2026, 12, 1, 13, 0, tzinfo=KST)).date().isoformat() == "2026-12-01"
    assert scrap_and_summary.target_date(datetime(2026, 12, 1, 23, 56, tzinfo=KST)).date().isoformat() == "2026-12-01"


def test_should_use_explicit_date_when_given():
    from datetime import datetime

    now = datetime(2026, 12, 2, 7, 17, tzinfo=scrap_and_summary.KST)
    assert scrap_and_summary.target_date(now, "2026-11-30").date().isoformat() == "2026-11-30"


def test_should_write_korean_report_as_utf8_even_when_locale_is_ascii(tmp_path):
    (tmp_path / "2026" / "12" / "18").mkdir(parents=True)
    (tmp_path / "README.md").write_text("# 프로젝트\n", encoding="utf-8")
    script = "import scrap_and_summary as s\ns.write_outputs('2026.12.18', '2026/12/18', '# 한글 리포트')\n"
    env = {
        **os.environ,
        "PYTHONPATH": str(Path(scrap_and_summary.__file__).resolve().parent),
        "LC_ALL": "C",
        "PYTHONUTF8": "0",
        "PYTHONCOERCECLOCALE": "0",
    }

    subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env, check=True)

    assert (tmp_path / "2026" / "12" / "18" / "README.md").read_bytes() == "# 한글 리포트".encode("utf-8")


def test_should_default_github_repo_to_this_repository_when_env_is_unset(monkeypatch):
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)

    args = scrap_and_summary.build_parser().parse_args([])

    assert args.github_repo == "HerrineKim/chatgpt-stock-report"
