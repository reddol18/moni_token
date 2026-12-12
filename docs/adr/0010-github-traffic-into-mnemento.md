# ADR-0010: GitHub 트래픽을 Mnemento에 — GitHub 읽기 예외, 허용 목록, 결정론적 시계열 쓰기, /github 페이지

- 상태: 채택 (issue https://github.com/reddol18/moni_token/issues/19, 2026-12-03). 시계열 유형 4개는 사용자가 2026-12-03 승인했고 같은 날 실제 Mnemento DB에 등록했다(Mnemento ADR-0016).
- 관련: CLAUDE.md 절대 규칙 1(원문 미저장)·2(LLM 0회)·3(아무것도 밖으로 보내지 않음), ADR-0004(127.0.0.1 서버), ADR-0008(AWS 비용 예외)

## 맥락

사용자는 공개 저장소(pnu_api_mcp, web-protection-skill, play-launch-skill, moni_token, …)를 사람들이 어떻게 찾고 쓰는지
오래 지켜보고 싶어 한다(2026-12-02 요청). GitHub는 트래픽을 **14일치만** 보관하고, 웹 화면(Insights → Traffic)과 REST API가
같은 창을 보여 준다. 저장하지 않으면 사라진다.

| `gh api` 경로 | 돌려주는 것 | 단위 |
|---|---|---|
| `repos/{o}/{r}/traffic/views` | 합계·순방문, 날짜별 목록 | 일(UTC 자정 기준) |
| `repos/{o}/{r}/traffic/clones` | 합계·순클론, 날짜별 목록 | 일 |
| `repos/{o}/{r}/traffic/popular/referrers` | 상위 10개 유입 경로의 14일 합계 | 날짜별 분해 없음 |
| `repos/{o}/{r}/traffic/popular/paths` | 상위 10개 경로의 14일 합계 | 날짜별 분해 없음 |
| `repos/{o}/{r}` | 스타·포크·구독자·열린 이슈 | 스냅숏 |

출처: https://docs.github.com/en/rest/metrics/traffic . 트래픽은 푸시 권한이 있어야 읽힌다.
실측(2026-12-03): 날짜별 목록은 0인 날도 포함해 14~15일을 돌려준다. 저장소마다 마지막 날이 다를 수 있다(12-01, 12-02).

규칙 3은 네트워크 전송을 금지하고, 규칙 2는 실행 중 LLM 호출을 금지한다. Mnemento의 자연어 입력(`ingest_preview`/
`ingest_apply`)과 MCP `record`는 LLM을 부른다.

## 결정

### 1. 네트워크 예외의 범위 (ADR-0008과 같은 틀)

- **선택 기능, 기본은 꺼짐.** `config.toml`의 `[gh_traffic] enabled = true`일 때만 `collect`가 동작한다. 꺼져 있으면
  프로세스를 하나도 띄우지 않는다(테스트: `subprocess.run/Popen/call/check_output`을 막은 채 `collect`·CLI·페이지가 돈다).
- 사용자가 직접 치는 `gh-traffic check`(호출 1회)와 `collect --dry-run`(쓰지 않음)은 꺼져 있어도 돈다. 켜기 전에 확인하는 용도.
- 나가는 것은 **사용자의 기존 `gh` 로그인으로 하는 읽기 전용 GET**뿐. moni_token은 토큰을 읽지도 저장하지도 않고,
  로컬 데이터(로그·토큰 수·경로)를 보내지 않는다. moni_token 자신은 소켓을 열지 않는다(`gh`가 연다).
- `gh`의 오류 문장은 저장·출력하지 않고 코드만 남긴다(`NotLoggedIn`, `RateLimited`, `Forbidden`, `NotFound`, `NoNetwork`, `Timeout`, `Error`).
- `gh` 환경: `GH_PROMPT_DISABLED=1`, `GH_NO_UPDATE_NOTIFIER=1`(gh 자체의 업데이트 확인 호출도 막음), 페이저·색 끔, 30초 제한,
  셸 없이 인자 목록, 창 없음.

### 2. 허용 목록 (`gh_traffic.guard`)

| 명령 | 조건 |
|---|---|
| `gh repo list` | 플래그는 `--source`·`--no-archived`·`--json nameWithOwner,isPrivate,issues,pullRequests`·`--limit N`(필수)과 `--visibility public`(선택)만, 각각 한 번. **2026-12-12 사용자 승인으로 변경**([ADR-0013](0013-private-repos-and-open-counts.md)): `include_private = true`일 때만 `--visibility public`을 빼서 비공개 저장소도 받는다(기본 false면 이전처럼 `--visibility public`). 같은 호출이 저장소마다 비공개 여부와 열린 이슈·열린 PR 수를 준다. `--visibility private`·`internal`·다른 필드·`--fork`·`--jq`·소유자 인자는 거부 |
| `gh api repos/{owner}/{name}` | 인자는 경로 하나뿐 |
| `gh api repos/{owner}/{name}/traffic/{views\|clones\|popular/referrers\|popular/paths}` | 인자는 경로 하나뿐 |
| `gh api repos/{owner}/{name}/commits?since=YYYY-MM-DDT00:00:00Z&per_page=100[&page=2\|3]` | **2026-12-03 사용자 승인으로 추가**(issue https://github.com/reddol18/moni_token/issues/21, [ADR-0012](0012-commit-days-and-remote-sessions.md)). 인자는 경로 하나뿐, 쿼리는 이 모양 그대로(UTC 자정의 실제 날짜, `per_page=100`, 2·3쪽만). `sha`·`author` 등 다른 매개변수 금지 |

- `-X`/`--method`, `-f`/`-F`, `--input`, `-H`, (커밋 경로의 위 모양 밖의) 쿼리 문자열(`?`), 다른 경로(`user`, `graphql`, `issues` 등), `gh auth`,
  `gh repo view/delete` 등은 모두 `NotAllowed`로 거부하고 프로세스를 띄우지 않는다. 저장소 이름은 GitHub 규칙의 안전한
  부분집합(`.`·`..` 금지)으로 검사한다.
- 로그인 확인은 별도 `gh auth status`를 허용하지 않고 `gh repo list` 호출 자체로 한다(이슈의 허용 목록을 넓히지 않음).
- 테스트가 `gh_traffic.py`의 AST에서 모든 `.call([...])` 지점(커밋 호출을 더해 4곳)의 인자 모양과, `subprocess` 사용이 `_default_run` 한 곳뿐임을
  검사한다. 다른 모듈에는 `/traffic/`, `"repo", "list"` 문자열이 없어야 한다(`test_no_llm`).

### 3. Mnemento 쓰기 — 결정론적 시계열 API만

- `mnemento.series.ingest(ledger, type, rows, by=, source=)`만 쓴다. `ingest_preview`/`ingest_apply`, MCP `record`/`record_series`,
  `Keeper`는 쓰지 않는다(테스트가 문자열·import로 확인).
- **Mnemento를 어떻게 부르나.** moni_token은 의존성이 0개다. Mnemento는 `jsonschema`·`tzdata`(그리고 MCP용 `mcp`)가 필요하고
  파이썬 3.11 venv에 있다. 선택지:
  | 방법 | 문제 |
  |---|---|
  | `pyproject`에 경로 의존(`../mnemento-runtime`) | uv는 extra까지 잠금 파일을 풀므로, 그 폴더가 없는 사용자는 `uv sync`부터 실패 |
  | git 의존(`mnemento @ git+https://…`) | 설치 때 네트워크, `mcp` 등 무거운 의존이 moni_token 환경에 들어옴, `uv sync`가 지우기도 함 |
  | Mnemento의 `src`와 site-packages를 `sys.path`에 추가 | 파이썬 버전이 다르면(3.11 vs 3.12+) `rpds-py` 같은 확장 모듈이 깨짐 |
  | **Mnemento 자신의 인터프리터로 작은 쓰기 스크립트 실행** | 프로세스 하나가 더 뜸 |
  → 마지막을 택했다. `mnemento_writer.py`를 `<mnemento python> -I -X utf8 mnemento_writer.py`로 실행하고 행을 stdin JSON으로
  넘긴다. `-I`라 `PYTHON*` 환경 변수와 스크립트 폴더가 `sys.path`에 들어가지 않는다. 인터프리터 찾기: `mnemento_python` →
  `mnemento_dir/.venv` → 현재 인터프리터에 `mnemento`가 설치돼 있으면 그것. 없으면 `MnementoNotInstalled`로 건너뛴다.
- **DB 경로**: `mnemento_db` → `MNEMENTO_DB` 환경 변수. 파일이 없으면 거부한다(오타로 새 DB가 생기지 않게). Mnemento 기본값
  (`~/.mnemento/mnemento.db`)으로 조용히 떨어지지 않는다.
- **유형이 등록돼 있어야 한다.** 쓰기 스크립트는 네 유형이 모두 series로 등록돼 있지 않으면 아무것도 쓰지 않는다(`NotRegistered`).
  등록은 사용자 승인 후 `docs/mnemento-schemas/*.json`을 `MNEMENTO_SCHEMAS` 폴더에 넣는 것으로 한다(MCP 서버가 시작 때 `load_dir`).
  moni_token은 유형을 등록하지 않는다.
- **batch.** Mnemento의 batch는 유형 하나 단위라, 한 번의 실행 = **유형마다 batch 하나(최대 4개)**. 이슈의 "실행 하나 = batch 하나"와
  다르다(설계 차이). 실행 단위로 되돌리려면 `~/.moni_token/gh_traffic.json`의 `last_batches`를 `revert_series_batch`/`revert_batch`로
  차례로 되돌린다. 실행 안에서는 전부 아니면 전무: 뒤 유형이 거부되면 이미 쓴 이 실행의 batch를 되돌린다.
- **같은 날 두 번째 실행은 batch를 만들지 않는다.** `ingest`는 바뀐 점이 없어도 빈 batch를 남기므로, 쓰기 스크립트가 먼저
  `ingest`와 같은 기준(저장된 doc과 같음)으로 비교해 모두 같으면 그 유형은 `batch_id=None, unchanged=n`으로 끝낸다.
- `check`는 DB를 SQLite 읽기 전용(`?mode=ro`)으로 열어 `schemas` 표만 본다. 마이그레이션도 쓰이지 않는다(테스트: 파일 바이트 동일).

### 4. 시계열 유형 (제안, 승인 필요)

| 유형 | 키 | 시점(일) | 측정값 |
|---|---|---|---|
| `gh_repo_traffic` | repo | `day` (UTC 날짜) | views, view_uniques, clones, clone_uniques |
| `gh_repo_referrer` | repo, referrer | `snapshot_on` (현지 날짜) | count_14d, uniques_14d |
| `gh_repo_path` | repo, path | `snapshot_on` | count_14d, uniques_14d |
| `gh_repo_stats` | repo | `snapshot_on` | stars, forks, watchers, open_issues |

- `repo`는 `owner/name`(예: `reddol18/pnu_api_mcp`). 다른 owner의 저장소를 추가해도 겹치지 않게.
- 트래픽 날짜는 GitHub가 UTC 자정에 맞추므로 UTC 날짜. 한쪽 목록에만 있는 날은 다른 쪽을 0으로(같은 14일 창).
- 유입 경로·경로는 날짜별 분해가 없어 **스냅숏 날의 14일 합계**를 저장한다. 연속 스냅숏을 더하면 안 된다(설명에 명시).
- `watchers`는 `subscribers_count`(알림 구독자). `watchers_count`는 API 역사상 스타 수와 같아서 쓰지 않는다.
  `open_issues`는 GitHub 정의대로 열린 PR을 포함.
- 경로의 `title`은 저장하지 않는다(바뀌면 점이 갱신되어 잡음이 됨, 질의에 필요 없음).
- 정의 파일: `docs/mnemento-schemas/` (Mnemento `SchemaDef.from_dict`로 검증하는 테스트 있음).

### 5. 일정 — 매일 1회 Windows 작업 스케줄러

- `moni-token gh-traffic install-task [--at 09:00]`: 작업 `moni_token gh-traffic`, 매일, `-StartWhenAvailable`(그 시각에 PC가 꺼져
  있었으면 켜진 뒤 실행), 30분 제한, 배터리에서도 실행(`--no-battery`로 끔). `uninstall-task`로 제거.
- 지도 서버(`moni_token map`) 안의 단계로 넣지 않은 이유: 지도는 로그인 동안 상주하는 서버라 하루 한 번 작업과 성격이 다르고,
  지도가 꺼져 있으면 수집도 멈춘다. ADR-0008(AWS)은 10분 주기라 상주 스레드가 맞았지만 이건 하루 1회다. 별도 작업이 더 단순하고
  실패해도 지도에 영향이 없다. 놓친 날은 14일 안이면 다음 실행이 채운다.
- 실패: `gh` 없음·미로그인·호출 한도·네트워크·시간 초과면 그 실행 전체를 건너뛰고 한 줄 상태만 남긴다. 저장소 하나가 `Forbidden`/
  `NotFound`면 그 저장소만 건너뛴다. DB·Mnemento가 없으면 GitHub를 부르기 전에 멈춘다.

### 6. 표시 — `/github` 페이지 (사용자 결정 2026-12-03: 상태줄에는 넣지 않음)

- 지도 서버의 `/github` (사용량·`/accuracy` 옆). 켜져 있을 때만 상단 메뉴에 링크. 꺼져 있으면 페이지는 "꺼짐 — 켜는 방법" 안내만.
- Mnemento DB를 표준 라이브러리 `sqlite3`로 **읽기 전용**(`?mode=ro`) 열어 `series_points`를 읽는다. 그래서 페이지는 Mnemento
  파이썬 패키지 없이도 돈다(대신 Mnemento의 저장 형식 `series_points(type, key, t, doc)`에 묶인다 — 형식이 바뀌면 이 페이지를 고친다).
- 저장소별: 최근 30일 날짜별 조회·클론 막대(SVG, 서버에서 템플릿으로 생성, 수집 안 된 날은 점선), 최신 스냅숏의 상위 유입 경로·경로,
  스타·포크·워처·열린 이슈와 직전 스냅숏 대비 증감. 문자열은 en/ko 카탈로그(`p.g.*`).
- DB 미지정·파일 없음·읽기 실패·유형 미등록·Mnemento 미설치를 각각 한 문장으로 알린다. 저장된 데이터가 있으면 같이 보여 준다.
- 상태줄은 이 기능을 모른다(테스트: `statusline.py`에 `github`·`gh_traffic` 없음).

### 7. 원문 미저장(규칙 1)과의 관계

저장하는 것은 숫자, 저장소 이름, GitHub가 집계한 유입 사이트 이름과 경로(저장소의 URL 경로, ADR-0013부터 비공개 저장소 포함)뿐이다. 대화·파일 내용·명령 문자열은 없다.
`~/.moni_token/gh_traffic.json`에는 마지막 실행의 시각·호출 수·행 수·오류 코드·batch id만.

## 대안

- **GitHub REST를 moni_token이 직접 호출(urllib)**: 토큰을 moni_token이 다뤄야 하고 `test_no_llm`의 네트워크 모듈 금지를 풀어야 한다. 기각.
- **MCP `record_series`**: 상태줄·예약 작업은 MCP를 부를 수 없다. 기각.
- **로컬 SQLite(usage.db)에 저장**: 사용자가 원한 것은 Mnemento에서 자연어로 묻는 것. 기각.
- **주 단위(`per=week`)**: 일 단위에서 주는 계산할 수 있지만 반대는 안 된다. 쿼리 문자열도 허용 목록에서 빠짐.
- **지도 서버 상주 스레드**: 5절 참조.

## 결과

- 실제 실행(2026-12-03, 사용자 저장소, 임시 Mnemento DB): `check` 1회(공개·원본·보관 아님 26개, 실제 DB는 읽기 전용으로 유형 미등록 확인),
  `collect --dry-run` 3개 저장소 16회, 임시 DB에 26개 저장소 `collect` 131회(약 62초, 452점 = traffic 364·referrer 16·path 46·stats 26,
  batch 4개), 같은 날 두 번째 `collect` 3개 저장소 16회 → 53점 모두 `unchanged`, batch 0개. 결정론적 QuerySpec 질의로
  `reddol18/pnu_api_mcp` 일별 조회 14점을 읽음. 실제 Mnemento DB에는 아무것도 쓰지 않았다.
- 테스트: 허용 목록·호출 지점 AST, 오류 코드, 응답→행 변환(합성 견본), 저장소 목록 규칙, 꺼짐 = 프로세스 0, 미로그인 = 전체 건너뜀,
  `Forbidden` 저장소만 건너뜀, 임시 DB에서 겹치는 날 갱신·같은 날 재실행 unchanged·되돌리기·질의, 미등록 = 쓰지 않음, `check`가 DB를
  바꾸지 않음, `/github` 켜짐/꺼짐/누락 상태 en/ko, 메뉴 링크. Mnemento가 옆 폴더에 없으면 Mnemento 쓰기 테스트는 건너뛴다.
