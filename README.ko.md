# moni_token

[English](README.md) · **한국어**

**moni_token은 LLM을 한 번도 부르지 않는, 그래서 토큰을 전혀 쓰지 않는 Claude Code 사용량 모니터입니다.** 내 PC에
있는 Claude Code 로그만 읽습니다. 5시간·주간 한도 %를 평소 범위와 나란히 보여 주고, 사용량이 튈 때마다 어느 세션이
어떤 패턴으로 그랬는지, 얼마나 아낄 수 있었는지를 규칙으로 찾아 설명합니다. 실시간 에이전트 지도에서는 메인 세션과
서브에이전트가 소스 트리의 어디서 일하는지 보이고, 실행 중인 서브에이전트에는 진행률 예측이 붙습니다. 그 예측이 얼마나
맞았는지도 스스로 채점합니다. PC 밖으로 나가는 것은 없습니다.

## 빠른 시작

Python 3.12 이상과 [uv](https://docs.astral.sh/uv/)가 필요합니다(자세한 내용은 [설치](#설치)).

Claude Code 플러그인으로 설치하려면 Claude Code 안에서:

```text
/plugin marketplace add reddol18/moni_token
/plugin install moni-token@moni-token
/moni-token:install-task      # 2분마다 수집, 로그인할 때 페이지 서버 시작
/moni-token:statusline        # 선택: 상태줄에서 실제 한도 %를 기록
/moni-token:usage             # 또는 /moni-token:map
```

또는 저장소를 받아서:

```powershell
git clone https://github.com/reddol18/moni_token.git; cd moni_token; uv sync
uv run moni-token collect     # 기존 Claude Code 로그를 ~/.moni_token/usage.db로 읽어 들임
uv run moni-token map         # http://127.0.0.1:4990/ 에서 사용량 화면, 에이전트 지도, 예측 정확도
```

화면은 영어와 한국어를 지원합니다. 페이지 주소의 `?lang=ko|en`, CLI의 `--lang`, `~/.moni_token/config.toml`의
`lang = "ko"` 중 하나로 고르고, 아무것도 없으면 OS 로캘을 따릅니다. 페이지 머리줄의 전환 버튼으로도 바꿀 수 있습니다
([언어 추가하기](#언어-추가하기) 참고).

---

> "별로 한 것도 없는데 왜 50분 만에 Claude 한도가 5%나 빠졌지?"

moni_token은 Claude Code의 로컬 로그를 읽어서 이 질문에 답합니다. 한도 사용률이 갑자기 오르면 **어느 세션** 때문인지,
**어떤 패턴**이었는지(긴 대화에서 도구를 계속 호출, 오래 쉰 큰 세션을 이어 쓰기, 여러 세션을 동시에 돌리기 등),
다르게 했다면 **얼마나 아낄 수 있었는지** 알려 줍니다.

하는 일은 세 가지입니다.

1. **급상승 설명** — 한도 %의 시간 추이와 급상승 사건, 원인, 절약 가능량을 담은 정적 대시보드(2분마다 갱신,
   데스크톱 알림).
2. **진행 중 경고** — Claude Code 상태줄 앞에 `⚠ +4.0%p · 원인` 경고를 붙입니다.
   [claude-hud](https://github.com/jarrodwatts/claude-hud)를 쓰면 그 줄 앞에 붙습니다.
3. **에이전트 위치 표시** — 메인 세션과 서브에이전트가 프로젝트의 실제 소스 트리, 건드린 UI(HTML 페이지·웹 라우트·데스크톱 창), 계약 문서의 기능 중
   어디서 일하는지 보여 주는 실시간 지도.

원칙:

- **LLM을 부르지 않습니다.** 토큰을 아끼려는 도구가 토큰을 쓰면 안 되니까요. 판정은 모두 정해진 규칙으로 하고,
  설명 문장은 템플릿으로 만듭니다.
- **PC 밖으로 아무것도 보내지 않습니다.** 네트워크를 쓰지 않습니다. 대시보드는 HTML 파일이고, 에이전트 지도는
  127.0.0.1에서만 열립니다. 예외는 하나, 기본으로 꺼져 있고 직접 켜야 하는 [상태줄의 AWS 비용](#선택-상태줄에-aws-비용)입니다.
  무료 읽기 전용 AWS CLI 호출로 내 AWS 청구액을 읽고, 로컬 데이터는 보내지 않습니다([ADR-0008](docs/adr/0008-aws-cost-free-apis.md)).
- **대화 내용을 저장하지 않습니다.** 숫자(토큰·시각·호출 수)와 메타데이터(세션 id, 프로젝트 폴더 이름, 모델,
  도구 이름, 크기, 도구가 다룬 프로젝트 기준 상대 경로 — [ADR-0004](docs/adr/0004-agent-map-paths-and-server.md))만 남깁니다.
- **로그는 읽기만 합니다.** Claude Code의 파일을 고치거나 지우지 않습니다.

![moni_token 대시보드](docs/img/ko/dashboard.png)

<sub>합성 데모 데이터(`scripts/demo_report.py --lang ko`)로 찍은 화면입니다.
어두운 테마: [docs/img/ko/dashboard-dark.png](docs/img/ko/dashboard-dark.png) — OS 설정을 따르고, ◐ 버튼으로 바꿀 수 있습니다.</sub>

차트는 저장소에 함께 들어 있는 [uPlot](https://github.com/leeoniya/uPlot)으로 그립니다. 끌어서 확대하고 더블클릭으로
되돌리며, 5시간·주간 차트의 커서가 함께 움직이고, 빨간 급상승 띠를 누르면 그 사건이 열립니다.

## 화면에서 볼 수 있는 것

| 영역 | 알 수 있는 것 |
|---|---|
| 맨 위 카드 | 현재 5시간·주간 한도 사용률(%), 초기화 시각, 최근 24시간 급상승 건수 |
| 절약 요약 | 이번 주에 원인별로 몇 %p를 아낄 수 있었는지, 대안(예: "새 세션으로 시작")과 함께 |
| 큰 덩어리 전달 | 결론 대신 원문(파일 전체, 긴 명령 출력)을 그대로 넘긴 횟수와, 그걸 컨텍스트에 끌고 다닌 비용(프로젝트별) |
| 한도 그래프 | 시간에 따른 한도 %. 실선은 실측(Claude Code 상태줄 값), 점선은 로그로 추정한 값. 빨간 띠는 급상승 사건 |
| 급상승 사건 | 사건마다 원인. 행을 누르면 프로젝트별 점유율, 근거 수치, 그 구간의 호출 타임라인이 열림 |

![사건 상세](docs/img/ko/event-detail.png)

### 알아내는 원인

| 원인 | 판정 근거 | 권고 예 |
|---|---|---|
| 긴 대화 × 잦은 호출 | 호출마다 큰 컨텍스트를 캐시에서 다시 읽고, 구간 안 호출 수가 많음 | `/compact` 하거나 새 세션에서 이어가기, 반복 작업은 스크립트로 묶기 |
| 공백 후 재개(캐시 만료) | 캐시 유효시간보다 오래 쉰 뒤 첫 호출이 대화 전체를 캐시에 다시 씀 | 오래 쉰 큰 세션은 이어 쓰지 말고 새 세션으로 시작 |
| 서브에이전트·병렬 세션 | 같은 구간에 여러 세션·사이드체인이 동시에 활동 | 동시에 돌리는 수를 줄이거나 순서대로 실행 |
| 캐시 미스 | 세션 도중 캐시 쓰기가 급증 | 작업 중 모델·설정 전환 줄이기 |
| 큰 입력 | 이미지·큰 파일을 읽은 직후 컨텍스트 급증 | 필요한 부분만 읽고, 원문은 파일로 넘기기 |
| 웹 조사 다수 | WebSearch·WebFetch 호출 집중 | 조사 범위를 좁히고 요약만 남기기 |
| 출력 폭주 | output 토큰 비중이 비정상적으로 큼 | 긴 결과물은 파일로 쓰게 하고 출력 길이 제한 |

원인과 근거 수치는 로그에서 확인한 사실이고, 해석에는 "추정"이라고 표시합니다.

### 부가기능 (선택, 기본은 꺼짐)

본 기능은 로컬 로그만 읽습니다. 아래 부가기능은 켰을 때만(LangGraph 상황판은 그래프를 등록했을 때만) 동작하며, 읽기 전용입니다. 로컬 데이터는 어디에도 보내지 않습니다.

| 부가기능 | 보이는 곳 | 하는 일 |
|---|---|---|
| [AWS 비용](#선택-상태줄에-aws-비용) | 상태줄, 사용량 페이지 카드 | 이번 달 누적 예상 비용과 예측치. 무료 AWS CLI 호출 3종만 사용하고 유료 API는 코드에서 막음 |
| [GitHub 트래픽](#선택-github-트래픽) | 별도 `/github` 페이지 | 공개 저장소(비공개는 선택)의 일별 조회·클론, 상위 유입 경로·페이지, 스타·포크를 하루 한 번 Mnemento에 쌓아, GitHub의 14일 보관 기간이 지나도 추이를 볼 수 있음 |
| [프롬프트 기록](#선택-프롬프트-기록) | 별도 `/prompts` 페이지, `prompts` CLI | 내 프롬프트와 Claude Code의 세션 제목·압축 요약·PR 링크를 로컬에 저장(덧붙이기만, 비밀값 가림)하고 다음 프롬프트까지의 토큰·도구 호출을 붙여 검색·필터·차트로 보여 줌 |
| [LangGraph 상황판](#선택-langgraph-상황판) | `/lg` 페이지, `lg pending` CLI | 각 프로젝트가 직접 실행하는 LangGraph 그래프의 주간 표·전체 그래프·대기 목록. SQLite 체크포인트에서 합의된 `board` 채널만 읽기 전용으로 읽고, 그래프를 실행하지 않음. 그래프를 등록하면 보임 |

## 기존 도구와의 차이

**사용량·비용 도구**

| 도구 | 잘하는 것 | moni_token이 더하는 것 |
|---|---|---|
| [ccusage](https://github.com/ryoppippi/ccusage) | 일·세션·5시간 구간별 토큰과 비용 집계 | 어떤 구간이 *왜* 비쌌는지 설명하고 사건으로 기록 |
| [Claude Code Usage Monitor](https://github.com/Maciek-roboblog/Claude-Code-Usage-Monitor) | 터미널 실시간 대시보드, 소모 속도, 한도 도달 예측 | 급상승을 세션과 패턴에 연결하고, 다르게 했을 때의 절약량 계산 |
| ccflare | 토큰·비용·속도 그래프를 보여 주는 로컬 웹 UI | 원인이 붙은 사건 목록과 호출 단위 타임라인 |
| [claude-hud](https://github.com/jarrodwatts/claude-hud) | 상태줄: 컨텍스트, 한도, 실행 중인 도구·에이전트, 할 일 | claude-hud 줄 앞에 원인이 붙은 급상승 경고(다시 만들지 않고 감싸서 씀) |
| [agents-observe](https://github.com/simple10/agents-observe) | 훅 이벤트를 로컬 웹 UI로: 서브에이전트 계층, 타임라인, 에이전트별 토큰 | 소스 트리·UI 페이지·계약 문서 기능 위의 위치 표시, 로그로 과거 세션도 읽음, Docker 불필요, 프롬프트·파일 내용 미저장 |

**진행률·남은 시간 도구** (각 도구가 직접 밝힌 내용 기준, 2026-11-13 확인. "밝히지 않음"은 페이지에 적혀 있지 않다는
뜻이지 "없다"는 뜻이 아닙니다)

| 도구 | 보여 주는 것 | 진행률·시간 추정 방식 | 모델 호출 | 자기 정확도 측정 | 5시간·주간 한도 | 실행 형태 |
|---|---|---|---|---|---|---|
| Claude Code 내장 서브에이전트 진행 요약 | 실행 중인 서브에이전트 줄에 붙는 짧은 상태 문구 | 모델이 서브에이전트 작업을 보고 씀 | 있음. 변경 기록에 "요청"으로 적혀 있고, 비용은 문서가 아니라 사용자 보고로만 나옴 | 없음 | 없음 | 내장. `CLAUDE_CODE_DISABLE_AGENT_PROGRESS_SUMMARIES=1`로 끔 |
| [claude-time-left](https://github.com/DJsluxx/claude-time-left) | 서브에이전트·긴 도구 호출·현재 턴의 경과·남은 시간·막대 | 같은 종류(`agent:Explore`, `tool:Bash`) 최근 20회의 중앙값. 기록이 없으면 기본값에 `(guess)` 표시 | 밝히지 않음 | 없음("over by …"만 표시) | 언급 없음 | 플러그인 창(대화 옆) |
| [claude-time-estimate](https://github.com/TomerBenShimol/claude-time-estimate) | 프롬프트 위 카운트다운, 백그라운드 에이전트 `sub-agents 2/5` | 할 일 목록이 있으면 완료 작업당 평균 시간 × 남은 작업 수. 없으면 지금보다 오래 걸린 과거 응답들의 중앙값(5건 이상 필요) | 없다고 설명, 네트워크 호출 없음 | 없음("대략적인 안내") | 언급 없음 | 모드(프롬프트 위 띠) |
| [claude-code-progress-board](https://github.com/ewxgwy1987/claude-code-progress-board) | 목표·작업·서브에이전트·워크플로·도구 활동별 막대와 남은 시간 | 같은 종류 최근 30회 소요 시간의 중앙값. % = 경과 ÷ 추정치, 끝나기 전엔 상한 | 타이머는 없음. 제목 없는 워크플로 에이전트 이름 짓기에만 Haiku 한 번(출력 120토큰 이하) | 없음("over estimate" 표시) | 언급 없음(별도 도구 안내) | 모드 창(터미널·데스크톱) |
| [progress-hud](https://github.com/jandro-es/progress-hud) | 서브에이전트·작업·셸·합계: ETA, 비용, 소모 속도, 컨텍스트, 사용 한도 구간 | 세션을 넘겨 쌓은 소요 시간, 시간 기반 막대, 작업 완료/전체 | 밝히지 않음(비용은 토큰 수로 계산) | 밝히지 않음 | 사용 한도 구간 표시 | 모드 창 + 한 줄 상태줄 |
| [task-progress-bar](https://github.com/PRAFULREDDYM/task-progress-bar) | 작업 완료율, 완료·진행·대기 수, 남은 시간 | 작업 파일 집계. 완료 간격의 지수이동평균(α 0.3) × 남은 작업 수 | 없음("토큰 소비 없음") | 없음 | 없음 | 상태줄 + `PostToolUse` 훅, CLI |
| [claude-code-agent-status](https://github.com/hg913488/claude-code-agent-status) | 메인 + 서브에이전트 최대 12개의 현재 동작·진행률·모델·경과 | 할 일 목록이 있으면 완료/전체, 없으면 단계 기반 추정(최대 90%) | 밝히지 않음("프롬프트에 아무것도 더하지 않음") | 밝히지 않음 | 언급 없음 | 모드 패널(`/agent-status`) |
| [savvy-progress](https://claude-mods.com/savvy-progress/) | 모든 서브에이전트의 작업·모델·effort·컨텍스트·비용·경과 | 개수만 셈: 계획된 작업(savvy-flow 사용 시)과 작업자가 보고한 단계. 예측은 없음 | 모델 호출 없음. 프롬프트에 짧은 도구 설명이 붙음 | 없음 | 없음 | 모드 패널 + 프롬프트 위 막대 |
| **moni_token** | 한도 %와 평소선, 급상승 원인, 에이전트 지도, 파일별 토큰 비용 | 같은 `agentType`으로 지금만큼 진행했던 완료 실행 10건 이상과 비교해 호출 수·시간·남은 5시간 %p의 P50/P85 | 없음 | 있음: `/accuracy` 페이지, `moni-token forecast` 재현 | 둘 다, 평소선과 함께 | 로컬 웹 페이지 + 상태줄 경고 |

- **내장 진행 요약.** 공식 [변경 기록](https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md)(2.1.323)에는
  `CLAUDE_CODE_DISABLE_AGENT_PROGRESS_SUMMARIES=1`이 "서브에이전트 진행 요약과 그것을 쓰는 요청"을 끈다고 적혀 있습니다.
  이 변수는 2.1.318부터 있었지만, 2026-11-13 기준 [환경 변수 문서](https://code.claude.com/docs/en/env-vars)에는 아직
  없습니다. 비용은 공식 수치가 아니라 사용자 보고입니다.
  [한 측정](https://bestagent.dev/claude-code-background-agent-labels-cost-2026)에서는 Haiku가 문구를 쓸 때 세션 비용의
  0.1~0.2%였고, 텔레메트리를 끄자 에이전트 컨텍스트 전체가 메인 모델로 가서 약 19%까지 올랐습니다. 15~20%라는 보고도
  있습니다. moni_token은 이 문구를 대신하지 않습니다. 켜 두든 끄든 실제로 쓴 양을 기록할 뿐입니다.
- **다른 도구가 나은 점.** 위 도구 대부분은 Claude Code 안의 창·띠·상태줄로 돌아가서 터미널을 떠나지 않고 진행 상황을
  볼 수 있습니다. moni_token의 지도와 예측은 로컬 웹 페이지에 있고, 상태줄에는 급상승 경고만 나옵니다.
  claude-time-estimate, task-progress-bar, claude-code-agent-status는 Claude의 할 일 목록(`TaskCreate` / `TodoWrite`)으로
  진행률을 셉니다. moni_token은 이 목록을 쓰지 않고, 계약 문서의 체크리스트만 봅니다. progress-hud는 셸 명령과
  에이전트별 비용까지 보여 주고, claude-time-left와 progress-board는 도구 호출과 메인 턴의 시간도 잽니다.
- **moni_token이 다른 점.** 예측은 서브에이전트만 합니다(메인 에이전트는 예측 없음). 단위도 분만이 아니라 호출 수·분·5시간
  %p이고, 지금까지 얼마나 진행했는지를 조건으로 겁니다. 자기 예측을 채점해 보여 주는(`/accuracy`) 도구는 이 표에서
  moni_token뿐입니다. 위 진행률 도구 중 예측을 5시간·주간 한도와 잇는 도구는 없습니다. progress-hud가 한도 구간을 보여
  주지만 그 한도에 대한 예측은 하지 않습니다.
- **기록이 쌓이기 전.** moni_token은 비교할 과거 실행이 10건은 있어야 예측을 보여 줍니다. claude-time-estimate는 에이전트
  1건, 턴 5건이면 되고, claude-time-left와 progress-board는 기본값으로 시작하거나 "no estimate yet"을 띄웁니다.
- **토큰 사용.** moni_token, task-progress-bar, claude-time-estimate는 모델을 부르지 않는다고 설명합니다. progress-board는
  한 경우에만 Haiku를 짧게 한 번 부르고, savvy-progress는 프롬프트에 짧은 도구 설명이 붙습니다. claude-time-left,
  progress-hud, claude-code-agent-status는 이 점을 밝히지 않습니다.
- **라이선스.** claude-time-estimate만 페이지에 라이선스가 없고, 나머지는 모두 MIT입니다.

moni_token은 이 도구들을 대체하려는 게 아닙니다. 합계는 ccusage, 실시간 HUD는 claude-hud로 보고, 숫자가 이상하거나
에이전트가 어디서 일하는지 보고 싶을 때 moni_token을 쓰면 됩니다.

<details>
<summary>출처 (2026-11-13 확인)</summary>

공식(Anthropic):
- [Claude Code 변경 기록](https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md): 진행 요약에 관한
  2.1.318, 2.1.321, 2.1.323 항목
- [환경 변수 문서](https://code.claude.com/docs/en/env-vars): `CLAUDE_CODE_DISABLE_AGENT_PROGRESS_SUMMARIES` 항목 없음
- [서브에이전트 문서](https://code.claude.com/docs/en/sub-agents): 진행 요약에 관한 절 없음

커뮤니티 보고(공식 아님):
- [bestagent.dev](https://bestagent.dev/claude-code-background-agent-labels-cost-2026): PC 한 대에서 잰 값. Haiku 문구
  0.1~0.2%, 텔레메트리를 끄면 약 19%
- [wmedia.es](https://wmedia.es/en/tips/claude-code-background-agents-status-cost): 세션 하나를 `--debug-file`로 잰 값
  (예전 방식에서 출력 14토큰에 입력 약 50k토큰)
- [flamerix-ai gist](https://gist.github.com/flamerix-ai/c3905705cc4205e5de3011fa2e74efce): 한 팀 지출의 16.4%
  (bestagent.dev 인용)
- [Hacker News 글타래](https://news.ycombinator.com/item?id=50284255): Anthropic 엔지니어의 답이라고 전해지는 내용
  (bestagent.dev 인용)

도구: 위 표에 링크한 각 도구의 README나 페이지. 사용량·비용 도구 표는 이전에 쓴 것이고 2026-11-13에 다시 확인하지
않았습니다.

</details>

## 설치

필요한 것: Python 3.12 이상, [uv](https://docs.astral.sh/uv/). Windows 10/11에서 개발하고 쓰고 있습니다. 코드에
macOS(`osascript`)·Linux(`notify-send`) 알림 경로가 있지만 시험해 보지 않았고, 아래 설정 명령은 Windows 기준입니다.

설치 방법은 두 가지입니다. Claude Code 플러그인으로 설치하거나, 저장소를 받아 `uv`로 실행합니다. 어느 쪽이든 같은 코드를
쓰고, 데이터도 같은 `~/.moni_token/`에 쌓입니다.

### Claude Code 플러그인

Claude Code(2.1 이상) 안에서:

```text
/plugin marketplace add reddol18/moni_token
/plugin install moni-token@moni-token
```

터미널에서는 `claude plugin marketplace add reddol18/moni_token`, `claude plugin install moni-token@moni-token`로
같은 일을 합니다. 플러그인을 설치하면 명령 네 개가 생깁니다.

| 명령 | 하는 일 |
|---|---|
| `/moni-token:install-task` | 작업 스케줄러에 작업을 등록합니다(Windows). `check`를 2분마다 돌리고, 로그인할 때 페이지 서버를 시작합니다. 인자: `no-map`, `no-battery`, `interval N`, `remove` |
| `/moni-token:statusline` | `~/.claude/settings.json`에 상태줄 기록기를 넣습니다(아래 설명). 바뀔 내용을 먼저 보여 주고, 쓰기 전에 확인을 받습니다. `remove`로 되돌립니다 |
| `/moni-token:usage` | 현재 5시간 구간을 보여 주고 사용량 페이지 http://127.0.0.1:4990/usage 를 엽니다 |
| `/moni-token:map` | 실시간 에이전트 지도 http://127.0.0.1:4990/ 을 엽니다 |

`/moni-token:usage`와 `/moni-token:map`은 페이지 서버가 꺼져 있으면 켭니다.

동작 방식과 그 이유:

- 명령은 `uv run --project <플러그인 폴더> moni-token …`으로 실행됩니다. 그래서 PATH에 `uv`가 있어야 합니다. 처음
  실행할 때 uv가 패키지를 빌드합니다. 이때 Python 3.12 이상과 빌드 도구가 캐시에 없으면 내려받을 수 있습니다. 그 뒤로는
  아무것도 내려받지 않습니다.
- **플러그인은 메인 상태줄을 직접 설정할 수 없습니다.** Claude Code는 `statusLine`을 사용자 설정 파일에서만 읽습니다.
  그래서 `/moni-token:statusline`이 moni_token 자체 코드로 `~/.claude/settings.json`을 고칩니다. 고치기 전에 같은 폴더에
  시각이 붙은 백업을 만들고, 경로는 슬래시(`/`)로 씁니다. 이미 쓰는 상태줄(예: claude-hud)이 있으면 `--wrap`으로 그대로
  살립니다.
- 플러그인 폴더 경로에는 버전이 들어갑니다(`~/.claude/plugins/cache/moni-token/moni-token/<버전>/`). 업데이트하면 옛
  버전 폴더는 14일 뒤에 지워집니다. 그래서 상태줄, 예약 작업, 페이지 서버는 이 폴더에서 돌지 않습니다.
  `/moni-token:statusline`과 `/moni-token:install-task`가 `~/.moni_token/venv`에 따로 설치한 사본에서 돕니다
  ([ADR-0009](docs/adr/0009-claude-code-plugin.md)). **플러그인을 업데이트한 뒤에는 이 두 명령 중 하나를 한 번 다시
  실행해** 사본을 새로 고치세요. 사본이 오래되면 페이지 명령이 알려 줍니다.
- 플러그인을 제거해도 예약 작업, 상태줄 설정, `~/.moni_token/`은 남습니다. 제거하기 전에
  `/moni-token:install-task remove`와 `/moni-token:statusline remove`를 실행하세요. 데이터까지 지우려면
  `~/.moni_token/`을 지우면 됩니다.

지금까지는 Windows에서만 확인했습니다(Windows 10, Claude Code 2.1.332). macOS와 Linux는 시험해 보지 않았습니다.
`install-task`는 Windows 전용입니다(cron이나 launchd로 `moni-token check`를 돌리세요). 상태줄 설정과 페이지 명령은
macOS·Linux에서도 동작하도록 만들었지만 시험하지 않았습니다.

### 저장소를 받아서 (uv)

```powershell
git clone https://github.com/reddol18/moni_token.git
cd moni_token
uv sync
uv run moni-token collect     # 처음 한 번은 기존 로그 전체를 ~/.moni_token/usage.db로 읽어 들임
uv run moni-token report      # ~/.moni_token/report.html 생성
start $HOME\.moni_token\report.html
```

한 번 보는 것은 여기까지면 됩니다. 아래는 자동으로 돌게 하는 설정입니다.

### 1. 2분마다 갱신 (권장)

`check`는 새 로그를 읽고, 새 급상승이 있으면 데스크톱 알림을 띄우고, 리포트를 다시 씁니다. 1초 정도 걸립니다.
Windows 작업 스케줄러에 등록하세요(플러그인이라면 `/moni-token:install-task`).

```powershell
uv run moni-token install-task                 # 2분마다, 배터리 사용 중에도 실행
uv run moni-token install-task --no-battery    # 배터리 사용 중에는 쉼
uv run moni-token install-task --map           # 에이전트 지도 서버도 로그인할 때(그리고 지금) 시작
uv run moni-token uninstall-task               # 둘 다 해제
```

로그인해 있는 동안만 돕니다. `install-task`를 다시 실행하면 기존 작업을 바꾸므로, 배터리 옵션은 언제든 전환할 수 있습니다.

### 2. 상태줄 기록기 (권장)

Claude Code는 상태줄 명령에 실제 한도 %를 넘겨 줍니다. moni_token은 그 숫자만 기록해서 그래프의 실선(실측)을 그리고,
추정값도 자동으로 보정합니다. 플러그인이라면 `/moni-token:statusline`이 대신 해 줍니다. 직접 하려면
`~/.claude/settings.json`에 다음을 추가하세요.

```json
"statusLine": {
  "type": "command",
  "command": "C:/path/to/moni_token/.venv/Scripts/moni-token-statusline.exe"
}
```

경로는 반드시 슬래시(`/`)로 쓰세요. Windows에서 Claude Code는 이 명령을 Git Bash로 실행하는데, Git Bash가 역슬래시를
지워 버려서 `C:\\path\\...`로 쓰면 아무 오류 없이 실행되지 않습니다.

상태줄에는 `5h 12% ~15:06 · ctx 40%` 같은 내용이 나옵니다. 이미 쓰는 상태줄 명령이 있으면 그대로 두고 감싸면 됩니다:
`moni-token-statusline.exe --wrap "<기존 명령>"`. 기록은 다음에 새로 여는 Claude Code 세션부터 쌓입니다.

급상승이 진행되는 동안에는 상태줄 맨 앞에 `⚠ +4.0%p · 공백 후 재개(캐시 만료)` 같은 짧은 경고가 붙습니다. 마지막
`check` 결과에서 가져오며, `realert_min`이 지나면 사라집니다.

**[claude-hud](https://github.com/jarrodwatts/claude-hud)와 함께 쓰기.** moni_token은 HUD 전체를 만들지 않습니다.
claude-hud를 쓴다면 상태줄 명령은 moni_token으로 두고 claude-hud 명령을 감싸세요. 그러면 한도 숫자가 계속 기록되고,
경고는 claude-hud 줄 앞에 붙습니다.

```json
"statusLine": {
  "type": "command",
  "command": "C:/path/to/moni_token/.venv/Scripts/moni-token-statusline.exe --wrap \"<claude-hud 명령>\""
}
```

claude-hud의 `/hud` 설정은 `statusLine`에 자기 명령을 써 넣습니다. 그 뒤에 그 명령을 `--wrap` 안으로 옮기면 됩니다.
Windows(Git Bash)에서는 `--wrap "C:\Users\<사용자>\.claude\plugins\claude-hud\statusline.cmd"`입니다. 따옴표 안에서는
역슬래시를 써도 됩니다.

### 3. 상태줄 없이: `/usage` 값을 직접 입력

Claude Code에서 `/usage`를 열고 보이는 숫자를 넣으세요.

```powershell
uv run moni-token observe --session 49 --session-reset "2026-10-07 02:30" --week 7 --week-reset "2026-10-13 18:00"
```

한 번만 넣어도 추정선이 그려지고, 여러 번 넣을수록 정확해집니다.

## 실시간 에이전트 지도

```powershell
uv run moni-token map          # http://127.0.0.1:4990/
```

![실시간 에이전트 지도](docs/img/ko/agent-map.png)

<sub>합성 데모 데이터(`scripts/demo_report.py`)로 한 시점에 멈춰 찍은 지도입니다. 서브에이전트(general-purpose)와 main이 실행 중이고, main에는 "진행 예측: main 미지원"이 표시됩니다. 빨간 파일은 수정된 파일이고, 옆 숫자는 파일별 토큰 비용입니다. Grep 검색 범위는 타임라인에서 속이 빈 칸, 트리에서 점선 폴더와 속이 빈 점으로 나옵니다. "작업 중인 UI"에는 읽거나 고친 HTML 페이지 두 개만 나옵니다.</sub>

메인 세션과 서브에이전트가 지금 프로젝트의 어디서 일하는지 보여 줍니다.

- **에이전트 타임라인**: 고른 기간 동안 에이전트마다 한 줄, 도구 호출마다 한 칸을 그립니다. 칸 색은 종류(읽기·검색·수정·
  실행·웹·하위 에이전트·MCP. Grep/Glob 검색은 테두리만 있는 칸)이고, 칸을 누르면 그 파일을 트리에서 보여 줍니다. 눈금선은 딱 떨어지는 시각(5·15·30분 간격)에
  있어서 칸과 함께 흘러가고, 칸에 마우스를 올리면 초 단위 시각이 보입니다.
- **일시정지**: `⏸ 일시정지` 버튼(또는 스페이스바)으로 모든 패널을 그 순간에 멈춥니다. 멈춘 채로 마우스 올리기, 트리로
  이동, 검색, 기간·프로젝트 변경이 그 시점 기준으로 동작하고, ◀ ▶로 1분씩 이동하며, `이 시점 링크`는 그 시점 주소
  (`?at=…&project=…&window=…`)입니다. `▶ 실시간`으로 돌아갑니다. `?paused=1`로 열면 멈춘 상태로 시작합니다.
- **소스 트리**: 실제 디렉토리 트리입니다. 기간 안에 에이전트가 읽거나 고친 파일은 굵게(고친 파일은 빨강) 표시하고,
  막대로 파일·폴더를 다룬 횟수를, 테두리 점으로 실행 중인 에이전트의 지금 위치를 보여 줍니다.
  Grep/Glob의 검색 범위이기만 했던 폴더(또는 파일)는 점선 밑줄과 속이 빈 점으로 따로 그립니다(툴팁:
  `Grep 검색 범위 · main · 23:25:19`). 검색은 그 폴더에서 일한 것이 아니므로 굵게 하지 않고, 막대 횟수와 지금 위치에도
  넣지 않으며, 그 아래 파일도 표시하지 않습니다. 트리 위에 범례가 있습니다. 큰 폴더는 200개까지만
  보이고, 다룬 파일은 항상 보입니다. 검색 칸으로 트리를 거를 수 있습니다.
  다룬 파일 옆에는 **토큰을 얼마나 잡아먹었는지**가 붙습니다. 예: `9k ×65 → 352k` — 그 파일을 읽은 결과가 컨텍스트에
  9k 토큰을 더했고, 이후 65번의 호출이 다시 읽어서 대화가 352k 토큰을 끌고 다녔다는 뜻입니다(보정이 있으면 5시간 한도
  ≈%p도 표시). 폴더는 합계를, 에이전트는 가장 무거운 파일을 보여 줍니다. `moni-token chunks`와 같은 측정입니다.
- **프로젝트 루트**: 메인 세션 폴더의 git 루트(없으면 시작 폴더, 그것도 없으면 메인 세션 폴더들의 공통 상위 폴더)이고,
  보고 있는 시점까지의 호출만 씁니다. 메인 세션이 하위 폴더로 `cd`해도 트리가 줄지 않고, `?at=`은 그 시점의 폴더를 씁니다.
- **작업 중인 UI**([ADR-0007](docs/adr/0007-ui-panel-touched-ui.md)): 기간 안에 에이전트가 **읽거나 고친** UI만
  보여 줍니다(Grep/Glob 검색 범위는 세지 않음). 항목마다 에이전트 색 점과 `도구 · 에이전트 · 시각`이 붙고, 누르면 그
  파일을 트리에서 보여 줍니다. 항목이 무엇인지는 프로젝트가 화면을 그리는 방식에 따라 다릅니다.
  - 정적 HTML: `*.html` 파일 자체
  - 웹 앱: 건드린 파일이 속한 라우트 URL — Next.js `app/`(라우트 파일, 그 폴더, 그 파일이 import하는 파일), Next.js
    `pages/`, SvelteKit `src/routes/`, Flask/Jinja(건드린 템플릿을 `render_template`하는 `@app.route` 함수). import는
    1단계(`./`, `../`, `@/`, `$lib/`)만 따라갑니다.
  - 데스크톱: XAML(`x:Name`·`AutomationId`)과 WinForms(`*.Designer.cs`)의 요소 트리에 건드린 요소를 체크합니다. UI 파일
    자체를 건드리면 전부, 코드 비하인드를 건드리면 그 코드에 이름이 나오는 요소만 체크합니다.
  선택 기능: `~/.moni_token/config.toml`에 `[map] uia = true`를 넣으면 **실행 중인 창의 Windows UI Automation 트리**도
  보여 줍니다(실행 파일이 프로젝트 폴더 안에 있는 창, 또는 `uia_window = "제목 일부"`). AutomationId가 건드린 요소 이름과
  같은 요소에 체크가 붙습니다. PowerShell로 읽어서 의존성이 늘지 않고, 백그라운드에서 15초에 한 번까지만 읽으며, 요소
  이름은 화면에만 보이고 저장하지 않습니다. 건드린 UI가 없으면 "이 기간에 건드린 UI가 없습니다", UI 자체가 없으면
  "이 프로젝트에서 UI를 찾지 못했습니다"라고 나옵니다.
- **기능**: 계약 문서(`docs/PLAN.md`, `PLAN.md`, `SPEC.md`, `docs/tasks/*.md`)의 절입니다. 그 절에 백틱으로 적힌
  경로나 겹치지 않는 파일 이름으로만 파일과 연결하고, `- [x]` 항목으로 진행도를 셉니다.

**진행률 예측**([ADR-0005](docs/adr/0005-progress-forecast.md)): 끝나지 않은 서브에이전트를, 같은 종류(`agentType`)의
과거 완료 실행 중 지금만큼 진행했던 것들과 비교합니다. 예: "4회째 · 보통 21회(P50)~46회(P85)에 끝남 · 남은 시간 3~9분 ·
과거 193건". 비교할 실행이 10개 미만이면 "기록 부족"으로 표시합니다. 에이전트 칸에는 실행 중인 에이전트들이 5시간 한도를
얼마나 더 쓸지(≈ +%p, P50~P85)도 나오고, P85로 100%를 넘으면 경고합니다. 계약 문서는 과거 체크리스트 완료 속도로 완료 예상
시점을 냅니다(`check`가 스냅숏을 남김). `moni-token forecast`로 과거를 다시 돌려 범위를 검증할 수 있습니다. 만든 사람 PC에서는
예측의 92%가 P85 안, 59%가 P50 안에 들었습니다. 범위가 약간 넓은, 안전한 쪽입니다.

같은 서버가 **http://127.0.0.1:4990/usage** 에서 사용량 화면도 실시간 데이터로 보여 줍니다. 두 화면 위쪽에는 현재
5시간·주간 한도 %와 진행 중인 급상승 경고가 함께 나옵니다. 사용량 화면의 급상승 사건마다 **"그때 지도"** 링크가 있어서,
누르면 그 사건이 끝난 시점, 가장 많이 쓴 프로젝트의 지도가 열립니다. 지도에서는 에이전트·프로젝트마다 이번 5시간
구간에서 쓴 몫이 나옵니다(보정으로 계산한 ≈%p는 "추정"으로 표시).

**지금 사용량이 과한가?**
- 사용량 화면의 두 한도 그래프에는 현재 선 뒤에 비교 기준이 함께 그려집니다.
  - **평소 선:** 과거 모든 구간이 같은 경과 시점에 몇 %였는지의 P50입니다. P25~P75 범위는 띠로 칠합니다.
  - **지난주 선:** 지난주 같은 시점의 사용량입니다.
- **판정:** 그래프 제목 옆에 근거 숫자와 함께 나옵니다. 예: "▲ 높음 · 지금 20% · 평소 이번 주 2일 시점 5.9% (P25~P75 0~14%) · 과거 10개 구간". 과거 구간이 5개 미만이면 "기록 부족"으로 나옵니다.
- **속도 전망:** 최근 1시간(주간은 하루)의 속도가 이어지면 초기화 때 몇 %가 되는지 보여 줍니다. 그 전에 100%에 닿으면 언제쯤인지도 알려 줍니다.

main 에이전트는 진행 예측을 하지 않습니다. 권장 구성에서 main은 지시와 검수만 맡기 때문이며, 지도에는 그 사실이 툴팁으로 표시됩니다.

![예측 정확도](docs/img/ko/accuracy.png)

**예측 정확도:** **http://127.0.0.1:4990/accuracy**
- **기록:** 지도 서버(20초마다)와 `check`가 실행 중인 서브에이전트마다 그때 보인 예측을 호출 수가 바뀔 때마다 숫자로만 남깁니다(`forecast_snaps` 표). 실행이 끝나면 채점합니다.
- **화면에 나오는 것:**
  - P50 적중률(목표 약 50%)과 P85 적중률(목표 약 85%)
  - 오차 중앙값
  - 판정: 적절 / 범위가 넓음 / 범위가 좁음
  - 에이전트 종류별 표
  - 세션별로 호출 수마다 나온 P50·P85와 실제 결과를 비교한 작은 그래프
  - 주별 추이
- **과거 재현 탭:** `moni-token forecast`와 같은 백테스트 결과를 같은 형식으로 보여 줍니다.
- **미확정:** 끝나기 전에 세션이 닫힌 실행은 틀린 것으로 세지 않고 "미확정"으로 따로 셉니다.

주소에 `?at=<epoch ms>`를 붙이면 과거 시점을 볼 수 있습니다(트리는 현재 파일 기준). 서버는 127.0.0.1에서만 열리고,
5초마다 새 로그를 읽습니다. 로그에서는 도구 이름과 프로젝트 기준 상대 경로만 남깁니다(ADR-0004). 서브에이전트의
작업 설명 문장은 보여 주지 않습니다.

## 명령

| 명령 | 하는 일 |
|---|---|
| `collect` | 새 로그 줄 읽기(증분: 파일마다 새로 생긴 부분만) |
| `check` | `collect` + 새 급상승 알림 + 리포트 갱신(작업 스케줄러용) |
| `install-task [--no-battery]` / `uninstall-task` | 2분 주기 `check` 작업 등록 / 해제(Windows) |
| `report [--days 7]` | HTML 대시보드 생성 |
| `map [--port 4990]` | 127.0.0.1에서 실시간 에이전트 지도 |
| `forecast` | 과거 서브에이전트 실행으로 진행률 예측을 백테스트(P50·P85 적중률) |
| `status` | 현재 5시간 구간, 속도, 구간 끝 예상치 |
| `events` | 기록된 급상승 사건과 절약 문장 |
| `savings` | 이번 주에 원인별로 아낄 수 있었던 양 |
| `analyze --from "2026-10-06 12:31" --to "2026-10-06 12:56"` | 원하는 구간을 골라 원인 분석(`--save`로 사건 기록) |
| `chunks` | API로 보낸 큰 덩어리, 프로젝트별 |
| `daily` / `blocks` | 날짜별 토큰 합계 / 5시간 구간 |
| `observe` / `calibrate` | 화면에서 본 한도 %를 입력해 보정 |
| `spikes`, `backfill-events`, `suggest-floor` | 탐지 세부 정보와 기준값 조정 |
| `cloud check` / `cloud status` | 선택 기능 AWS 비용: 설정 점검(무료 호출 최대 3회) / 캐시 보기(호출 없음) |
| `gh-traffic check` / `collect [--dry-run]` / `status` / `install-task` | 선택 기능 GitHub 트래픽 → Mnemento: 설정 점검(`gh` 1회, 쓰지 않음) / 하루 1회 실행 / 마지막 실행(호출 없음) / 매일 예약 작업 |
| `open map\|usage\|accuracy [--no-browser]` | 로컬 페이지를 엽니다. 페이지 서버가 꺼져 있으면 켭니다 |
| `setup statusline [--dry-run] [--replace] [--remove]` / `setup task [--map] [--remove]` | 플러그인 명령이 실행하는 것: `settings.json`의 상태줄, 예약 작업. 둘 다 `~/.moni_token/venv`에서 돕니다 |

모두 `uv run moni-token <명령>`으로 실행합니다.

### 설정

탐지 기준은 `~/.moni_token/config.toml`에 둡니다(모두 선택).

```toml
[spike]
pct_jump = 3.0          # window_min 안에 5시간 한도가 이만큼(%p) 오르면 급상승
window_min = 15
realert_min = 30        # 이 시간(분) 안에는 같은 알림을 다시 띄우지 않음
single_call_cache_write_tokens = 200000   # 호출 하나가 이만큼 캐시에 다시 쓰면 그 자체로 사건
```

## 선택: 상태줄에 AWS 비용

기본은 꺼짐입니다. 꺼져 있으면 AWS 관련 동작은 하나도 없고 프로세스도 띄우지 않습니다. 켜면 상태줄에 AWS 계정의
이번 달 누적 예상 요금, Budgets 예상값, 데이터 나이가 나옵니다.

```
AWS $0.88 (예상 $1.08) · 2시간
```

**비용은 0입니다.** 읽기 전용 AWS CLI 작업 세 가지만 돌 수 있고, 나머지는 코드에서 거부합니다
([ADR-0008](docs/adr/0008-aws-cost-free-apis.md)).

| 호출 | 주기 | 월 호출 수 | 가격 |
|---|---|---|---|
| `cloudwatch get-metric-statistics` (AWS/Billing `EstimatedCharges`, us-east-1) | 10분마다 | 약 4,320 | 상시 무료 CloudWatch API 요청 100만 회 안([가격](https://aws.amazon.com/cloudwatch/pricing/)) |
| `budgets describe-budget` (`ActualSpend`, `ForecastedSpend`) | 6시간마다 | 약 120 | 작업(action) 없는 예산은 무료([가격](https://aws.amazon.com/aws-cost-management/aws-budgets/pricing/)) |
| `sts get-caller-identity` (위 호출에 쓸 계정 ID. 메모리에만 두고 저장하지 않음) | 시작할 때와 점검할 때 | 몇 회 | 무료 |

Cost Explorer(`aws ce`, 요청당 0.01달러)와 CloudWatch `GetMetricData`(항상 유료)는 코드에서 거부하고, 어떤 코드
경로라도 이를 부를 수 있으면 테스트가 실패합니다. 월 호출 상한(`max_calls_month`, 기본 6,000)을 넘으면 다음 달까지
모든 호출을 멈춥니다. 무료 한도는 계정의 다른 CloudWatch API 사용과 함께 씁니다. Billing → Free Tier에서 확인하세요.

갱신은 `moni-token map`의 백그라운드 스레드가 하므로 지도 작업이 도는 동안에만 동작합니다. 결과는
`~/.moni_token/cloud_cost.json`에 씁니다(금액, 통화, 시각, 호출 수, 오류 코드. 계정 ID·키·리소스 이름은 저장하지
않음). 상태줄은 이 파일만 읽으므로 AWS를 기다리지 않고, 데이터가 12시간보다 오래되면 숨깁니다.

### 1회 설정 (직접)

1. AWS CLI v2 설치: `winget install -e --id Amazon.AWSCLI` (또는 MSI). 설치 뒤 새 터미널을 엽니다.
2. Billing and Cost Management → Billing preferences → **Receive CloudWatch billing alerts** 켜기(무료, 다시 끌 수
   없음).
3. Budgets → 작업·필터 없는 월간 비용 예산을 하나 만들고(있으면 재사용) 이름을 적어 둡니다. 예상값은 약 5주
   이력이 쌓인 뒤 나옵니다.
4. IAM → 아래 정책만 가진 사용자를 만들고 CLI용 액세스 키를 만듭니다.

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {"Effect": "Allow", "Action": ["cloudwatch:GetMetricStatistics", "aws-portal:ViewBilling"], "Resource": "*"},
       {"Effect": "Allow", "Action": "budgets:ViewBudget",
        "Resource": "arn:aws:budgets::ACCOUNT_ID:budget/BUDGET_NAME"}
     ]
   }
   ```
5. 별도 터미널에서 `aws configure --profile moni-token-billing` (리전 `us-east-1`, 출력 `json`). 키를 Claude나
   대시보드에 붙여 넣지 마세요.
6. 라이브 대시보드의 **사용량** 페이지, **AWS 비용** 카드(`http://127.0.0.1:4990/usage`)에서 프로필, 예산 이름,
   그리고 지도 작업의 PATH에 `aws`가 없으면 `aws.exe` 전체 경로를 넣고 **점검**, 그다음 **켜기**를 누릅니다. 같은
   설정으로 점검을 통과하기 전에는 켜기를 거부합니다.

점검(`uv run moni-token cloud check`도 같음)은 단계마다 결과와 도움말을 보여 줍니다. AWS CLI 찾음, 프로필 동작,
청구 지표 있음, 예산 찾음, 이 설정의 월 호출 수.

**AWS Organizations:** 청구 지표는 관리(지불) 계정에서만 보입니다. 멤버 계정에서는 예산만 씁니다.

**끄기:** 카드에서 **끄기**를 누르거나 `~/.moni_token/config.toml`의 `[cloud]`에 `enabled = false`를 넣습니다.
설정은 그 파일에 있습니다(대시보드는 `[cloud]` 표만 다시 씁니다).

```toml
[cloud]
enabled = true
aws_profile = "moni-token-billing"
budget_name = "monthly"
aws_path = ""            # 선택. 없으면 PATH, 그다음 일반 설치 폴더
metric_min = 10
budget_h = 6
max_calls_month = 6000
```

대시보드의 쓰기 엔드포인트는 자기 페이지에서 온 요청만 받습니다. 같은 호스트와 출처(127.0.0.1), 페이지에 심은
프로세스별 토큰, 알려진 필드만 담은 JSON, 값마다 검증. 정적 `report.html`은 서버가 없어 값과 안내만 보여 줍니다.

## 선택: GitHub 트래픽

GitHub는 저장소 트래픽(조회, 클론, 유입 경로, 많이 본 페이지)을 **14일치만** 보관합니다. 이 기능을 켜면 moni_token이
하루 한 번 내 공개 저장소(`include_private = true`면 비공개 저장소도)의 트래픽을 읽어 [Mnemento](https://github.com/reddol18/mnemento)에 시계열로 저장합니다.
그래서 14일이 지나도 기록이 남고, 나중에 "pnu_api_mcp 출시 이후 주별 조회수"처럼 물어볼 수 있습니다.
데이터는 상태줄이 아니라 별도 페이지 **http://127.0.0.1:4990/github**에서 봅니다.

- **기본은 꺼짐, 대시보드에서 켜고 끔.** 사용량 페이지(`/usage`)의 **GitHub 트래픽** 카드에 **점검**(`gh-traffic check`
  실행, 쓰지 않음)과 **켜기 / 끄기**가 있습니다. AWS 비용처럼 점검을 통과해야 켤 수 있습니다. CLI도 같습니다:
  `moni-token gh-traffic enable`(점검을 먼저 실행), `disable`. `config.toml`에서는 `[gh_traffic]`의 `enabled` 줄만
  고치고 다른 키와 주석은 그대로 둡니다. 꺼져 있으면 `gh-traffic collect`(예약 작업 포함)는 프로세스를 하나도 띄우지
  않고 바로 끝나며, `/github`는 짧은 안내만 보여 주고 상단 메뉴의 링크도 사라집니다. **Mnemento에 이미 저장된 데이터는
  그대로 남습니다.**
- **내 `gh` 로그인으로 읽기 전용 GitHub 호출만** 합니다. moni_token은 토큰을 저장하지 않고 로컬 데이터를 보내지 않습니다.
  실행할 수 있는 것은 `gh repo list --visibility public --source --no-archived --json nameWithOwner,isPrivate,issues,pullRequests`
  (`include_private = true`면 `--visibility public` 없이), `gh api repos/{owner}/{repo}`,
  `gh api repos/{owner}/{repo}/traffic/{views,clones,popular/referrers,popular/paths}`,
  `gh api "repos/{owner}/{repo}/commits?since=<날짜>T00:00:00Z&per_page=100"`(앞 쪽이 꽉 찼을 때만 2·3쪽)뿐이고,
  나머지는 코드에서 거부합니다. 하루에 저장소당 6회, 목록 1회입니다.
- **비공개 저장소(선택).** `[gh_traffic]`에 `include_private = true`를 넣으면 내 비공개 저장소도 다룹니다(포크·보관
  저장소는 제외). `/github`에서 작은 **비공개** 배지가 붙고, **전체 / 공개 / 비공개** 필터가 생깁니다. 이름과 숫자는
  다른 데이터처럼 이 PC에만 남습니다([ADR-0013](docs/adr/0013-private-repos-and-open-counts.md)).
- **열린 이슈와 열린 PR을 따로.** 목록 호출이 저장소마다 열린 이슈·열린 PR 수도 주므로, `/github`가 둘을 나눠
  보여 줍니다(GitHub의 `open_issues_count`는 둘을 합친 수). 추가 호출은 없습니다.
- **정렬과 필터.** `/github`에서 열린 이슈 수로 정렬(`?sort=issues` 많은 순, `?sort=issues_asc` 적은 순)하고, 생성일로
  거를 수 있습니다(`?created=30d|90d|365d`, 또는 `?created=since&since=YYYY-MM-DD`). `?vis=`와 함께 쓸 수 있습니다.
  생성일은 위의 `gh api repos/{owner}/{repo}` 응답에서 날짜만 가져와 저장합니다. 아직 생성일이 수집되지 않은 저장소도
  숨기지 않고 안내와 함께 보여 줍니다.
- **LLM 없음.** Mnemento의 결정론적 시계열 API(`mnemento.series.ingest`)로 씁니다. 텍스트 입력(ingest)이나 `record`
  도구는 쓰지 않습니다. 다시 받은 날짜는 같은 점을 갱신하므로 같은 날 두 번 돌려도 바뀌는 것이 없고, 빠진 날은 14일
  안이면 다음 실행 때 채워집니다.
- 자세한 내용과 근거: [ADR-0010](docs/adr/0010-github-traffic-into-mnemento.md)

### 1회 설정

1. `gh auth login` (한 번). 트래픽은 푸시 권한이 필요하며, 내 저장소에는 있습니다.
2. Mnemento DB에 시계열 유형 네 개를 등록합니다. [`docs/mnemento-schemas/`](docs/mnemento-schemas/)의 파일
   (`gh_repo_traffic`, `gh_repo_referrer`, `gh_repo_path`, `gh_repo_stats`)을 검토한 뒤 `MNEMENTO_SCHEMAS` 폴더에
   복사하고 Mnemento MCP 서버를 다시 시작하세요.
3. `~/.moni_token/config.toml`에 추가:

```toml
[gh_traffic]
enabled = true
mnemento_db = "C:/Users/you/.mnemento/mnemento.db"   # 없으면 MNEMENTO_DB 환경 변수
mnemento_dir = "C:/path/to/mnemento"                 # .venv가 있는 Mnemento 폴더(MCP 서버의 --directory)
# mnemento_python = ""   # 또는 `import mnemento`가 되는 파이썬
# repos = ["someone/repo-you-can-push-to"]           # 추가할 저장소
# exclude = ["old-repo"]                             # 뺄 저장소
# gh_path = ""           # 선택. 없으면 PATH, 그다음 일반 설치 폴더
# max_repos = 50
# include_private = false   # true면 비공개 저장소도
```

moni_token은 자체 의존성이 없어서, Mnemento를 Mnemento 자신의 인터프리터로 실행하고 행을 넘겨줍니다.
Mnemento가 없으면 `check`가 `MnementoNotInstalled`를 알리고 아무것도 쓰지 않습니다.

4. 점검하고, 시험하고, 예약합니다:

```powershell
moni-token gh-traffic check              # gh, 로그인, 저장소 목록, DB와 유형 확인. 쓰지 않음
moni-token gh-traffic collect --dry-run  # 받아서 행만 출력. 쓰지 않음
moni-token gh-traffic collect            # 1회 실행: 시계열 유형마다 Mnemento batch 하나
moni-token gh-traffic install-task       # Windows: 매일 09:00(--at HH:MM). 놓친 날은 PC가 켜지면 실행
moni-token gh-traffic status             # 마지막 실행 한 줄. 호출 없음
```

한 번의 실행은 Mnemento의 `revert_series_batch`로 되돌릴 수 있습니다(batch id는 출력되고
`~/.moni_token/gh_traffic.json`에도 남습니다). `gh`가 없거나, 로그인이 안 됐거나, 호출 한도에 걸리면 그 실행은 건너뛰고
한 줄 상태만 남깁니다. 읽을 수 없는 저장소(`Forbidden`)는 건너뛰고 나머지는 저장합니다.

macOS나 Linux에서는 cron이나 launchd로 `moni-token gh-traffic collect`를 하루 한 번 실행하세요.

### 내 클론 빼기 (추정)

GitHub의 클론 수에는 내가 한 클론도 들어 있습니다. 트래픽 API는 하루 합계(`count`, `uniques`)만 주므로 정확히 뺄 수는
없습니다. 그래서 `/github`는 저장소마다 **전체**(GitHub), **내 것**, **외부 ≈** 세 숫자를 추정 표시와 함께 보여 주고,
날짜별 표도 둡니다.

- **내 것**은 이 PC의 Claude Code 로그에서 셉니다: 추적 중인 내 저장소에 대한 `git clone`, `gh repo clone`,
  `claude plugin marketplace add`(`/plugin` 명령 포함), `uv`/`pip`의 `git+https://github.com/...` 설치. URL을 적은
  `git fetch`/`pull`, `marketplace update`, `plugin install`도 세지만 빼지는 않습니다. GitHub은 전체 클론만 세고
  fetch는 세지 않기 때문입니다.
- **원격 세션**(웹의 Claude Code, claude.ai/code)은 Anthropic 클라우드에서 저장소를 클론하므로 이 PC의 로그에 없습니다.
  아래 커밋 목록에서 찾습니다. 커밋의 `Claude-Session: https://claude.ai/code/session_…` 트레일러가 그 커밋을 만든
  세션을 가리키고, 이 PC의 로그에는 어느 세션이 로컬인지 남아 있습니다. 로컬이 아닌 세션은 그 저장소의 클론 1회(종류
  `remote_session`)로, 그 세션의 첫 커밋 UTC 날짜에 한 번만 셉니다. 세션 id는 잘라 낸 해시만 저장합니다.
- **외부 ≈ 전체 − 내 것.** 외부 클론한 사람 ≈ 고유 클론 수 − 1(내가 클론한 날, 이 PC를 한 명으로 봄).
- 클론은 많은데 클론한 사람이 적은 날(클론 20회 이상, 1명당 5회 이상)은 봇·자동화 가능성으로 표시합니다.
- 저장하는 것은 moni_token 자체 `usage.db`의 `(UTC 날짜, owner/name, 종류, 횟수)`뿐입니다. 명령은 메모리에서
  맞춰 보고 버리며, 내 저장소가 아니면 저장하지 않습니다. Mnemento는 바꾸지 않습니다.
- 집계는 `/github`를 열 때와 매일 실행 전에 갱신됩니다. `moni-token gh-traffic own-clones`로 직접 돌리고 표를 볼 수
  있습니다(처음 한 번은 로그 전체를 읽어 1분쯤 걸림).
- **알려진 빈틈:** Claude Code 밖에서 한 클론(일반 터미널, IDE, 다른 PC)은 보이지 않고, 내 CI는 외부로 셉니다. URL
  없이 한 `git pull`은 어느 저장소인지 알 수 없습니다. 원격 세션은 트레일러가 달린 커밋이 기본 브랜치에 들어와야
  보입니다. 병합하지 않은 `claude/*` 브랜치, 커밋하지 않은 세션, 트레일러가 빠진 스쿼시 병합은 놓치고, 다시 클론한
  세션도 한 번만 셉니다. 확인한 사실, 14일 비교, 근거는 [ADR-0011](docs/adr/0011-own-clones-estimate.md)과
  [ADR-0012](docs/adr/0012-commit-days-and-remote-sessions.md)에 있습니다.

### 클론 급증 옆에 커밋한 날

클론이 조회보다 훨씬 많은 것은 푸시마다 다시 클론하는 자동 수집기 때문일 수 있습니다. 이를 확인하도록 `/github`의
저장소별 일별 차트 막대 아래에 기본 브랜치에 커밋이 있던 날을 표시하고(커밋한 날을 푸시한 날로 봄), **관찰** 표시를 단
템플릿 문장 한 줄을 둡니다: "클론 급증 M번 중 N번이 푸시 후 1일 안에 왔습니다".

- **급증:** 페이지의 30일 중 수집된 날로, 클론이 `max(10, 2 × 이 저장소 하루 클론 중앙값)` 이상인 날. **푸시 후 1일
  안:** 급증한 날이나 그 전날(UTC, 커미터 날짜)에 커밋이 있음. 판단 구간이 커밋 데이터보다 앞서는 급증은 뺍니다. 시기가
  겹친다는 것만 보여 줄 뿐 원인은 아닙니다.
- 매일 실행이 저장소마다 커밋 목록을 한 번 읽습니다. 처음은 14일 전부터, 이후는 마지막으로 받은 날의 2일 전부터.
  저장하는 것은 저장소별 UTC 날짜당 커밋 수뿐이며(moni_token 자체 `usage.db`의 `gh_commits`), SHA·메시지·작성자는
  메모리에서 버립니다.

## 선택: LangGraph 상황판

**각 프로젝트가 직접 실행하는** LangGraph 그래프를 보여 줍니다(이슈 https://github.com/reddol18/moni_token/issues/26,
[ADR-0014](docs/adr/0014-langgraph-board.md)). moni_token은 그래프를 실행하지 않고, 노드 코드를 import하지 않고,
재개 명령을 실행하지 않으며, LLM·네트워크를 부르지 않습니다. 판단은 대화형 Claude Code 세션이 합니다: 그래프가
`interrupt()`에서 멈추면 세션이 대기 목록을 보고 판단한 뒤 소유 프로젝트의 재개 명령을 실행합니다.

- **등록**: JSON 명세(노드, 간선, 요일, 그래프 사이 의존, 체크포인트 파일, 표시용 재개 명령)를
  `moni-token lg register graph.json --session <id>`로 등록. `lg list`, `lg show <id>`, `lg unregister <id>`.
  예시 [`docs/langgraph/example-graph.json`](docs/langgraph/example-graph.json), 안내
  [`docs/langgraph-register.md`](docs/langgraph-register.md).
- **만들기**: 소유 프로젝트에서 도우미 라이브러리 `moni_token.lg` 사용(`uv add "moni-token[langgraph]"`). 합의된
  `board` 채널 `{노드: {status, at, reason 40자 이하}}`를 관리하고, 실패 노드(`lg.Fail` 사유 또는 예외 클래스 이름만)를
  기록하며, 판단·사람 노드는 `interrupt()` 전에 대기로 표시합니다.
- **보기**: `/lg`(주간 표: ✅ 완료, ⏸ 대기, ❌ 실패, 🕒 예정, ○ 기록 없음, — 해당 없음, 주 선택, 프로젝트·세션 필터),
  `/lg/graph`(그래프 사이 의존까지 이은 전체 그래프, 서버에서 그린 SVG), `/lg/pending`(대기 노드와 복사할 재개 명령).
- **스레드 id로 실행하는 그래프**(`"thread": "id"`, 예: 오래 사는 `main` 스레드 하나, 작업마다 스레드 하나.
  이슈 https://github.com/reddol18/moni_token/issues/27): `/lg`가 주간 표 대신 스레드 행으로 보여 줍니다. 대기·실패·
  실행 중인 노드가 있는 스레드를 기록 날짜와 상관없이 위에 두고, 완료 스레드는 최근 10개만(`?all=<graph_id>`로 전부).
  `/lg/graph`는 진행 중인 스레드 하나라도 그 노드에서 실패·대기·실행 중이면 그 색(×N = 스레드 수), 아니면 가장 최근
  스레드 기준. 대기는 재개될 때까지 `/lg/pending`과 `lg pending`에 남습니다.
- **SessionStart 훅**: `moni-token lg pending --one-line`은 `⏸ 대기 3건`(영어 `⏸ 3 waiting`)을 출력하고, 대기가
  없으면 아무것도 출력하지 않습니다. `--json`은 graph, thread, node, label, reason, at, resume_command.
- **읽는 것**: 스레드마다 최신 체크포인트를 읽기 전용으로 열고(`sqlite3` `mode=ro`, `-wal` 파일이 없으면
  `immutable=1`), 그 안의 `board` 채널과 그 체크포인트에 아직 걸려 있는 `board` 쓰기(나란히 대기하던 노드 하나만
  재개된 경우)만 꺼냅니다. 최근 400 스레드와, 그보다 오래됐어도 진행 중인 스레드를 모두 읽습니다(한 번에 5000
  스레드까지). 상태 속 객체는 다시 만들지 않고 pickle 블롭은 읽지 않습니다.
  페이지에는 노드·상태·시각·짧은 사유만 나옵니다. langgraph 1.3.3, langgraph-checkpoint-sqlite 3.2.0으로 시험.
  `langgraph` 추가 기능이 없으면 페이지가 그 사실과 일정만 보여 줍니다.

## 선택: 프롬프트 기록

내가 Claude Code에 쓴 프롬프트의 `git log`입니다(이슈 https://github.com/reddol18/moni_token/issues/23,
[ADR-0015](docs/adr/0015-prompt-log.md)). **기본은 꺼짐.** moni_token이 메시지 본문을 저장하는 유일한 곳이며,
내가 직접 입력한 글과 Claude Code가 세션에 대해 스스로 이미 써 둔 글만 저장합니다. 토큰을 쓰지 않습니다(LLM·네트워크 없음).

- **저장하는 것**: 내가 입력한 프롬프트(메인 세션 파일에서 `origin.kind = human`인 줄. 직접 입력·대기열·제안 수락),
  내가 친 슬래시 명령(명령 이름과 인자만, 예: `/loop 30m 대기 처리`),
  세션 제목(Claude Code의 `ai-title`과 내가 붙인 `custom-title`. 서로 다른 제목마다 한 번씩 남겨 이력이 유지됨),
  압축 요약(`isCompactSummary`), PR 링크(`pr-link`). 길게 붙여 넣은 내용도 자르지 않습니다. 프로젝트 이름은 세션마다
  하나(세션을 시작한 폴더)입니다.
- **절대 저장하지 않는 것**: Claude의 답변, 도구 입력·결과, 파일 내용, system reminder, 훅 출력, 슬래시 명령의 출력과
  명령 때문에 Claude Code가 넣은 스킬 본문, `!` 셸 입력·출력, 작업 알림, 다른 세션이 보낸 메시지, 서브에이전트가 받은 지시(Claude가 쓴 것이라 내 프롬프트가 아님).
- **저장 전에 비밀값을 가립니다**: 정해진 패턴(Anthropic/OpenAI/AWS/GitHub/GitLab/Slack/Google/Hugging Face/RunPod/npm
  키, JWT, bearer 토큰, URL 안의 비밀번호, 개인키 블록, `password=` 같은 대입). 항목마다 가린 개수를 남기고 보여 줍니다.
- **위치**: 별도 SQLite 파일 `~/.moni_token/promptlog.db`. 덧붙이기만 하고(트리거가 수정을 거부), 다시 읽어도 중복이
  생기지 않으며, Claude Code가 JSONL을 지워도 남습니다. 처음 켜면 디스크에 남은 로그를 모두 읽고, 그다음부터는 새 줄만
  읽습니다(예약 작업 `check`, 그리고 페이지를 열 때).
- **숫자**: 프롬프트마다 같은 세션의 다음 프롬프트까지 moni_token이 센 토큰·정가 USD·도구 호출·걸린 시간(서브에이전트 포함).
- **페이지** `/prompts`(켜져 있을 때 탭이 생김): 프롬프트 한 줄씩, 세션 제목(이력 포함) 아래에 묶고, 압축 요약·PR 링크,
  gh-traffic이 이미 저장한 커밋 날짜, 세션별 "VS Code에서 열기" 링크를 함께 보여 줍니다. 프로젝트·기간 필터와 로컬 전문
  검색(SQLite FTS5 trigram, 한국어도 부분 검색), 프롬프트별 토큰·하루 프롬프트 수·가장 비싼 프롬프트 차트.
- **삭제**는 직접 요청할 때만: 페이지의 삭제 버튼(페이지 토큰을 붙인 POST) 또는
  `moni-token prompts delete --uuid ID | --session ID --yes`. 키만 담은 묘비가 남아 다음에 다시 읽어도 되살아나지 않습니다.
- **Mnemento 사본(선택)**: Mnemento DB가 설정되어 있고(`[prompt_log]` 값, 없으면 `[gh_traffic]` 값, 없으면 `MNEMENTO_DB`)
  기록 형식 [`cc_prompt_log`](docs/mnemento-schemas/cc_prompt_log.json)이 등록되어 있으면, 저장한 항목을 Mnemento의
  결정론적 series API로 한 시간에 최대 한 배치(되돌리기 가능), 항목마다 한 번(고정 id) 복사합니다. 원본은 로컬 파일이며,
  Mnemento가 없거나 실패해도 로컬 저장은 막히지 않습니다. 형식이 등록되기 전에는 상태 메시지를 남기고 건너뜁니다.

```toml
[prompt_log]
enabled = true
# mnemento = true            # Mnemento가 설정되어 있으면 복사(기본 true)
# mnemento_every_min = 60
```

```powershell
moni-token prompts enable          # 또는 위 설정
moni-token prompts collect         # 지금 읽기 (예약 작업 check가 2분마다 함)
moni-token prompts status          # 종류별 개수, 가린 비밀값, Mnemento 상태
moni-token prompts list --search "flaky test" --project moni_token --since 2026-12-01
moni-token prompts delete --session <id> --yes
moni-token open prompts
```

## 런처: 여러 프로젝트를 VS Code 창 하나로

페이지 `/launch`(이슈 https://github.com/reddol18/moni_token/issues/25, [ADR-0016](docs/adr/0016-launcher.md)): 프로젝트를
골라 VS Code 창 **하나**로 엽니다. 탐색기에 모두 보이고(다중 루트 작업 영역), 프로젝트마다 `claude` 터미널이 하나씩
뜹니다. 프로젝트별로 새 세션 또는 `claude -c`(그 폴더의 마지막 세션 이어서)를 고릅니다.

- **루트 폴더**: 페이지에서 입력하면 `~/.moni_token/config.toml`의 `[launcher] root`에 저장됩니다. 바로 아래 하위 폴더가
  프로젝트이고, 최근 활동 순(마지막 호출, 최근 7일 토큰 — moni_token이 이미 가진 데이터)으로 보입니다. 로컬 폴더만:
  네트워크(UNC) 경로, 심볼릭 링크·정션, 루트 밖 경로는 받지 않습니다.
- **쓰는 것**: `~/.moni_token/workspaces/launch-<시각>.code-workspace`. 폴더 목록, 프로젝트마다 작업(task) 하나
  (`claude -n <이름>` 또는 `claude -c -n <이름>`, `cwd` = 그 폴더, 전용 터미널), 이들 모두에 의존하는 복합 작업
  `moni_token: open all` 하나(`dependsOrder: "parallel"`, `runOptions.runOn: "folderOpen"`을 가진 유일한 작업), 직접
  여는 용도의 터미널 프로필, `terminal.integrated.defaultLocation: "editor"`. (프로젝트마다 `folderOpen` 작업을 두면 실제
  창에서 터미널이 하나만 떴습니다, https://github.com/reddol18/moni_token/issues/29.) 작업과 프로필 이름은 프로젝트 폴더 이름이고, `-n`이 Claude 세션에도 같은
  이름을 붙여(입력창, `/resume` 목록, 터미널 제목) 탭마다 어느 프로젝트인지 보입니다.
- **실행 중인 세션 보호**: 이어서로 고른 프로젝트의 마지막 세션이 아직 실행 중이면 — 그 폴더의 Claude Code 로그 폴더
  바로 아래 `*.jsonl`이 최근 2분 안에 쓰였으면(에이전트 지도의 "실행 중"과 같은 기준, 파일 시각만 읽음) — 새 세션으로
  엽니다. `claude` 프로세스 두 개가 한 세션을 쓰지 않게 하려는 것이고, 바꾼 프로젝트는 페이지에 알려 줍니다. 저장된
  실행에는 고른 그대로 남고, 다시 열기·추가 때마다 다시 확인합니다. 2분 넘게 조용히 열려 있는 세션은 알아채지 못합니다.
- **실행하는 것**: 그 파일을 여는 VS Code CLI 하나뿐. Windows의 `code`는 배치 파일 `bin\code.cmd`라서 실행하지 않습니다
  (`.cmd`는 항상 `cmd.exe`를 거침). 대신 `code.cmd`가 실행하는 짝 그대로 `Code.exe <cli.js> <작업 영역 파일>`을
  `ELECTRON_RUN_AS_NODE=1`로, 인자 목록으로, 셸 없이 실행합니다. PATH 또는 기본 설치 폴더에서 찾습니다.
- **VS Code에서 처음 한 번**: 물으면 루트 폴더를 신뢰하고(작업은 신뢰한 작업 영역에서만 실행), 자동 작업을 허용할지
  물으면 **허용(Allow)**을 고르세요. 사용자 설정의 `task.allowAutomaticTasks`가 `on`이 됩니다(작업 영역 파일로는 못
  바꾸는 설정). 나중에 `Tasks: Manage Automatic Tasks`로 바꿀 수 있습니다.
- **최근 실행**: `usage.db`에 남습니다. 열기(작업 영역을 다시 만들고 터미널을 다시 띄움), 이름 바꾸기, 삭제(항목만, 작업
  영역 파일은 남음), **체크한 것 추가**: 위에서 체크한 프로젝트를 그 실행에 더합니다. 폴더는 열려 있는 창의 탐색기에
  바로 들어가지만(VS Code가 작업 영역 파일을 다시 읽음), VS Code는 `folderOpen` 작업을 창이 열릴 때만 실행하므로
  이미 열린 창에서는 한 번 클릭으로 직접 시작하세요: `Ctrl+Shift+P` → `Tasks: Run Task` → `<이름>`, 또는 터미널
  `+` 메뉴 → `<이름>`. 닫혀 있던 창이면 모든 터미널과 함께 열립니다. 아직 열려 있는 창을 다시 열기하면 그 창으로
  이동만 하고 아무것도 다시 시작하지 않습니다. **작업 영역 파일 정리**는 어느 항목도 가리키지 않는
  `launch-*.code-workspace` 파일을 보여 주고, 확인을 눌러야 지웁니다(그 파일을 쓰는 창이 열려 있으면 먼저 닫으세요).
- VS Code가 재시작 후 창을 복원할 때도 작업이 실행됩니다. `claude -c`면 하던 곳에서 이어집니다.
- **선택: VS Code 확장** (이슈 https://github.com/reddol18/moni_token/issues/28,
  [ADR-0017](docs/adr/0017-launcher-extension.md)): VS Code는 작업 영역 파일의 자동 작업을 하나만 제대로 돌리고, 이미
  열린 창에서는 하나도 돌리지 않습니다. 작은 로컬 확장 `moni-token.launcher`(`src/moni_token/vscode_ext/`의 순수
  JavaScript, 의존성·빌드 없음)가 대신 VS Code API로 터미널을 띄웁니다.
  - 런처는 작업 영역 파일 settings에 항상 `"moniToken.launch": {"version": 1, "terminals": [{"name", "cwd", "args"}]}`를
    씁니다. 확장은 창의 작업 영역 파일이 `~/.moni_token/workspaces/launch-*.code-workspace`일 때만 이 값을 읽고(작업 영역
    파일 자체의 값만, 사용자·폴더 설정은 안 읽음), 항목마다 다시 검사한 뒤(폴더 이름 규칙, `cwd` = 이 창의 같은 이름
    폴더, args는 정확히 `-n <이름>` 또는 `-c -n <이름>`) 패널(아래쪽 터미널 영역)에 폴더 이름의 터미널을 하나씩 만듭니다(실측에서 편집기 영역에 여러 개를 열면 마지막 하나만 남았음).
    Windows에서는 터미널마다 항상 Windows PowerShell을 `-NoExit`로 띄웁니다(이슈
    https://github.com/reddol18/moni_token/issues/30): 사용자 프로필이 먼저 실행되고, 프로젝트 폴더로 옮긴 뒤 claude를
    시작합니다(`claude.exe`는 전체 경로로, npm 설치면 `claude`). `/quit` 후에도 터미널은 프로젝트 폴더에 남아 다시
    시작하는 명령(`claude -c -n '<이름>'`)을 보여 줍니다. 프로필이 느리면 claude도 늦게 뜹니다. macOS·Linux는
    `claude`를 바로 실행합니다. 같은 이름의 터미널이 이미 있으면 건너뜁니다.
    터미널은 5초 간격으로 하나씩 뜹니다(나중에 추가한 프로젝트도 같은 줄 뒤에 섭니다). 한꺼번에 띄우면 8개 세션이 PC를
    포화시켜 대부분의 세션에서 `mnemento` MCP 서버가 Claude Code의 30초 연결 제한을 넘겼기 때문입니다.
    런처의 작업 영역 파일은 모두 `"python.terminal.activateEnvironment": false`와
    `"python-envs.terminal.autoActivationType": "off"`도 씁니다. 그러지 않으면 VS Code Python 확장이 환경 활성화 명령을
    Claude 입력창에 쳐 넣습니다. 런처 창에만 적용되니, 그 창에서 Python 환경이 필요하면 직접 활성화하세요.
  - 열린 창에 프로젝트를 추가하면 작업 영역 파일이 다시 쓰이고, 확장은 추가된 프로젝트만 띄웁니다.
  - 확장이 설치돼 있으면 런처는 `moni_token: open all` 작업을 빼서 두 번 뜨지 않게 합니다. 프로젝트별 작업·프로필은
    수동 대체 수단으로 남습니다. `/launch` 페이지에 설치 여부가 나옵니다.
  - 설치·갱신·제거(로컬 복사, 내려받기 없음) 후 VS Code를 다시 시작하세요.

```powershell
moni-token setup vscode-ext            # ~/.vscode/extensions/moni-token.launcher-<버전>/ 으로 복사
moni-token setup vscode-ext --remove
```

  파일 두 개를 복사하고 `~/.vscode/extensions/extensions.json`에 자기 항목만 더합니다(VS Code는 이 목록에서 사용자
  확장을 읽음; 먼저 `extensions.json.moni_token.bak` 백업). 링크는 따라가지 않고 자기 폴더만 바꿉니다.

```powershell
moni-token open launch
```

## 내 데이터 없이 써 보기

```powershell
uv run python scripts/demo_report.py demo --lang ko
start demo\report.html
```

위의 패턴을 모두 담은 가짜 로그를 만들고 그걸로 리포트를 생성합니다(`--lang en`이면 영어). 지도용으로 main 세션과
서브에이전트가 작업한 작은 가짜 사이트(`demo\work\shop-site`)도 만듭니다.

```powershell
$env:MONI_TOKEN_HOME="demo\home"; $env:MONI_TOKEN_PROJECTS="demo\projects"; uv run moni-token map --port 4991
# 스크립트가 출력한 ?at=… 링크를 http://127.0.0.1:4991/ 에서 엽니다
```

이 README의 대시보드와 지도 스크린샷도 이걸로 찍었습니다.

## 한계

- **한도 %는 계정 전체 값인데, 로그는 이 PC 것만 있습니다.** claude.ai 웹 대화, 클라우드 세션, 다른 PC도 같은 한도를
  쓰지만 여기서는 보이지 않습니다. 그래서 추정값(점선)이 실제보다 낮을 수 있습니다. 상태줄로 받은 실측값은 정확합니다.
- **output 토큰이 적게 잡힐 수 있습니다.** Claude Code 로그에 중간값의 `output_tokens`가 남는 경우가 있습니다.
  moni_token은 한 응답의 여러 줄 중 최댓값을 쓰지만, 실제 값은 더 클 수 있습니다.
  https://github.com/anthropics/claude-code/issues/22671 참고.
- 사용량은 내장된 정가표(`src/moni_token/pricing.toml`)로 가중합니다. `verified = false`인 가격은 추정치입니다.
  이 표는 토큰 종류 간 상대 가중치만 정하고, %는 보정에서 나옵니다.
- 원인은 규칙 기반입니다. 어느 규칙에도 맞지 않는 구간은 "규칙에 맞는 원인 없음"으로 표시합니다.
- Claude Code 로그 형식은 공개 API가 아니어서 버전에 따라 바뀔 수 있습니다.

## 개발

```powershell
git config core.hooksPath .githooks   # 클론마다 한 번
uv run pytest
```

설계 기록은 `docs/adr/`에 있습니다. 패키지가 LLM 클라이언트를 import하지 않는지 테스트로 검사합니다.

커밋마다 GitHub 이슈를 적습니다. `.githooks/commit-msg`가 `#123`이나 이슈 URL이 없는 메시지를 거부합니다.
제목이 `Docs:`, `README:`(문서만), `Hotfix:`, `Chore:`(훅·설정·CI 같은 저장소 도구만)로 시작하면 이슈 없이
통과하고, merge·revert·fixup 커밋도 통과합니다.

## 언어 추가하기

화면·알림·상태줄·CLI에 나오는 문장은 모두 메시지 카탈로그에서 옵니다. `src/moni_token/locales/`에 언어마다
JSON 파일이 하나씩 있습니다(`en.json`, `ko.json`). 실행 중 번역은 하지 않습니다.

1. `en.json`을 `<코드>.json`(예: `ja.json`)으로 복사하고 값만 번역합니다. 키와 `{자리표시자}`는 그대로
   둡니다. `{share:.0%}` 같은 서식도 그대로 둡니다. `p.`로 시작하는 키는 페이지 문장이라 자리표시자가 단순한
   `{name}` 형식입니다. `p.locale`에는 날짜·숫자 표기에 쓸 로캘(예: `ja-JP`)을 적습니다.
2. `src/moni_token/i18n.py`의 `NATIVE`에 그 언어의 자기 이름을 추가합니다. 언어 전환 버튼에 그 이름이 나옵니다.
3. `uv run pytest`를 실행합니다. 키나 자리표시자가 빠지면 `tests/test_i18n.py`가 실패합니다.

언어는 다음 순서로 고릅니다. CLI의 `--lang` 또는 페이지의 `?lang=`가 먼저이고, 그다음
`~/.moni_token/config.toml`의 `lang = "<코드>"`, OS 로캘 순입니다. 셋 다 없으면 영어입니다. 페이지 머리줄의 전환
버튼은 한국어와 영어를 오가고, 고른 언어를 브라우저에 기억합니다. 이전에 기록된 사건도 템플릿 키와 숫자를 함께
갖고 있어서 지금 언어로 보입니다.

## 라이선스

MIT — [LICENSE](LICENSE) 참고.

함께 배포하는 외부 코드: uPlot 1.6.32, MIT, © Leon Sorokin — `src/moni_token/vendor/uplot/LICENSE`.
