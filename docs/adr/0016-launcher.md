# ADR-0016: 런처 — 페이지에서 VS Code 창 하나로 여러 프로젝트와 Claude 터미널 열기

- 상태: 채택 (2026-12-14)
- 요청: **사용자 2026-12-13** (이슈 https://github.com/reddol18/moni_token/issues/25)
- 관련: CLAUDE.md 절대 규칙 2(LLM 0회), 3(전송 없음), 4(로그 읽기 전용), ADR-0004(127.0.0.1 서버),
  ADR-0008·0010(외부 프로그램은 고정 허용 목록·인자 목록으로만)

## 맥락

사용자는 Claude Code 세션 여러 개를 동시에 돌리며, 지금은 프로젝트마다 VS Code 창을 따로 연다. moni_token 페이지에서
프로젝트를 골라 **창 하나**(다중 루트 작업 영역)에 모두 열고, 프로젝트마다 `claude` 터미널을 하나씩 띄우길 원한다.

지금까지 moni_token 페이지는 읽고 보여 주기만 했다(설정 스위치 제외). **페이지에서 프로세스를 띄우는 것은 처음**이다.

실측(2026-12-14, 이 PC의 VS Code 1.150.0, 설치 폴더의 `workbench.desktop.main.js`를 읽어 확인, 네트워크 없음):

- 설치 구조: `bin\code.cmd`가 `"%~dp0..\Code.exe" "%~dp0..\c1c08d4bc3\resources\app\out\cli.js" %*`를
  `ELECTRON_RUN_AS_NODE=1`로 실행한다(버전별 폴더 안에 `cli.js`).
- `task.allowAutomaticTasks`: `enum ["on","off"]`, 기본 `"off"`, scope APPLICATION, restricted. 작업 영역 파일로는
  켤 수 없다.
- `RunAutomaticTasks`(`workbench.contrib.runAutomaticTasks`): 신뢰한 작업 영역에서만, **창마다 한 번**
  (`_hasRunTasks` 플래그) 실행한다. 사용자가 명시적으로 `"off"`로 두지 않았으면 작업 영역마다 한 번 알림을 띄워
  묻고(Allow → 사용자 설정에 `"on"` 저장), `"on"`이면 묻지 않고 실행한다. 작업 영역 파일(`.code-workspace`)의
  `tasks`도 대상이다(설정 대상 종류 5 = 작업 영역 파일).
- 다시 실행되는 계기는 신뢰 상태 변경뿐이고 그때도 `_hasRunTasks`로 막힌다. **열려 있는 창에 나중에 폴더를 더해도
  `folderOpen` 작업은 다시 돌지 않는다.**
- `terminal.integrated.profiles.windows`는 restricted(신뢰한 작업 영역에서만 적용). 프로필에는 `cwd` 속성이 없다
  (`path`, `args`, `overrideName`, `icon`, `color`, `env`).
- `terminal.integrated.defaultLocation`: `"editor" | "view"`.

## 결정

### 1. 페이지와 저장

- `GET /launch`(서버 페이지 탭 "런처"). 동작은 모두 POST: `/api/launch/root|open|reopen|add|rename|delete`.
- 루트: `config.toml`의 `[launcher] root`. 페이지에서 저장하면 그 줄만 다시 쓴다(다른 줄·주석 유지, 다시 읽어 검증).
- 프로젝트 목록: 루트 바로 아래 폴더만(더 깊이 훑지 않음). usage.db `calls.cwd`로 마지막 활동, 7일 토큰, 그 폴더
  자체에서 돈 메인 세션 유무(= `claude -c`로 이을 게 있는지)를 붙여 최근 순으로 정렬. 로그는 읽지 않는다.
- 최근 실행: usage.db `launches`(시각, 루트, `[{name, mode}]`, 작업 영역 파일 경로, 이름표). 로그로 다시 만들 수 없으니
  스키마 재구성 때 보존(PRESERVE). 본문 텍스트 없음.

### 2. 작업 영역 파일

`~/.moni_token/workspaces/launch-<YYYYMMDD-HHMMSS>.code-workspace`(이름은 `[A-Za-z0-9_-]{1,60}`만):

- `folders`: 고른 프로젝트(절대 경로, `/` 구분).
- `tasks`: 프로젝트마다 `{"label": "claude: <이름>", "type": "shell", "command": "claude", "args": [] | ["-c"],
  "options": {"cwd": <폴더>}, "isBackground": true, "presentation": {"panel": "dedicated", ...},
  "runOptions": {"runOn": "folderOpen", "instanceLimit": 1}}`. 명령 문자열을 우리가 조립하지 않는다(경로는 `cwd`로).
- `settings`: `terminal.integrated.defaultLocation: "editor"`, 프로젝트마다 터미널 프로필 `claude: <이름>`
  (수동 대체 수단). 프로필에 `cwd`가 없어서 `powershell.exe -NoLogo -NoExit -Command "Set-Location -LiteralPath
  '<폴더>'; claude[ -c]"` — 폴더 경로가 아래 3의 검사를 통과해 따옴표·`$`·`;` 등이 없을 때만 만들어진다.
- `task.allowAutomaticTasks`는 넣지 않는다(작업 영역에서 무시되는 APPLICATION 설정). 처음 한 번 VS Code가 묻는 알림에서
  사용자가 Allow를 누르는 것으로 대신하고, 페이지와 README에 적는다.

### 3. 경로 검사 (요청마다, 무엇이든 쓰거나 띄우기 전에)

- 루트: 한 줄 문자열, 260자 이하, `' " \` $ ; & | < > % ! ^`와 제어 문자 없음, 절대 경로(Windows는 드라이브 문자),
  UNC(`\\`, `//`) 아님, 실제로 있는 폴더, `resolve()` 결과도 UNC 아님(네트워크 드라이브 매핑 차단).
- 프로젝트: 이름이 `\.?\w[\w.\- ]{0,99}`(구분자·`..`·따옴표 불가, 끝이 `.`/공백 불가), 그 자리가 심볼릭 링크·정션이면
  거부(루트 안을 가리켜도), 실제 폴더, `resolve()`한 부모가 루트와 같음.
- 요청 본문: 동작마다 정해진 키만(`LAUNCH_FIELDS`), 프로젝트 1~20개, 중복 불가, mode는 `new|continue`.
- 다시 열기·추가는 저장된 루트가 지금 루트와 같을 때만, 그리고 모든 프로젝트를 다시 검사한다.

### 4. 띄우는 프로세스: VS Code CLI 하나

- argv = `[Code.exe, cli.js, <작업 영역 파일>]`, `shell=False`, stdin/stdout/stderr DEVNULL, 30초 제한,
  `CREATE_NO_WINDOW`. 작업 영역 파일은 우리 `workspaces` 폴더 안, `.code-workspace`, 검사한 이름일 때만.
- **`code.cmd`를 실행하지 않는 이유**: Windows에서 `.cmd`/`.bat`은 인자 목록으로 넘겨도 항상 `cmd.exe`가 해석하고,
  `cmd.exe`의 따옴표 규칙은 CreateProcess와 달라 인자 주입이 생긴다(BatBadBut 계열, 2024). 그래서 `code.cmd`가
  실행하는 짝을 직접 실행한다: `code.cmd` 텍스트를 **읽어서** 버전 폴더 이름을 얻고(실행 안 함), 없으면 예전 평평한
  구조, 그다음 가장 새 버전 폴더의 `cli.js`. 환경 변수 `ELECTRON_RUN_AS_NODE=1`은 `code.cmd`와 같다.
- 찾는 곳: PATH의 `code`(→ 설치 폴더), `%LOCALAPPDATA%\Programs\Microsoft VS Code`, `%ProgramFiles%\Microsoft VS Code`.
  없으면 페이지에 "VS Code를 찾지 못함"(503).
- 자식 환경에서 `VSCODE_*`, `ELECTRON_*`, `CLAUDECODE`, `CLAUDE_CODE_*`를 뺀다: VS Code 터미널에서 띄운 서버가 그 창의
  IPC 훅을 넘기거나, 새 `claude`가 다른 세션 안에서 도는 것으로 착각하지 않게.
- 그 밖의 명령은 없다. `claude`는 우리가 띄우지 않는다(VS Code가 작업으로 띄움). Mac/Linux는 PATH의 `code` 스크립트를
  셸 없이 직접 실행한다.

### 5. 요청 보호

기존 스위치와 같다: Host가 `127.0.0.1:<port>`/`localhost:<port>`, Origin이 같은 서버, `Sec-Fetch-Site` same-origin,
프로세스마다 새로 만드는 토큰(`X-Moni-Token`, 서버가 낸 페이지에만 들어감), `application/json`, 4096바이트 이하.
거부할 때도 본문을 (크기 제한 안에서) 먼저 읽고 403을 돌려준다 — 읽지 않은 데이터를 둔 채 소켓을 닫으면 Windows가
연결을 리셋해 클라이언트가 403 대신 `ConnectionAbortedError`를 보던 문제(서버 테스트가 가끔 실패하던 원인)도 함께 고침.

### 6. 열린 창에 프로젝트 더하기

- 그 실행의 작업 영역 파일을 다시 쓰고(폴더·작업·프로필 추가; 원자적 교체), CLI로 그 파일을 다시 연다. 열린 창이면
  VS Code가 파일 변경을 받아 탐색기에 폴더를 더하고 창을 앞으로 가져오며, 닫혀 있었으면 모든 터미널과 함께 열린다.
- 위 실측대로 열린 창에서는 새 폴더의 `folderOpen` 작업이 돌지 않는다. 시도한 대안:
  - `code --add <폴더>`: 폴더만 더하고 터미널은 못 띄움 — 작업 영역 파일 갱신과 같은 효과라 쓰지 않음.
  - 창을 다시 불러오기(Reload Window)로 다시 실행: 밖에서 시킬 방법이 없고, 남아 있는 터미널 복원과 겹쳐 이미 도는
    프로젝트의 `claude`가 하나 더 뜰 수 있어 기각.
  - `vscode://anthropic.claude-code/open`: 터미널이 아니라 확장 패널이고, 마지막으로 포커스된 창·첫 폴더로 갈 수 있어 기각.
  - 결론(이슈의 마지막 수단): 페이지가 추가 직후와 도움말에 "그 창에서 `Tasks: Run Task` → `claude: <이름>`, 또는 터미널
    `+` 메뉴 → `claude: <이름>`" 한 번 클릭을 안내한다. 작업 영역 파일이 바뀌면 VS Code가 작업 목록·프로필을 다시 읽으므로
    그 이름이 바로 보인다.

## 근거

- 셸 없이 고정 실행 파일·인자 목록만: ADR-0008·0010과 같은 원칙. 공격면은 "우리가 쓴 작업 영역 파일 하나를 VS Code로
  여는 것"으로 줄어든다. 작업 영역 파일 내용(폴더·작업)은 위 검사를 통과한 값으로만 만들어진다.
- 작업 영역 파일을 쓰는 방식은 VS Code 공식 기능(다중 루트, 작업 영역 `tasks`, `runOn: folderOpen`)만 쓰고, 프로젝트
  폴더 안(`.vscode/`)에는 아무것도 쓰지 않는다.

## 대안

- `.vscode/tasks.json`을 각 프로젝트에 쓰기: 사용자의 저장소를 건드려서 기각.
- `code.cmd`를 인자 목록으로 실행: `cmd.exe` 해석을 피할 수 없어 기각(위 4).
- `Code.exe <파일>`만 실행(탐색기 "Code로 열기"와 같은 형태): 작동은 하지만 VS Code가 아직 안 떠 있으면 Code 주 프로세스가
  서버의 자식이 된다. `cli.js`는 Code를 분리해 띄우고 끝나므로 이쪽을 택함.
- 확장(Extension)을 만들어 터미널을 직접 띄우기: 설치·유지 부담이 커서 이번 범위 밖.

## 결과

- 새 파일: `launcher.py`(검사·작업 영역·CLI·기록), `launchpage.py`(페이지), 테스트 `tests/test_launcher.py`.
- `test_no_llm.py`의 subprocess 허용 목록에 `launcher.py` 추가. `launcher.py` 안에 `shell=True`·`Popen`·`os.system`이
  없고, 다른 모듈은 `cli.js`·`ELECTRON_RUN_AS_NODE`를 언급하지 않음을 테스트로 고정.
- `claude` 세션은 VS Code가 띄우므로 사용자 구독을 쓴다. moni_token 자신은 토큰을 쓰지 않는다.
- VS Code가 재시작 후 창을 복원하면 작업이 다시 실행된다(`claude -c`면 이어짐, 새 세션이면 새로 시작) — README에 적음.

## 보충 (2026-12-14, 이슈 https://github.com/reddol18/moni_token/issues/29): 탭·세션 이름 = 폴더 이름

- 위 2의 작업 label과 터미널 프로필 이름을 `claude: <이름>`에서 `<이름>`(프로젝트 폴더 이름)으로 바꾼다. 페이지의
  "열린 창에 추가" 안내(6)도 `<이름>`을 고르라고 쓴다.
- `claude`에 `-n <이름>`을 붙인다(`claude --help` 2.1.346: "Set a display name for this session (shown in the prompt
  box, /resume picker, and terminal title)"). 작업 args: 새로 열기 `["-n", {"value": <이름>, "quoting": "strong"}]`,
  이어서 열기 `["-c", "-n", {"value": <이름>, "quoting": "strong"}]`.
  - 작업이 `type: shell`이라 VS Code가 command·args를 한 줄로 이어 셸에 넘긴다. 그래서 이름은 VS Code의 strong
    인용(PowerShell·sh는 작은따옴표, cmd는 큰따옴표)으로 넘기고, 이름 자체는 3의 `name_ok`(문자·숫자·`_ . -`·공백,
    첫 글자는 `-` 불가)를 통과한 것만 쓴다 — 따옴표·`$`·`` ` ``·`;`가 없고 옵션으로 읽힐 수도 없다.
  - 수동 프로필의 명령줄은 `Set-Location -LiteralPath '<폴더>'; claude[ -c] -n '<이름>'`(sh는
    `cd '<폴더>' && exec claude[ -c] -n '<이름>'`). `_profile`이 `name_ok`를 다시 확인한다.
- 이름이 VS Code 기본 프로필 이름(예: `PowerShell`)과 같은 폴더면 그 작업 영역 안에서는 기본 프로필을 덮는다 — 작업
  영역 범위에서만이고 해롭지 않아 그대로 둔다.
- `-n`이 세션 JSONL에 남기는 것: 미실측. 남긴다면 `custom-title` 레코드일 가능성이 크고, 그러면 프롬프트 기록(ADR-0015)은
  그 값을 `custom_title`로 한 번 저장하며(같은 값 반복은 한 번만), 세션 제목 표시는 `custom_title`이 `ai_title`보다 우선이라
  폴더 이름이 된다(`ai_title`은 제목 기록에 남음). 실제 런처 실행 후 레코드 종류를 개수로만 확인한다.

### 실측 후 수정 (2026-12-14, 같은 이슈): 자동 작업 하나 + 실행 중인 세션 보호

맥락(사용자 실측, `launch-20261214-152408.code-workspace`, content-agent·fund_agent·moni_token 모두 이어서):
1. 터미널이 하나만 떴다(moni_token 작업, 탭 제목 `moni_token (content-agent)`, 프로세스 `claude.exe -c -n moni_token`
   하나). 작업 영역 파일의 `tasks`는 첫 폴더(content-agent) 범위에 붙고, 같은 범위의 `runOn: folderOpen` 작업이 여럿이면
   마지막 하나만 남는 것으로 보인다(VS Code 내부 동작은 미확인, 관찰 결과로 판단).
2. moni_token의 `-c`가 다른 VS Code 창에서 이미 돌고 있던 세션(예전 `claude --continue`)을 이어, 한 세션에 프로세스 둘.

결정:
- **자동 작업은 하나만.** 프로젝트 작업에서 `runOptions.runOn`을 빼고(`instanceLimit: 1`, `presentation.panel:
  "dedicated"` 등은 유지), 맨 끝에 복합 작업 `{"label": "moni_token: open all", "dependsOn": [<프로젝트 label들>],
  "dependsOrder": "parallel", "problemMatcher": [], "runOptions": {"runOn": "folderOpen", "instanceLimit": 1}}`를 둔다.
  명령 없이 `dependsOn`만 있는 작업은 VS Code 문서 "Compound tasks"(https://code.visualstudio.com/docs/editor/tasks)의
  형식이다 — 이번 작업에서는 웹을 열지 않았고 알려진 스키마에 기댔다. label의 `:`은 `name_ok`가 받지 않는 글자라
  프로젝트 label과 겹칠 수 없다.
  - 프로젝트 작업은 `isBackground: true`인데 배경 패턴이 있는 problemMatcher가 없어 VS Code가 "끝남"을 알 수 없다.
    병렬이고 뒤에 오는 작업이 없으니 상관없다(복합 작업이 끝나지 않은 것으로 보일 수는 있음). 실제 창에서 확인할 것.
  - 탭 제목 뒤의 `(content-agent)`(작업 범위 = 첫 폴더)는 작업 영역 파일에 작업을 두는 한 남는다. 각 프로젝트의
    `.vscode/tasks.json`에 쓰면 없어지지만 프로젝트 폴더에 파일을 쓰게 되므로 하지 않는다.
  - 열린 창에 추가(6)·다시 열기: `folderOpen`은 창이 열릴 때 한 번만 돌므로(VS Code 1.150 RunAutomaticTasks), 이미 열린
    창에서는 복합 작업도 추가된 작업도 저절로 돌지 않는다 — 기존 안내(작업·프로필 `<이름>` 한 번 클릭)가 그대로 맞다.
    닫혀 있던 창이면 CLI가 창을 열고 복합 작업이 모두 띄운다. 다시 열기로 열린 창을 부르면 초점만 옮기고 아무것도
    다시 시작하지 않는다.
- **실행 중인 세션은 잇지 않는다.** 이어서로 요청된 프로젝트의 마지막 세션이 실행 중이면 그 프로젝트를 새 세션으로 쓴다
  (작업 args와 수동 프로필 모두). "실행 중"은 새로 정의하지 않고 에이전트 지도의 `agentmap.RUNNING_MS`(2분, 지도에서
  에이전트를 `running`으로 보이는 기준)를 그대로 쓴다. 대상은 `~/.claude/projects/<cwd 인코딩>/` 바로 아래 `*.jsonl`
  (메인 세션; 서브에이전트 로그는 하위 폴더)이고 인코딩도 `agentmap._encode_dir`을 쓴다. 읽는 것은 파일 시각(mtime)뿐,
  내용은 읽지 않는다. Windows에서는 폴더 이름 대소문자 차이를 casefold로 맞춘다.
  - usage.db의 호출 시각 대신 mtime을 쓰는 이유: 수집기는 주기적으로 돌아 늦을 수 있고, mtime은 사람이 입력만 해도 바로
    바뀐다.
  - 저장된 실행(`launches.projects_json`)에는 사용자가 고른 모드를 그대로 두고, 다시 열기·추가 때마다 다시 판정한다.
  - 응답에 `switched`(바꾼 프로젝트 이름 목록)를 넣고 페이지가 `p.ln.switched` 문구로 알린다. 추가에서는 판정은 모든
    프로젝트에 하되(닫힌 창이면 모두 다시 뜨므로) 알림은 새로 더한 프로젝트만 — 열린 창이면 기존 프로젝트의 세션은 그
    창 자신의 것이고 다시 돌지 않는다.
  - 한계: 2분 넘게 입력 없이 열려 있는 세션은 알아채지 못한다. 프로세스 목록을 보는 방법은 moni_token에 없던 새
    정의이고 명령줄 문자열을 다루게 되므로 이번에는 하지 않았다.

후속(이슈 https://github.com/reddol18/moni_token/issues/28): 복합 작업으로도 실제 창에서 마지막 작업 하나만 떴다. 터미널은
로컬 VS Code 확장이 VS Code API로 띄우고, 확장이 설치돼 있으면 복합 작업을 뺀다 —
[ADR-0017](0017-launcher-extension.md).

결과: 테스트 — 자동 작업이 정확히 하나이고 모든 프로젝트에 병렬 의존, 실행 중 판정(창 안/밖, 서브에이전트 로그·다른
파일 무시), launch/reopen/add의 전환과 보고, 서버 응답의 `switched`.

## 보충 (2026-12-18): 안 쓰는 작업 영역 파일 정리

맥락: 최근 실행 항목 삭제(`/api/launch/delete`)는 DB 행만 지우고 작업 영역 파일은 남긴다(열린 창이 그 파일을 쓰고 있을
수 있어서). 그래서 `~/.moni_token/workspaces/`에 어느 항목도 가리키지 않는 `launch-*.code-workspace`가 쌓인다(실측
2026-12-18: 12-14~12-15 파일 9개 포함 10개).

결정:
- 런처 페이지에 "작업 영역 파일 정리" 카드. **두 단계, 사용자 동작으로만**:
  1. `POST /api/launch/clean/preview`(본문 `{}`): 고아 파일 목록(이름, 마지막 수정 시각, 크기), 오래된 순, 한 번에
     최대 50개(`MAX_CLEAN`). 아무것도 지우지 않는다. 목록 아래에 "이 파일을 쓰는 VS Code 창이 열려 있으면 먼저 닫으세요"
     한 줄. 창이 열려 있는지는 알아내려 하지 않는다(프로세스·창 목록을 보지 않음).
  2. `POST /api/launch/clean`(본문 `{"names": [...]}`, 미리보기에 보인 이름 그대로): 서버가 **그 시점에 다시** 고아 집합을
     만들고, 보낸 이름 중 그 집합에 있는 것만 지운다. 응답 `{"deleted": n, "refused": [...]}` — 그사이 항목이 가리키게
     된 이름, 폴더 밖·다른 형식의 이름, 없어진 파일은 refused.
- 고아 = `workspaces_dir()` 바로 안의 **일반 파일**이고, 이름이 런처가 만드는 형식
  `launch-YYYYMMDD-HHMMSS[-n].code-workspace`(`new_workspace_name`과 같은 꼴)이며, `launches`의 어느 행도 가리키지 않는 것.
  "가리킴"은 행의 `name` + `.code-workspace`와 저장된 `workspace` 경로의 파일 이름 둘 다(Windows는 대소문자 무시) —
  둘 중 하나라도 맞으면 남긴다.
- 거부: 심볼릭 링크, `FILE_ATTRIBUTE_REPARSE_POINT`가 있는 것(정션·기타 재분석 지점), 폴더, 다른 확장자·이름 형식,
  `resolve()`한 부모가 `workspaces_dir().resolve()`와 다르거나 이름이 바뀌는 것(`open_workspace`와 같은 비교). 이름에
  `/`·`\`·`..`가 들어오면 형식 검사에서 떨어진다. 요청은 1~50개, 중복 불가, 이름당 100자 이하(아니면 400 `fields`).
- 요청 보호는 기존 런처 POST와 같다(위 5: Host·Origin·`Sec-Fetch-Site`·토큰·JSON·4096바이트, `LAUNCH_FIELDS`의 정확한
  키). 새 프로세스 실행 없음, 네트워크 없음, LLM 없음. 기록은 남기지 않는다(응답의 개수와 이름뿐).

근거: 삭제는 사람의 명시적 동작으로만(CLAUDE.md 규칙 1의 프롬프트 기록 삭제와 같은 원칙). 미리보기에서 본 것보다 많이
지울 수 없고, 미리보기 뒤에 상황이 바뀌어도 서버가 다시 확인하므로 가리키는 파일은 지워지지 않는다.

대안:
- 항목 삭제 때 파일도 같이 지우기: 그 창이 아직 열려 있을 수 있어(VS Code가 작업 영역 파일을 잃음) 기각.
- 오래된 파일(예: N일 지난) 자동 정리: 삭제가 사용자 동작 없이 일어나므로 기각.
- 페이지 GET에서 목록을 바로 그리기: 가능하지만 확인 단계와 같은 토큰 보호 경로로 묶으려고 미리보기도 POST로 했다.

결과: `launcher.orphans()`·`launcher.clean()`, `mapserver`의 두 경로, `launchpage`의 카드와 문구(ko/en). 테스트 —
가리키는 파일 유지, 고아 목록, 다른 이름·확장자·폴더 무시, 재분석 지점 거부(심볼릭 링크 테스트는 만들 수 있을 때만),
확인 시 다시 검사(그사이 가리키게 된 이름·폴더 밖 이름 거부), 토큰·출처 없는 POST 거부, 페이지에 카드 렌더.
