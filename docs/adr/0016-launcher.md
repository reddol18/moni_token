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
