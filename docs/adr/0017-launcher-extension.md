# ADR-0017: 런처용 로컬 VS Code 확장 — 작업 대신 VS Code API로 Claude 터미널 띄우기

- 상태: 채택 (2026-12-14, 사용자가 실제 창에서 동작 확인)
- 요청: 사용자 2026-12-14 (이슈 https://github.com/reddol18/moni_token/issues/28)
- 관련: ADR-0016(런처, #29 보충 포함), CLAUDE.md 절대 규칙 2(LLM 0회)·3(전송 없음, 런처 예외)·4(로그 읽기 전용)

## 맥락

ADR-0016은 작업 영역 파일의 `tasks`로 프로젝트마다 `claude` 터미널을 띄운다. 사용자 실측(2026-12-14):

1. 프로젝트마다 `runOn: folderOpen` 작업을 하나씩 둔 파일에서도, 그 작업들에 `dependsOn`하는 복합 작업 하나만
   `folderOpen`으로 둔 파일(#29 수정)에서도 **마지막 작업 하나만** 실행됐다. 탭 제목은 `<label> (<첫 폴더>)`.
2. `folderOpen`은 창마다 한 번이라(ADR-0016 실측), 열린 창에 프로젝트를 더하면 터미널은 한 번 클릭해야 했다.

작업 영역 파일의 작업으로는 터미널 N개를 확실히 띄울 수 없다. VS Code API(`window.createTerminal`)는 확장만 쓸 수 있다.

실측(이 PC의 VS Code 1.150.0, 설치 폴더의 `sharedProcessMain.js`를 읽어 확인, 네트워크 없음):

- 사용자 확장 목록은 `~/.vscode/extensions/extensions.json`(기본 프로필의 extensions resource)에서 읽는다
  (`scanUserExtensions` → `scanExtensionsFromProfile`). 폴더를 직접 훑는 것은 그 파일이 **없을 때**
  (`doInitializeDefaultProfileExtensions`)뿐이다.
- VS Code가 떠 있는 동안 extensions 폴더 바로 아래에 새 폴더가 생기면 감시자(`watchForExtensionsNotInstalledBySystem`
  → `onDidFilesChange`)가 그 폴더를 읽어 목록에 더한다("Added extensions to default profile from external source").
  `.`으로 시작하는 이름은 무시한다. 시작할 때 이미 있던 폴더는 "아는 폴더"로 처리되므로, **VS Code가 꺼져 있을 때
  복사한 폴더는 목록에 들어가지 않고 로드되지 않는다.**
- 목록 항목 하나라도 형식이 틀리면(`identifier.id`, 문자열 `version`, `location` 객체(`path`,`scheme`), 선택
  `relativeLocation`) 파일 전체가 "Invalid extensions content"로 거부된다. `relativeLocation`이 있으면 위치는 그것으로
  정해진다.
- `.obsolete`(JSON 객체, `<id>-<version>` 키)에 있는 확장은 시작할 때 지워진다(UI에서 제거한 것).

## 결정

### 1. 확장 (`src/moni_token/vscode_ext/`)

- `package.json` + `extension.js`(CommonJS) 두 파일. 빌드·의존성 없음. id `moni-token.launcher`(publisher
  `moni-token`, name `launcher`), `engines.vscode ^1.80.0`, `activationEvents: ["onStartupFinished"]`.
- 위치: 이슈 예시의 저장소 루트 `vscode-ext/` 대신 **패키지 안**. `moni-token setup env`가 만드는
  `~/.moni_token/venv` 복사본과 설치된 CLI가 별도 경로 없이 원본을 찾고, uv_build가 패키지 안 파일을 그대로 싣는다.
- 동작 조건: `vscode.workspace.workspaceFile`이 `file:`이고, 이름이 `launch-[A-Za-z0-9_-]{1,53}.code-workspace`이며,
  `MONI_TOKEN_HOME`(없으면 `~/.moni_token`)의 `workspaces` 폴더 **바로 안**의 실제 파일일 때만. 아니면 아무것도 안 한다.
- 데이터: `inspect("moniToken.launch").workspaceValue`만 읽는다 — 작업 영역 파일 자신의 값. 사용자 설정이나 프로젝트의
  `.vscode/settings.json`(폴더 값)에 같은 키가 있어도 무시한다(남의 저장소가 터미널을 주입하지 못하게).
  - 수정(실측 2026-12-14 16:47, 출력 창 기록): 런처가 파일을 다시 쓰자 폴더 목록은 4개로 바뀌었지만 설정 값은 12초 동안
    다시 본 4번 모두 옛 값(3개)이었다. 그래서 **작업 영역 파일 자체를 읽어**(위치 검사를 통과한 그 파일, 1 MiB 이하,
    `JSON.parse`) `settings["moniToken.launch"]`를 쓰고, 읽기·파싱이 실패할 때만(주석을 넣은 손 편집 등) 위 설정 값으로
    물러선다. 읽는 범위는 같다(작업 영역 파일 자신의 값). 출력 창에 `src=file|config`를 남긴다.
- 항목마다 다시 검사(하나라도 틀리면 그 항목만 거부, 경고 한 번): 키는 `name`·`cwd`·`args`만, `name`은 `name_ok`와 같은
  규칙(`\p{L}\p{N}_` = 파이썬 `\w`), `cwd`는 이 창의 작업 영역 폴더 중 하나이고 그 폴더 이름이 `name`과 같음,
  `args`는 정확히 `["-n", name]` 또는 `["-c", "-n", name]`, 이름 중복 불가, 최대 20개. `cwd`가 아직 창의 폴더가 아니면
  보류했다가 폴더 변경 때 다시 본다(런처가 파일을 다시 쓰면 폴더와 설정 이벤트 순서가 정해져 있지 않음).
- 터미널: 정한 이름(폴더 이름)의 터미널이 이 창에 이미 있으면 건너뛰고, 아니면

  ```js
  // 첫 실측(2026-12-14)에서 Editor 위치로 N개를 만들면 마지막 하나만 남아 Panel로 바꿨다. 진단은 출력 창 "moni_token launcher".
  vscode.window.createTerminal({ name, cwd, location: vscode.TerminalLocation.Panel, isTransient: true,
                                 shellPath: <PATH의 claude.exe 절대 경로>, shellArgs: ["-c", "-n", name] })
  ```

  - **셸 없이 실행 파일 직접**: 명령 문자열을 만들지 않으므로 인용 문제가 없다(ADR-0008·0010·0016의 인자 목록 원칙).
    `claude.exe`는 PATH의 **절대 경로** 폴더에서만 찾는다(`.`이나 상대 경로 항목 무시). 이 PC의 claude는
    `~/.local/bin/claude.exe`(네이티브 설치).
  - PATH에 `claude.exe`가 없고 `claude.cmd`/`claude.ps1`(npm 설치)만 있으면 `.cmd`를 직접 실행하면 `cmd.exe`가 해석하므로
    (BatBadBut, ADR-0016 4) 수동 프로필과 같은 방식으로 띄운다: `%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe
    -NoLogo -NoExit -Command "claude[ -c] -n '<name>'"`(작은따옴표 안의 이름은 `name_ok`를 통과해 따옴표가 없음, `cwd`는
    옵션으로). 둘 다 없으면 오류 알림만, 터미널 없음.
  - 대가: 직접 실행이면 `claude`가 끝날 때 탭도 끝난다(셸이 남지 않음). 다시 시작은 같은 이름의 작업·프로필로.
  - `isTransient: true`: VS Code가 이 터미널을 창 다시 불러오기·재시작 때 되살리지 않는다. 되살리기는 저장된 명령줄을
    다시 실행할 수 있고(새 세션 모드면 엉뚱한 새 세션, 이어서 모드면 다른 프로세스와 겹칠 위험), 확장이 시작할 때 그
    터미널이 아직 목록에 없을 수도 있어 중복이 생길 수 있다. 대신 창이 열릴 때마다 확장이 지금 설정으로 띄운다 — 한
    가지 경로. 대가: "Developer: Reload Window"는 실행 중인 claude를 끝낸다(이어서면 이어지고, 새 세션 모드면 새로 시작).
- 변경: `onDidChangeConfiguration`(`moniToken.launch`)과 `onDidChangeWorkspaceFolders`에서 같은 검사를 다시 하고, 이
  창에서 **아직 시작한 적 없는 이름만** 띄운다. 사용자가 닫은 터미널은 다시 띄우지 않는다.
  - 실측(2026-12-14 16:37, 출력 창 기록): 열린 창에 프로젝트를 더하자 폴더 변경 이벤트가 먼저 왔는데 그때 설정은 아직 옛 값
    (`folders=3 ok=` 두 개)이었고, 그 뒤 설정 변경 이벤트는 오지 않아 터미널이 안 떴다. 그래서 창의 폴더 중 항목이 없는 것이
    있거나 폴더를 기다리는 항목이 있으면 0.25·1·3·8초 뒤에 같은 검사를 다시 한다(최대 4번, 새 이벤트가 오면 처음부터).
- 신뢰(`capabilities.untrustedWorkspaces: {"supported": true}`): 제한 모드(신뢰 안 한 작업 영역)에서도 동작한다.
  - 근거: 확장이 읽는 것은 moni_token이 자기 폴더에 쓴 작업 영역 파일의 한 키뿐이고, 프로젝트 파일·폴더 설정은 읽지
    않는다. 실행 파일은 파일에서 오지 않고(PATH의 `claude`), 인자는 고정된 두 모양뿐이다. 즉 작업 영역 내용이 실행할
    코드를 고를 수 없다 — VS Code의 신뢰가 막으려는 것(작업·디버그 설정·실행 파일 경로 설정이 작업 영역에서 오는 것)과
    다르다. 터미널 자체는 제한 모드에서도 허용된다. 신뢰 대화상자가 확장을 막지 않으므로 신뢰 여부와 관계없이 같은
    결과가 나온다. claude 자신의 폴더 신뢰 확인은 그대로 뜬다.
  - `moniToken.launch`를 `restrictedConfigurations`로 두면 제한 모드에서 값이 안 보여 아무것도 안 뜬다 — 그건
    "작업이 신뢰를 기다리는" 지금 문제를 그대로 두는 것이라 택하지 않음.
  - 위험이 남는 곳: 누군가 `~/.moni_token/workspaces/`에 파일을 쓸 수 있으면 그 사람이 고른 폴더에서 `claude`가 뜬다. 그
    폴더에 쓸 수 있으면 이미 사용자 계정 권한이 있는 것이므로 새 공격면이 아니다.
- `virtualWorkspaces: false`, 텔레메트리·네트워크·파일 쓰기·`sendText`·`child_process` 없음(테스트로 고정).

### 2. 런처 쪽 (`launcher.py`)

- 작업 영역 파일 `settings`에 항상 `"moniToken.launch": {"version": 1, "terminals": [{"name", "cwd", "args"}]}`.
  `cwd`는 `folders[].path`와 같은 값, `args`는 작업과 같은 `_claude_args`. 실행 중 세션 보호(`guard_live`)가 바꾼 모드가
  그대로 들어간다.
- 확장 설치 여부(`vscodeext.installed()`: `~/.vscode/extensions/moni-token.launcher-*` 실제 폴더(링크 아님, package.json의
  publisher·name 일치)가 있고, `extensions.json`이 없거나 그 폴더를 가리키는 우리 항목이 있음)를 실행·다시 열기·추가 때마다
  본다. 설치돼 있으면 복합 작업 `moni_token: open all`을 **뺀다**(두 번 뜨지 않게). 프로젝트별 작업·프로필은 수동 대체로
  남긴다. 응답에 `ext`(bool)를 넣고, 페이지는 추가 뒤 안내를 "확장이 띄웁니다"로 바꾼다.
- 폴더는 있는데 `extensions.json`에 없으면 "설치 안 됨"으로 본다(VS Code가 무시하므로 복합 작업을 남겨야 함). 페이지가
  `setup vscode-ext`를 다시 하라고 알린다.
- `/launch` 도움말 카드에 한 줄: 설치됨(id·버전) / 등록 안 된 복사본 / 설치 안 됨 + 설치 명령.

### 3. 설치 (`moni-token setup vscode-ext [--remove] [--extensions-dir DIR]`, `vscodeext.py`)

- 원본 두 파일(`FILES`)만 `~/.vscode/extensions/.moni-token.launcher-<ver>.moni_token-<pid>`(점으로 시작 → VS Code 감시자가
  무시)에 복사한 뒤 `moni-token.launcher-<ver>`로 이름을 바꾼다 — 반쯤 복사된 확장을 VS Code가 보지 않게.
- 바꾸는 것: 우리 이전 버전 폴더(실제 폴더이고 package.json이 우리 것일 때만)를 지운다. 같은 이름 접두의 **링크·정션이
  있으면 거부**(따라가지 않음), 같은 이름의 남의 폴더도 거부. extensions 폴더 자체가 링크여도 거부.
- `extensions.json`: 있으면 JSON 배열인지 먼저 확인(아니면 아무것도 바꾸지 않고 거부), `extensions.json.moni_token.bak`로
  백업, `identifier.id`가 우리 id인 항목만 빼고 우리 항목 하나를 더해 임시 파일 → 교체. 다른 항목은 그대로. 항목:
  `{"identifier": {"id": "moni-token.launcher"}, "version", "location": {"$mid": 1, "path": "/c:/…", "scheme": "file"},
  "relativeLocation": "<폴더>", "metadata": {"installedTimestamp": ms}}`. 파일이 없으면 만들지 않는다(VS Code가 폴더를 훑어
  만든다). `.obsolete`에서 우리 키만 지운다.
- 제거: 우리 폴더와 우리 항목만. 설치·제거 뒤 VS Code 재시작(또는 열린 창마다 Reload Window).
- 실행하는 프로세스 없음(`code --install-extension`·npm·vsce 안 씀), 네트워크 없음.

## 근거

- 터미널을 확실히 N개 띄우는 공식 경로는 확장 API뿐이다. 확장은 VS Code가 이미 가진 터미널 기능만 쓰고, 프로젝트 폴더에는
  아무것도 쓰지 않는다(ADR-0016과 같음).
- 데이터 계약을 작업 영역 파일 안에 두면 런처가 파일을 다시 쓰는 것 자체가 "추가" 신호가 된다(설정 변경 이벤트). 따로 둔
  파일·소켓·서버 호출이 필요 없다.
- 확장 쪽에서도 같은 검사를 다시 하는 이유: 작업 영역 파일은 사람이 손으로 고칠 수 있는 평범한 JSON이다. 실행할 수 있는
  것을 "PATH의 claude + 두 가지 인자 모양"으로 확장 코드에 묶어 두면 파일 내용이 그 범위를 넓힐 수 없다.

## 대안

- 작업만 계속 쓰기: 위 실측대로 하나만 뜬다. 기각.
- 작업 영역 파일 대신 프로젝트마다 `.vscode/tasks.json`: 사용자 저장소를 건드림. 기각(ADR-0016).
- `sendText`로 셸에 명령 입력: 명령 문자열을 만들고 셸 해석을 거친다. 기각.
- `.vsix`로 묶어 `code --install-extension`: vsce(npm, 네트워크)가 필요하거나 zip을 손으로 만들어야 하고, VS Code CLI를
  두 번째 목적으로 실행하게 된다. 폴더 복사 + 목록 항목이 더 작다.
- 확장이 사이드카 JSON(`~/.moni_token/...`)을 읽기: 창과 실행을 잇는 키가 따로 필요하고 파일 감시를 직접 해야 한다.
  작업 영역 설정이 더 단순.
- 상태 표시줄 항목: 이번에는 없음(보이지 않는 확장). 필요하면 나중에.
- 확장 없이 작업도 없애기(한 가지 경로만): 확장이 없는 사용자는 아무것도 안 뜨게 되므로, 확장이 없을 때만 복합 작업을 둔다.

## 결과

- 새 파일: `src/moni_token/vscode_ext/{package.json,extension.js}`, `src/moni_token/vscodeext.py`,
  `tests/test_vscodeext.py`(설정 블록, 감지에 따른 복합 작업 유무, 임시 폴더 대상 설치·제거·거부, CLI, 페이지 문구,
  `node --check`와 가짜 `vscode` 모듈로 확장 동작 — node가 없으면 건너뜀). `tests/conftest.py`의 autouse 픽스처가 모든
  테스트의 extensions 폴더를 임시 폴더로 바꾼다(진짜 폴더는 읽지도 쓰지도 않음).
- CLAUDE.md 규칙 3의 런처 예외에 확장을 더해야 한다(지휘부·사용자 승인 사항, 이 ADR에서는 바꾸지 않음).
- 실제 창에서 확인할 것: (1) 설치 후 VS Code 재시작 → 확장이 로드되는지(확장 목록), (2) 3개 프로젝트 실행 → 탭 3개,
  이름 = 폴더 이름(claude의 OSC 제목이 탭 이름을 바꾸지 않는지), (3) 열린 창에 추가 → 그 프로젝트만 하나 더,
  (4) 다시 열기 → 아무것도 다시 안 뜸, (5) Reload Window → 터미널이 다시 한 번씩만 뜸, (6) 일반 창에서 아무 일 없음,
  (7) 신뢰 안 한 창에서도 뜨는지.
- 한계: 다른 VS Code 프로필(사용자 프로필별 extensions.json)과 Insiders(`~/.vscode-insiders`)는 다루지 않는다. VS Code UI에서
  확장을 "사용 안 함"으로 두면 페이지는 설치됨으로 보이지만 터미널이 안 뜬다(저장소 상태는 읽지 않음) — 그때는 작업·프로필로.

## 보충 (2026-12-15, 이슈 #30): Windows에서는 항상 PowerShell을 거친다

- 맥락: `claude.exe`가 터미널의 프로세스 자체라서 `/quit` 하면 터미널이 닫혀 다시 띄워야 했다(사용자, 2026-12-15).
  또 사용자의 PowerShell 프로필이 먼저 실행된 뒤 claude가 떠야 한다.
- 결정: Windows에서는 설치 방식과 상관없이 `powershell.exe -NoLogo -NoExit -Command "<명령>"`으로 띄운다. 명령은
  `Set-Location -LiteralPath '<cwd>'; & '<claude.exe 절대 경로>' [-c] -n '<name>'; Write-Host ''; Write-Host 'moni_token:
  claude ended. Restart: claude -c -n ''<name>'''`(npm 설치면 `& '…'` 대신 `claude`).
  - `-NoProfile`을 붙이지 않는다: PowerShell은 프로필을 모두 실행한 뒤 `-Command`를 실행한다(이 PC: Windows PowerShell
    5.1만 있음, CurrentUser 프로필 2개, 정책 RemoteSigned).
  - `Set-Location`을 먼저: 프로필이 폴더를 옮겨도 프로젝트 폴더에서 시작한다.
  - `claude.exe`를 절대 경로로 부른다: 프로필의 `claude` 별칭·함수가 실행 대상을 바꾸지 못한다.
  - 모든 값은 작은따옴표 문자열(안의 `'`는 두 번)이라 PowerShell이 확장하지 않는다. 이름은 원래대로 `nameOk`(따옴표·`$`·`;`·
    앞의 `-` 불가)를 통과한 것만, args는 `[-c] -n <name>` 두 모양만 받는다. 테스트가 PowerShell 파서로 명령이 Set-Location
    하나, claude 호출 하나(정확히 그 인자), Write-Host 둘로만 나뉘는지 확인한다.
  - macOS/Linux는 그대로(직접 실행, 시험 안 함).
- 위 "셸 없이 인자 목록" 결정과 `sendText` 기각 이유(셸 해석)를 이 범위에서 바꾼다. 셸에 들어가는 것은 확장이 고정된
  틀로 만든 문자열이고 작업 영역 파일의 값은 검사를 통과한 이름·경로·플래그뿐이라, npm 설치 경로가 이미 쓰던 위험과 같다.
  `sendText`는 여전히 쓰지 않는다(이미 떠 있는 셸에 글자를 넣는 방식은 프로필 실행 중 입력이 섞일 수 있음).
- 결과: `/quit` 뒤 터미널은 프로젝트 폴더의 PowerShell 프롬프트로 남고 다시 시작 명령을 보여 준다. 프로필이 느리면
  claude도 그만큼 늦게 뜬다. 터미널 종료 코드는 이제 PowerShell의 것이다(경고 문구를 "터미널이 끝남"으로 바꿈).
- 추가(실측, 사용자 2026-12-15): VS Code Python 확장(ms-python.python 2026.14, ms-python.vscode-python-envs 1.46)이 새
  PowerShell 터미널마다 환경 활성화 명령을 쳐 넣었고, 이미 떠 있는 claude의 입력창에 그 글자가 들어갔다. 그래서 런처가
  쓰는 작업 영역 파일 settings에 확장 유무와 상관없이 `"python.terminal.activateEnvironment": false`,
  `"python-envs.terminal.autoActivationType": "off"`를 넣는다(이름·허용 값은 설치된 확장의 package.json에서 확인:
  `command`·`shellStartup`·`off`). 작업 영역 설정이라 런처 창에만 적용되고, 그 창에서 Python 환경이 필요하면 직접 활성화한다.
  두 번째 키의 scope가 `machine`이라 VS Code가 작업 영역 값을 무시할 수 있다 — 실측으로 확인한다.

## 보충 (2026-12-17): 터미널을 시차를 두고 띄운다

- 맥락: 확장이 모든 터미널을 같은 틱에 만들었다. Claude Code MCP 로그(12-16 11:31, 12-17 05:20)에서 8개·5개 세션을
  한꺼번에 띄웠을 때 stdio MCP 서버 `mnemento`(uv/Python, 혼자 뜨면 약 1.4초)가 첫 세션을 빼고 30초 연결 제한을
  넘겼다(7/8, 3/5). 다른 MCP는 정상이었고, mnemento 서버만 6~10개를 동시에 띄우면 재현되지 않았다 — 6코어 PC가 claude
  시작 폭주로 포화된 것이 원인이다.
- 결정: 첫 터미널은 바로, 다음부터는 `STAGGER_MS = 5000`(5초) 간격으로 하나씩 만든다. 5초는 서버 혼자 뜨는 시간의 몇 배이고
  claude 하나가 시작을 마칠 여유이며, 8개면 35초가 걸린다.
  - 창 하나에 줄(queue) 하나: 나중 sync()(열린 창에 프로젝트 추가)의 항목도 같은 줄 뒤에 붙고 두 번째 타이머 사슬은 없다.
  - 줄에 넣을 때 `started`에 표시해 두 번 넣지 않는다. 같은 이름 터미널 확인은 차례가 왔을 때 다시 한다(기다리는 동안
    사용자가 열었으면 `skip`, 이때는 아무것도 안 띄웠으니 다음 항목을 바로 본다).
  - 간격은 마지막 터미널 뒤에도 둔다(곧바로 추가된 항목도 기다림). 타이머는 dispose에서 지우고 줄을 비운다.
- 대안: `MCP_TIMEOUT`만 늘리기 — 사용자가 `~/.claude/settings.json`에 따로 설정 중이며 보완 관계(폭주 자체는 그대로라
  단독으로는 부족). mnemento를 공유 HTTP 서버 하나로 — 세션마다 프로세스를 안 띄워 근본적이지만 변경이 커서 지금은 안 함.
- 결과: 여러 프로젝트를 열면 마지막 터미널이 (개수-1)×5초 늦게 뜬다. 테스트는 가짜 타이머로 순서·간격·건너뛰기·이어 붙기·
  dispose를 확인한다.