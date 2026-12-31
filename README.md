# 증권사 리포트 요약 봇

네이버 증권에 올라온 그날의 종목 리포트를 AI로 요약해 텔레그램으로 보내고, 요약본을 날짜별 폴더에 저장합니다.

<!-- latest-report:start -->
최신 리포트: [2026.12.30 리포트](2026/12/30/README.md)
<!-- latest-report:end -->

## 하는 일
평일 오후 1시(KST)에 GitHub Actions가 아래 순서로 돌립니다.

1. 네이버 증권 리서치 API에서 그날 발행된 종목 리포트 목록을 받습니다.
2. 리포트마다 네이버가 붙인 짧은 요약과 PDF에서 뽑은 글자를 함께 AI에게 넘겨 요약을 받습니다. PDF가 이미지라 글자가 거의 나오지 않으면 AI는 사실상 네이버 요약만 보고 씁니다.
3. 요약 전체를 다시 AI에게 넘겨 그날의 시장 인사이트를 받습니다.
4. `연/월/일/README.md`에 인사이트와 종목별 요약을 저장하고 커밋합니다.
5. 텔레그램으로 인사이트, 종목별 두 줄 목록(투자의견·목표주가·증권사), 상세 요약 링크를 보냅니다.

작업이 실패하면 텔레그램으로 실패 알림과 실행 로그 링크가 갑니다. 그날 수집한 리포트가 0건이어도 실패로 끝나므로(수집이 조용히 끊긴 것을 알기 위해서입니다), 평일 증시 휴장일에는 이 알림이 한 번 옵니다. 텔레그램 발송만 실패해도 요약본은 커밋됩니다.

## 설정
저장소 Settings → Secrets and variables → Actions에서 등록합니다.

| 종류 | 이름 | 값 |
| --- | --- | --- |
| Secret | `TAPLY_API_KEY` | TAPLY AI 게이트웨이 개인 키 (Claude·OpenAI 공용) |
| Secret | `ANTHROPIC_API_KEY`, `OPEN_API_KEY` | (선택) 게이트웨이가 막혔을 때 제공사 API를 직접 부르는 키 |
| Secret | `TELEGRAM_BOT_TOKEN` | @BotFather에서 만든 봇 토큰 |
| Secret | `TELEGRAM_CHAT_ID` | 봇에게 아무 메시지나 보낸 뒤 `https://api.telegram.org/bot<토큰>/getUpdates`에서 확인한 `chat.id` |
| Variable | `AI_PROVIDER` | `claude` 또는 `openai`. 없으면 `openai`. Claude 크레딧이 소진되면 그 회차의 나머지 요청은 게이트웨이 GPT로, 게이트웨이 예산까지 소진되면 개인 Claude로 전환 |

Claude와 OpenAI 모두 TAPLY 게이트웨이(`https://api.songseungwoon.com`)를 거쳐 부릅니다. 주소는 `llm.py`의 `GATEWAY_BASE_URL`에 있습니다. 게이트웨이 앞 Cloudflare가 Actions 러너 IP에 봇 챌린지를 돌려주거나 연결이 안 되면, 직접 호출용 키가 등록된 경우에 한해 그 실행은 제공사 API를 직접 부릅니다(OpenAI는 이때 gpt-5-mini·gpt-5). 포크한 저장소라면 Actions 탭에서 워크플로를 한 번 켜야 스케줄이 돕니다.

## 요약 AI
| `AI_PROVIDER` | 리포트별 요약 | 시장 인사이트 |
| --- | --- | --- |
| `claude` | claude-haiku-5-5 | claude-haiku-5-5 |
| `openai` | gpt-6-luna | gpt-6.2-sol |

- 한 번만 다른 AI로 돌리는 방법은 [수동 실행](#수동-실행)을 봅니다.
- 모델은 `llm.py`의 `MODELS`에서 바꿉니다.
- 2026-10-30 실행 기준으로 리포트 121건을 처리하는 데 약 27분 걸렸습니다.

게이트웨이가 `budget_exhausted`를 돌려주거나, Claude 크레딧 소진 뒤 GPT도 막히면(인증·결제 오류, 연속 세 건의 일시 오류) 그 회차의 남은 요청은 이 컴퓨터에 로그인된 `claude` CLI로 보냅니다. 이미 끝난 종목은 다시 요약하지 않습니다. CLI는 도구와 설정을 끈 채 빈 임시 폴더에서 실행하고, 리포트에 적힌 파일 경로가 첨부되지 않도록 입력의 `@`를 `＠`로 바꿉니다. 종목 하나가 실패하면 한 번 더 시도하고, 그래도 안 되면 그 종목만 빼고 계속합니다. CLI가 없거나, 로그인이 풀렸거나, 사용 한도에 걸리면 끝난 종목이 있어도 저장과 발송 없이 회차가 실패합니다. 재시도까지 CLI 종료 오류로 끝난 종목이 둘이 되거나(연속이 아니어도), 이유와 관계없이 세 종목이 연속 실패할 때도 같습니다. 요약을 모두 마친 뒤 인사이트만 실패하면 인사이트를 빼고 게시합니다.

## 로컬 실행
Python 3.12를 씁니다. 버전은 `.python-version`에 적혀 있고, Actions도 같은 버전으로 돕니다.

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest -q
AI_PROVIDER=claude TAPLY_API_KEY=... TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... .venv/bin/python scrap_and_summary.py
```
텔레그램 값을 빼면 발송 없이 요약 파일만 만듭니다.

## 수동 실행
Actions → Scraper & Summary → Run workflow에서 아래 입력을 정합니다. 비워 두면 괄호 안의 값을 씁니다.

| 입력 | 뜻 |
| --- | --- |
| `provider` | 요약에 쓸 AI (`AI_PROVIDER` 변수, 그것도 없으면 `openai`) |
| `date` | 요약할 날짜 `YYYY-MM-DD` (가장 최근 예약 실행일, KST 13:00 기준) |

지난 날짜를 다시 요약하려면 `date`에 그 날짜를 적습니다. 로컬에서는 `--date` 인자나 `REPORT_DATE` 환경 변수로 같은 값을 넘깁니다.

## 문제 해결
| 로그나 증상 | 뜻과 할 일 |
| --- | --- |
| `No reports found for ...` | 그날 수집한 리포트가 0건이라 실패로 끝났습니다. 증시 휴장일이면 정상입니다. 평일이면 네이버 리서치 API가 바뀌었는지 `naver_research.py`를 확인합니다. |
| `✗ Summary failed for ...` | 그 리포트 하나만 건너뛰고 나머지는 계속 처리합니다. 여러 건이면 `TAPLY_API_KEY`와 모델 접근 권한을 확인합니다. |
| `All summaries failed` | 리포트 요약이 전부 실패해 요약 파일을 만들지 않고 실패로 끝났습니다. API 키와 모델 접근 권한을 확인합니다. |
| `Summaries incomplete. ...` | 일부 종목을 요약한 뒤 개인 Claude를 쓸 수 없거나 실패가 거듭돼, 저장과 발송 없이 실패로 끝났습니다. 뒤에 적힌 원인을 해결하고 다시 실행합니다. |
| `Claude HTTP ...; GPT ...; 개인 Claude ...` | 시도한 경로와 각 실패 상태를 순서대로 보여 줍니다. 개인 Claude가 `로그인 필요`면 터미널에서 `claude`에 로그인하고, `사용 한도`면 한도가 풀린 뒤 다시 실행합니다. |
| `Gateway blocked` | 게이트웨이 앞 Cloudflare가 막아 제공사 API로 넘어간 것입니다. 직접 호출 키(`ANTHROPIC_API_KEY` 또는 `OPEN_API_KEY`)가 없으면 그 실행은 실패합니다. |
| `Failed to generate market insight` | 시장 인사이트만 빠집니다. 요약은 인사이트 없이 저장되고 발송됩니다. |
| 요약은 커밋됐는데 텔레그램이 안 옴 | 발송은 최대 4번 시도합니다(429·5xx·타임아웃·연결 오류에 재시도). 그래도 실패하면 실패 알림이 가고, 요약본은 그대로 남습니다. `TELEGRAM_BOT_TOKEN`과 `TELEGRAM_CHAT_ID`를 확인합니다. |

## 파일
| 파일 | 역할 |
| --- | --- |
| `scrap_and_summary.py` | 수집, 요약, 저장, 발송을 잇는 진입점 |
| `naver_research.py` | 네이버 증권 리서치 API 호출 |
| `llm.py` | Claude·OpenAI 호출과 대체 경로 전환 |
| `personal_claude.py` | 게이트웨이를 쓸 수 없을 때 개인 Claude CLI 호출 |
| `telegram_notify.py` | 텔레그램 메시지 만들기와 발송 |
| `report_index.py` | 이 README의 최신 리포트 링크 갱신 |
| `prompt.txt`, `insight_prompt.txt` | 요약·인사이트 프롬프트 |
| `.github/workflows/python-app.yml` | 평일 13:00(KST) 스케줄, 실행·커밋·실패 알림 단계 |
| `tests/` | pytest 테스트. CI가 `python -m pytest -q`로 돌립니다 |

변경 이력은 [0_PROJECT.md](0_PROJECT.md)에 있습니다.
