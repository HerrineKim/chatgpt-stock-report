import report_index


README = "# 프로젝트\n\n<!-- latest-report:start -->\n예전 링크\n<!-- latest-report:end -->\n\n## 설정\n"


def test_should_replace_only_the_latest_report_section():
    text = report_index.update_latest(README, "2026.10.30", "2026/10/30")

    assert "예전 링크" not in text
    assert "[2026.10.30 리포트](2026/10/30/README.md)" in text
    assert text.startswith("# 프로젝트\n\n<!-- latest-report:start -->")
    assert text.endswith("<!-- latest-report:end -->\n\n## 설정\n")


def test_should_append_the_section_when_markers_are_missing():
    text = report_index.update_latest("# 프로젝트\n", "2026.10.30", "2026/10/30")

    assert text.startswith("# 프로젝트\n")
    assert "<!-- latest-report:start -->" in text
    assert "[2026.10.30 리포트](2026/10/30/README.md)" in text


def test_should_rewrite_root_readme_file_as_utf8(tmp_path):
    path = tmp_path / "README.md"
    path.write_text(README, encoding="utf-8")

    report_index.update_latest_file("2026.10.30", "2026/10/30", path=path)

    text = path.read_text(encoding="utf-8")
    assert "[2026.10.30 리포트](2026/10/30/README.md)" in text
    assert "예전 링크" not in text
    assert text.endswith("<!-- latest-report:end -->\n\n## 설정\n")


def test_should_replace_only_the_first_latest_report_section():
    readme = f"{README}\n\n{report_index.START}\n다음 구간\n{report_index.END}\n"

    text = report_index.update_latest(readme, "2026.10.30", "2026/10/30")

    assert text.count("[2026.10.30 리포트](2026/10/30/README.md)") == 1
    assert f"{report_index.START}\n다음 구간\n{report_index.END}" in text
