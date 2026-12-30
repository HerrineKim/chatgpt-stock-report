from pathlib import Path

START = "<!-- latest-report:start -->"
END = "<!-- latest-report:end -->"
ROOT_README = Path("README.md")


def update_latest(readme_text, today, folder_path):
    """README의 최신 리포트 구간만 오늘 리포트 링크로 바꾼다. 구간이 없으면 끝에 붙인다."""
    section = f"{START}\n최신 리포트: [{today} 리포트]({folder_path}/README.md)\n{END}"
    start = readme_text.find(START)
    end = readme_text.find(END, start + len(START))
    if start >= 0 and end >= 0:
        end += len(END)
        return readme_text[:start] + section + readme_text[end:]
    return f"{readme_text.rstrip()}\n\n{section}\n"


def update_latest_file(today, folder_path, path=ROOT_README):
    """루트 README 파일의 최신 리포트 구간을 갱신한다. 프로젝트 소개 본문은 그대로 둔다."""
    readme = path.read_text(encoding="utf-8")
    path.write_text(update_latest(readme, today, folder_path), encoding="utf-8")
