import pytest

import personal_claude


@pytest.fixture(autouse=True)
def no_real_personal_claude(monkeypatch):
    def unavailable(*args):
        raise personal_claude.ClaudeUnavailable("CLI 없음")

    monkeypatch.setattr(personal_claude, "ask", unavailable)
