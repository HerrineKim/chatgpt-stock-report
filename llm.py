import json
import os
import re
import time

import anthropic
import openai
from openai import OpenAI

import personal_claude
from error_codes import ERROR_CODES

# task별 모델: summary는 리포트마다(하루 100건 안팎) 부르고, insight는 하루 한 번 부른다.
# 모델명은 TAPLY 게이트웨이 등급표를 따른다(lite: gpt-6-luna·claude-haiku-5-5, pro: gpt-6.2-sol).
MODELS = {
    "openai": {"summary": "gpt-6-luna", "insight": "gpt-6.2-sol"},
    "claude": {"summary": "claude-haiku-5-5", "insight": "claude-haiku-5-5"},
}
# 두 제공사 모두 TAPLY 게이트웨이를 거치므로 키 하나로 부른다.
API_KEY_ENV = "TAPLY_API_KEY"
GATEWAY_BASE_URL = {
    "openai": "https://api.songseungwoon.com/v1",
    "claude": "https://api.songseungwoon.com",
}


def default_client(provider, api_key=None, *, max_retries=None):
    """provider SDK 클라이언트를 게이트웨이 주소로 만든다."""
    options = {} if max_retries is None else {"max_retries": max_retries}
    if provider == "claude":
        return anthropic.Anthropic(api_key=api_key, base_url=GATEWAY_BASE_URL["claude"], **options)
    return OpenAI(api_key=api_key, base_url=GATEWAY_BASE_URL["openai"], **options)


# 게이트웨이가 막혔을 때(아래 is_gateway_blocked) 제공사 API를 직접 부르는 데 쓰는 키와 모델명.
# GitHub Actions 러너 IP는 게이트웨이 앞 Cloudflare의 봇 챌린지에 걸릴 수 있다.
DIRECT_API_KEY_ENV = {"openai": "OPEN_API_KEY", "claude": "ANTHROPIC_API_KEY"}
DIRECT_MODELS = {
    "openai": {"summary": "gpt-5-mini", "insight": "gpt-5"},
    "claude": MODELS["claude"],
}
_gateway_blocked = False  # 한 번 막히면 같은 실행의 남은 호출은 게이트웨이를 건너뛴다


def direct_client(provider, api_key):
    """provider SDK 클라이언트를 제공사 기본 주소로 만든다."""
    if provider == "claude":
        return anthropic.Anthropic(api_key=api_key)
    return OpenAI(api_key=api_key)


def is_gateway_blocked(error):
    """게이트웨이 서버에 닿기 전에 막힌 오류(Cloudflare 챌린지, 연결 실패)인지 본다."""
    if isinstance(error, (anthropic.APIConnectionError, openai.APIConnectionError)):
        return True
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    return headers.get("cf-mitigated") == "challenge"


RETRIES = 3


def generate(provider, task, system_prompt, user_prompt, api_key=None, client=None):
    """provider의 task 모델로 system/user 프롬프트를 보내고 응답 텍스트를 돌려준다."""
    if provider not in MODELS:
        raise ValueError(f"Unknown provider: {provider} (choose one of {', '.join(MODELS)})")
    if client is not None:
        return _call(provider, MODELS[provider][task], system_prompt, user_prompt, client)

    global _gateway_blocked
    if not _gateway_blocked:
        try:
            return _call(provider, MODELS[provider][task], system_prompt, user_prompt, default_client(provider, api_key))
        except Exception as e:
            if not is_gateway_blocked(e) or not os.environ.get(DIRECT_API_KEY_ENV[provider]):
                raise
            _gateway_blocked = True
            print(f"Gateway blocked ({type(e).__name__}). Falling back to the direct {provider} API for this run.")
    direct = direct_client(provider, os.environ[DIRECT_API_KEY_ENV[provider]])
    return _call(provider, DIRECT_MODELS[provider][task], system_prompt, user_prompt, direct)


def error_object(error):
    data = getattr(error, "body", None)
    if isinstance(data, str):
        for candidate in [data, *(line[5:] for line in data.splitlines() if line.startswith("data:"))]:
            try:
                data = json.loads(candidate)
                break
            except ValueError:
                pass
    return data.get("error", data) if isinstance(data, dict) else data


def error_details(error):
    status = getattr(error, "status_code", None)
    if type(status) is not int or not 100 <= status <= 599:
        status = None
    data = error_object(error)
    code = (data.get("code") or data.get("type")) if isinstance(data, dict) else data
    if not isinstance(code, str) or code not in ERROR_CODES:
        code = "unknown"
    return status, code


def is_credit_exhausted(error):
    status, code = error_details(error)
    data = error_object(error)
    return (status == 402 and code == "all_credit_keys_exhausted") or (
        (status == 400 or isinstance(status, int) and status >= 500)
        and isinstance(data, dict) and data.get("type") == "invalid_request_error"
        and isinstance(data.get("message"), str) and "credit balance is too low" in data["message"].lower()
    )


def is_budget_exhausted(error):
    status, code = error_details(error)
    return status in (402, 403) and code == "budget_exhausted"


def gpt_credit_exhausted(error):
    status, code = error_details(error)
    return is_credit_exhausted(error) or (status == 402 and code == "credit_exhausted")


class SafeFailure(RuntimeError):
    pass


class RunStopped(SafeFailure):
    pass


class RefusalError(RuntimeError):
    def __init__(self, category):
        self.category = category


def safe_error(error):
    if isinstance(error, SafeFailure):
        return str(error)
    if isinstance(error, RefusalError):
        category = error.category if isinstance(error.category, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", error.category) else "unknown"
        return f"RefusalError (category: {category})"
    status, code = error_details(error)
    if status is None:
        name = type(error).__name__
        return name if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name) else "Exception"
    return f"HTTP {status} ({code})"


def gpt_permanent(error):
    status, code = error_details(error)
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    return status in (401, 402, 403) or code == "insufficient_quota" or gpt_credit_exhausted(error) or headers.get("cf-mitigated") == "challenge"


def gpt_transient(error):
    status, _ = error_details(error)
    return isinstance(error, openai.APIConnectionError) or status in (408, 409, 429) or status is not None and status >= 500


class Run:
    def __init__(self):
        self.credit_failure = None
        self.gateway_failure = None
        self.gpt_transient_failures = 0
        self.personal_failures = 0
        self.personal_exit_failures = 0
        self.used_models = {}

    def generate(self, provider, task, system_prompt, user_prompt, api_key=None):
        if self.gateway_failure is None:
            result = self._gateway(provider, task, system_prompt, user_prompt, api_key)
            if self.gateway_failure is None:
                return result
        return self._personal(task, system_prompt, user_prompt)

    def _gateway(self, provider, task, system_prompt, user_prompt, api_key):
        if provider != "claude" or self.credit_failure is None:
            try:
                result = generate(provider, task, system_prompt, user_prompt, api_key=api_key)
            except Exception as error:
                if _gateway_blocked:
                    raise
                if is_budget_exhausted(error):
                    self.gateway_failure = f"{'Claude' if provider == 'claude' else 'GPT'} {safe_error(error)}"
                    return None
                if provider != "claude" or not is_credit_exhausted(error):
                    raise
                self.credit_failure = safe_error(error)
            else:
                self._record(provider, (DIRECT_MODELS if _gateway_blocked else MODELS)[provider][task])
                return result
        try:
            result = _openai(MODELS["openai"][task], system_prompt, user_prompt, default_client("openai", api_key, max_retries=0), credit_fallback=True)
        except Exception as error:
            failure = f"Claude {self.credit_failure}; GPT {safe_error(error)}"
            if gpt_transient(error) and not gpt_permanent(error):
                self.gpt_transient_failures += 1
            else:
                self.gpt_transient_failures = 0
            if gpt_permanent(error) or self.gpt_transient_failures >= 3:
                self.gateway_failure = failure
                return None
            raise SafeFailure(failure) from None
        self.gpt_transient_failures = 0
        self._record("openai", MODELS["openai"][task])
        return result

    def _personal(self, task, system_prompt, user_prompt):
        model = MODELS["claude"][task]
        exits = 0
        for attempt in range(2):
            try:
                result = personal_claude.ask(model, system_prompt, user_prompt)
            except personal_claude.ClaudeUnavailable as error:
                raise RunStopped(f"{self.gateway_failure}; 개인 Claude {error}") from None
            except personal_claude.ClaudeError as error:
                failure = f"{self.gateway_failure}; 개인 Claude {error}"
                exits += isinstance(error, personal_claude.ClaudeExitError)
            else:
                self.personal_failures = 0
                self._record("claude", model)
                return result
        self.personal_failures += 1
        self.personal_exit_failures += exits == 2
        if self.personal_failures >= 3 or self.personal_exit_failures >= 2:
            raise RunStopped(failure)
        raise SafeFailure(failure)

    def _record(self, provider, model):
        self.used_models.setdefault(provider, set()).add(model)


def _call(provider, model, system_prompt, user_prompt, client):
    if provider == "claude":
        return _claude(model, system_prompt, user_prompt, client)
    return _openai(model, system_prompt, user_prompt, client)


def _claude(model, system_prompt, user_prompt, client):
    # 재시도(429, 5xx, 연결 오류)는 SDK가 기본으로 처리한다.
    response = client.messages.create(
        model=model,
        max_tokens=16000,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
    )
    if response.stop_reason == "refusal":
        category = getattr(response.stop_details, "category", None)
        raise RefusalError(category)
    return "".join(block.text for block in response.content if block.type == "text")


def _openai(model, system_prompt, user_prompt, client, credit_fallback=False):
    # 게이트웨이 안내가 Responses API 기준이라 Chat Completions 대신 이것을 쓴다.
    backoff_time = 10
    for attempt in range(RETRIES + 1):
        try:
            response = client.responses.create(model=model, instructions=system_prompt, input=user_prompt)
            return response.output_text
        except Exception as e:
            if attempt == RETRIES or is_budget_exhausted(e):
                raise
            if credit_fallback:
                if gpt_permanent(e) or isinstance(e, openai.APITimeoutError) or not gpt_transient(e):
                    raise
            elif is_gateway_blocked(e):
                raise
            delay = 2 ** attempt if isinstance(e, openai.APIConnectionError) else backoff_time
            backoff_time *= 1.5
            print(f"{safe_error(e)}. Retrying in {delay} seconds...")
            time.sleep(delay)
