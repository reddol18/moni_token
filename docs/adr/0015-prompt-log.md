# ADR-0015: 프롬프트 기록 — 내가 쓴 프롬프트와 Claude Code의 요약 글을 로컬에 덧붙이기

- 상태: 채택 (2026-12-14)
- 승인: **사용자 결정 2026-12-13** (이슈 https://github.com/reddol18/moni_token/issues/23 댓글) — 사용자 본인의 프롬프트와
  Claude Code 기본 제공 요약 글(`ai-title`, `custom-title`, 압축 요약 `isCompactSummary`, `pr-link`)을 커밋 로그처럼
  로컬에 덧붙이기만 하는 방식으로 저장한다. 분석에 토큰을 쓰지 않는다. 긴 붙여넣기는 자르지 않는다. 별도 DB 파일.
  Mnemento가 있으면 사본도 쓴다(결정론적 API만, 새 기록 형식 등록은 사용자 승인 후).
- 추가 결정: **사용자 결정 2026-12-14** — 사람이 친 슬래시 명령(이름 + 인자)을 프롬프트로 저장, 프로젝트 이름은 세션당
  하나(시작 폴더). 아래 8절.
- 관련: CLAUDE.md 절대 규칙 1(원문 미저장 — 이 ADR이 예외), 2(LLM 0회), 3(전송 없음), 4(로그 읽기 전용),
  ADR-0004(상대 경로 예외), ADR-0010(Mnemento 결정론적 쓰기), ADR-0012(커밋한 날)

## 맥락

moni_token은 숫자와 메타데이터만 저장해 왔다(규칙 1). 사용자는 "내가 언제 무엇을 시켰고, 그게 얼마나 들었나"를 나중에
찾아보고 싶어 한다. Claude Code는 오래된 JSONL을 지우므로, 로그에 기대면 기록이 사라진다. 또 Claude Code는 세션 제목
(`ai-title`), 압축 요약, PR 링크를 이미 스스로 써 두므로, LLM 없이도 세션을 설명하는 글이 있다.

실측(2026-12-14, 실제 로그에서 필드·타입 이름과 개수만 센 스크립트, 본문 미출력):

- 메인 세션 파일 17개, 서브에이전트 파일 1,236개. 서브에이전트 파일의 `user` 줄은 모두 `isSidechain: true`.
- 메인 파일의 `user` 줄 중 도구 결과가 아닌 것: `origin.kind`가 `human`(`promptSource` 직접 입력 3,682 · 대기열 672 · 제안 수락 48,
  슬래시 명령 36), `peer`(다른 세션이 보낸 메시지, `isMeta`), `task-notification`, `coordinator`,
  `auto-continuation`. `origin`이 없는 줄은 `isMeta`(system reminder, 스킬 본문), `<command-name>`·
  `<local-command-stdout>`·`<bash-input>` 감싸개, `[Request interrupted by user]`, 압축 요약(`isCompactSummary`).
- `origin.kind = human`인데 `<command-message>`로 시작하는 줄(슬래시 명령 호출) 36개.
- `ai-title`(12,834줄, 바뀐 것은 15번)·`custom-title`·`agent-name`·`last-prompt`에는 `timestamp`가 없다. `pr-link`에는 있다.

## 결정

### 1. 무엇을 저장하나 (꺼짐이 기본)

`[prompt_log] enabled = true`일 때만 동작한다. 꺼져 있으면 파일을 열지도 만들지도 않는다(`check`, 페이지, CLI 모두).

| kind | 출처 | 키(중복 방지) |
|---|---|---|
| `prompt` | 메인 세션 파일의 `type: user` 중 `origin.kind == "human"`(없는 옛 로그는 아래 제외 규칙만) | 줄의 `uuid` |
| `compact_summary` | `isCompactSummary: true` | 줄의 `uuid` |
| `ai_title` / `custom_title` | `aiTitle` / `customTitle` | `kind:세션:값의 SHA-256 앞 16자` |
| `pr_link` | `prUrl`(+ `prRepository`, `prNumber`) | `pr_link:세션:URL 해시` |

제외(코드와 합성 픽스처 테스트로 고정): `tool_result` 블록·`toolUseResult`·`sourceToolUseID`가 있는 줄, `isMeta`,
`isVisibleInTranscriptOnly`(압축 요약 외), `origin.kind`가 human이 아닌 줄(peer·coordinator·task-notification·
auto-continuation), `isSidechain`·`agentId`가 있는 줄, 서브에이전트·워크플로 파일(`<project>/<session>.jsonl`만 읽음),
`<command-name>`·`<command-message>`·`<local-command-*>`·`<bash-*>`·`<system-reminder>`·`<task-notification>`·
`<user-prompt-submit-hook>` 등으로 시작하는 감싸개, `[Request interrupted…]`, 빈 텍스트. assistant 줄은 아예 보지 않는다.

~~슬래시 명령 인자(`<command-args>`)는 사람이 쓴 글이지만 감싸개 안에 있고 명령 문자열이므로 제외했다.~~ →
**사용자 결정 2026-12-14로 바뀜**: 사람이 직접 친 슬래시 명령은 명령 이름과 인자를 `/loop 30m 대기 처리` 꼴의 한 줄로
`prompt`(source `slash_command`)에 저장한다. 아래 "추가 결정 2026-12-14" 참고.

이미지 블록은 개수만(`images`) 남기고, 텍스트 블록만 저장한다.

### 2. 저장 방식: 별도 파일, 덧붙이기만

- `~/.moni_token/promptlog.db`(`MONI_TOKEN_HOME`을 따른다). usage.db와 분리 — usage.db는 스키마가 바뀌면 다시
  만들어지지만(로그에서 복원 가능), 프롬프트 기록은 로그가 지워진 뒤엔 복원할 수 없다.
- `entries`는 INSERT만. `BEFORE UPDATE` 트리거가 수정을 거부한다. 같은 키는 `INSERT OR IGNORE`.
- 제목은 덮어쓰지 않는다: 값이 다르면 새 행. 같은 제목이 A→B→A로 돌아오면 두 번째 A는 같은 키라 남지 않는다(한계).
- 제목 줄의 시각: 그 줄 바로 앞의 `timestamp`. 파일 맨 앞이면 파일 수정 시각.
- 파일별 오프셋으로 증분(usage 수집기와 같은 방식). 파일이 줄면 처음부터 다시 읽되 키 때문에 중복은 없다.
- 소스 JSONL이 지워져도 행은 그대로(테스트).
- 삭제는 사용자의 명시적 동작으로만: CLI `prompts delete --uuid|--session --yes`, 페이지의 삭제 버튼(같은 출처·페이지
  토큰·JSON만 받는 기존 POST 규칙). 삭제하면 `deleted` 표에 키만 남겨, 다음에 다시 읽어도 되살아나지 않는다.

### 3. 비밀값 가림 (결정론적)

`redact.py`의 정규식 목록으로 저장 직전에 가린다: 개인키 블록, `sk-ant-`, OpenAI `sk-`, Stripe, AWS 액세스 키 ID·
`aws_secret_access_key = …`, GitHub(`ghp_` 등, `github_pat_`), GitLab, Slack, Google API 키, Hugging Face, RunPod,
npm, JWT, `Bearer`/`Authorization: token|basic`, URL 안의 비밀번호, `password=`·`api_key:`·`token=` 같은 대입.
일치한 부분만 `[REDACTED:<종류>]`로 바꾸고(문장은 읽을 수 있게), 항목마다 종류별 개수를 `redactions`에 남긴다.
`orig_len`은 가리기 전 글자 수. 패턴은 넉넉하게 잡는다(오탐은 글자 몇 개, 미탐은 비밀 저장).

### 4. moni_token 숫자와 잇기

프롬프트마다 같은 세션의 다음 프롬프트 직전까지 usage.db의 호출 수·토큰(입력+출력+캐시 읽기+캐시 쓰기)·정가 USD·
도구 호출 수·걸린 시간을 `stats`에 둔다(서브에이전트 호출 포함 — 같은 `sessionId`). 다음 프롬프트 뒤 1시간(마지막
프롬프트는 마지막 호출 뒤 24시간)이 지나면 `final`로 굳힌다. 다시 셀 때 호출이 더 적게 나오면(usage.db 재생성) 덮어쓰지
않는다. 커밋은 gh-traffic이 이미 저장한 `gh_commits`(일별 개수)에서 저장소 이름 = 프로젝트 폴더 이름일 때만 붙인다.
새 네트워크 호출은 없다.

### 5. 언제 읽나

- `check`(예약 작업, 2분마다): usage 수집 직후 `promptlog.run` — 수집, 숫자 갱신, 때가 되면 Mnemento 사본.
- `/prompts` 페이지를 열 때: 증분 수집과 숫자 갱신만.
- 지도 서버의 5초 수집 스레드에는 넣지 않았다(페이지와 `check`로 충분, 상주 부담 최소).

### 6. 페이지 `/prompts`

켜져 있을 때만 상단 탭. `git log`처럼 한 줄 한 프롬프트(첫 줄만, 누르면 전문), 연속된 같은 세션은 세션 머리(최신
제목 — 사용자가 붙인 제목 우선, 제목 이력, PR 링크, 그날 커밋, `vscode://anthropic.claude-code/open?session=<id>`)
아래에 묶는다. 압축 요약도 한 줄(배지). 필터: 프로젝트, 기간(GET). 검색: SQLite FTS5 `trigram`(부분 일치, 한국어 가능),
3글자 미만 단어는 LIKE. 차트 3개는 서버에서 그린 SVG(CDN 없음): 프롬프트별 토큰(최근 120), 하루 프롬프트 수, 가장 비싼
프롬프트 10개.

### 7. Mnemento 사본 (선택)

- 조건: `[prompt_log] mnemento`(기본 true) + Mnemento DB 경로(`[prompt_log]` → `[gh_traffic]` → `MNEMENTO_DB`)와
  인터프리터가 있고, 기록 형식 `cc_prompt_log`가 **series로 등록되어 있을 때**. 등록 여부는 DB를 읽기 전용으로 열어 본다.
  등록되어 있지 않으면 프로세스를 띄우지 않고 `NotRegistered` 상태만 남긴다. **등록은 사용자 승인 후**(이 작업에서는
  실제 Mnemento DB에 등록하지 않았다).
- 쓰기: gh-traffic과 같은 `mnemento_writer.py`를 Mnemento 자신의 인터프리터로(`-I`) 실행, `mnemento.series.ingest`만
  사용(LLM 경로 없음). 한 번에 한 배치(최대 2,000행), `check`에서 `mnemento_every_min`(기본 60분)마다 최대 한 번.
  배치는 `revert_batch`로 되돌릴 수 있다.
- 고정 id(`entry_id` = 위 키)라 다시 보내도 중복이 생기지 않고, 이미 보낸 항목은 `mnemento_sync`에 적어 다시 보내지
  않는다. 프롬프트는 숫자가 `final`이 된 뒤에만 보내 한 번 쓴 점을 다시 고치지 않는다(배치마다 따로 되돌릴 수 있게).
- 로컬이 원본이다. Mnemento가 없거나 실패해도 로컬 쓰기는 이미 끝났고 되돌리지 않는다. 로컬에서 지운 항목의
  Mnemento 사본은 남는다(CLI가 알려 줌; 지우려면 Mnemento에서 배치를 되돌린다).
- 스키마 제안: [`docs/mnemento-schemas/cc_prompt_log.json`](../mnemento-schemas/cc_prompt_log.json) — series,
  `series_key: [entry_id]`, `time_field: at`(date-time, `instant`), measures `chars, tokens, tool_calls, duration_s`,
  그 밖에 `session_id, project, kind(enum), source(enum), text, redacted`.
- Mnemento를 자연어로 조회하면 Mnemento의 LLM을 쓴다. 그 비용은 사용자가 조회할 때 고르는 것이며, moni_token은
  Mnemento를 조회하지 않는다.

### 8. 추가 결정 2026-12-14 (사용자 결정, 이슈 #23 후속)

**슬래시 명령 저장.** 사람이 친 슬래시 명령은 명령 이름 + 인자만 저장한다. 실측(2026-12-14, 필드·태그 이름과 개수만
센 스크립트): `origin.kind = human`이고 `<command-message>`로 시작하는 줄 36개(인자 있음 26, `<command-args>` 없음 10),
`origin`이 없는 옛 형식으로 `<command-name>`으로 시작하는 줄 47개(인자는 모두 빈 값), `<local-command-stdout>` 39개,
`<local-command-caveat>`(`isMeta`) 49개.
- 저장: `<command-message>`·`<command-name>`으로 시작하는 감싸개에서 `<command-name>`(이름 꼴 `/?[A-Za-z0-9][\w:.-]*`만)과
  `<command-args>`를 꺼내 `"/name args"`(인자가 없으면 `"/name"`)로 만든다. `origin`이 있으면 `human`일 때만, `isMeta`·
  사이드체인·서브에이전트 줄은 그대로 제외. 그 줄의 나머지 글은 버린다.
- 여전히 제외: 명령 출력(`<local-command-stdout>`·`<local-command-stderr>`·`<local-command-caveat>`), 하네스가 넣는
  스킬 본문(`isMeta` 줄), 훅 출력, 시스템 알림, `!` 셸 입출력, 그 밖에 사람이 치지 않은 모든 글.
- 기존 로그 다시 읽기: `EXTRACT_VERSION`(meta `extract_version`)이 오르면 파일 오프셋을 한 번 지우고 처음부터 다시
  읽는다. 키(`uuid`) 때문에 중복은 없고, 묘비(`deleted`)에 있는 키는 되살아나지 않는다.

**세션당 프로젝트 이름 하나.** 줄마다의 `cwd` 대신 세션이 시작한 폴더(메인 세션 파일 `<session>.jsonl`의 첫 `cwd`의
마지막 폴더 이름)를 쓴다. `entries`는 덧붙이기 전용(UPDATE 트리거)이라 고치지 않고, 별도 표
`session_project(session_id, project, via)`를 두어 목록·필터·페이지·CLI·Mnemento 사본이 모두
`COALESCE(session_project.project, entries.project, project_dir)`를 읽는다. 기존 행도 그래서 바로 고친 이름으로 보인다.
- `via = 'file'`: 그 세션 자신의 파일에서 읽은 값(우선). `via = 'line'`: 자기 파일이 없어 다른 세션 파일의 줄이나
  가장 이른 행의 `project`로 채운 값(자기 파일을 읽으면 `file`로 바뀜).
- Mnemento: 한 번 쓴 점은 고치지 않으므로, 세션 이름이 정해지기 전(`session_project` 행이 없으면)에는 보내지 않는다.
  `cc_prompt_log`의 `project` 설명과 `source` enum(`slash_command`)도 맞췄다.
- 대안(기각): `entries`를 새 표로 옮겨 다시 쓰기 — 덧붙이기 전용 원칙과 묘비·FTS 연결을 깨뜨린다. 읽을 때 매번
  JSONL을 열어 첫 cwd 계산 — 지워진 로그에서는 못 하고 느리다.

## 근거

- 사용자 결정(2026-12-13)이 규칙 1의 예외를 명시적으로 승인했다. 저장 범위를 "사람이 쓴 것 + Claude Code가 이미 쓴
  요약"으로 좁혀, 답변·도구 출력·파일 내용은 여전히 남기지 않는다.
- `origin.kind`는 Claude Code 2.1 이후 사람 입력을 가장 직접적으로 알려 주는 필드다(실측: peer·task-notification이
  `user` 줄로 섞여 있어 `isMeta`만으로는 부족). 옛 로그를 위해 감싸개·중단 표시 제외 규칙을 함께 둔다.
- 별도 파일·덧붙이기 전용·묘비는 "로그가 지워져도 남는다"와 "삭제는 사용자만"을 함께 만족한다.

## 대안

- **usage.db에 표 추가**: 스키마 변경 때 재생성되는 구조와 맞지 않고, 숫자 전용 DB라는 성격이 흐려진다. 기각.
- **LLM 요약·분류**: 규칙 2 위반. Claude Code가 이미 쓴 제목·압축 요약을 쓴다. 기각.
- **제목을 세션당 한 행으로 덮어쓰기**: 이력 요구와 맞지 않는다. 기각.
- **Mnemento를 원본으로**: 사용자 결정은 "로컬이 원본"이며, Mnemento가 없어도 동작해야 한다. 기각.
- **Mnemento entity 형식 + `record`**: Keeper(LLM) 경로를 탈 수 있다. series + `ingest`만 결정론적이다. 기각.

## 결과

- 새 모듈: `promptlog.py`(수집·저장·숫자·삭제·Mnemento), `redact.py`, `promptpage.py`. 설정 `[prompt_log]`,
  CLI `moni-token prompts …`, `open prompts`, 페이지 `/prompts`와 POST `/api/prompts/delete`.
- 테스트: 제외 대상이 저장되지 않음(합성 픽스처), 덧붙이기 전용·중복 없음·JSONL 삭제 후에도 유지·제목 이력, 비밀값
  가림, 숫자 연결, 꺼짐 기본값, 네트워크·LLM 없음, Mnemento(미등록이면 건너뜀, 중복 없음, 실패해도 로컬 유지, 임시
  Mnemento DB에 실제 쓰기), 페이지·삭제 POST 보안.
- 한계: 같은 제목으로 되돌아간 이력(A→B→A)의 두 번째 A는 남지 않는다. gh_commits 날짜는 UTC라 로컬 날짜와 하루
  어긋날 수 있다. 다른 PC·클라우드 세션의 프롬프트는 로컬 로그에 없어 담기지 않는다.
