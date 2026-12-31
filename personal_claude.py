import os
import pwd
import re
import subprocess
import tempfile

TIMEOUT_SECONDS = 150
LOGIN_REQUIRED = re.compile(r"not logged in|/login|please log in|authentication failed|oauth token expired")
LIMIT_REACHED = re.compile(
    r"hit your .*?limit|(?:usage|rate|session|weekly|daily|spending) limit|limit (?:reached|exceeded)|사용 한도"
)


class ClaudeError(RuntimeError):
    pass


class ClaudeUnavailable(ClaudeError):
    pass


class ClaudeExitError(ClaudeError):
    pass


def ask(model, system_prompt, user_prompt):
    command = [
        "claude", "-p", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
        "--safe-mode", "--restricted", "--setting-sources", "",
        "--model", model, "--system-prompt", system_prompt,
    ]
    env = {name: os.environ[name] for name in ("HOME", "PATH", "LANG", "USER") if name in os.environ}
    if not env.get("USER"):
        env["USER"] = pwd.getpwuid(os.getuid()).pw_name
    try:
        with tempfile.TemporaryDirectory() as cwd:
            result = subprocess.run(
                command, input=user_prompt.replace("@", "＠"), text=True, encoding="utf-8",
                capture_output=True, timeout=TIMEOUT_SECONDS, cwd=cwd, env=env,
            )
    except FileNotFoundError:
        raise ClaudeUnavailable("CLI 없음") from None
    except subprocess.TimeoutExpired:
        raise ClaudeError("응답 시간 초과") from None
    except (OSError, UnicodeError):
        raise ClaudeError("실행 실패") from None

    if result.returncode:
        diagnostic = (result.stdout + result.stderr).lower()
        if LOGIN_REQUIRED.search(diagnostic):
            raise ClaudeUnavailable("로그인 필요")
        if LIMIT_REACHED.search(diagnostic):
            raise ClaudeUnavailable("사용 한도")
        raise ClaudeExitError(f"종료 상태 {result.returncode}")
    answer = result.stdout.strip()
    if not answer:
        raise ClaudeError("빈 응답")
    if not re.search(r"^##[ \t]+\S", answer, re.MULTILINE):
        raise ClaudeError("응답 형식 오류")
    return answer
