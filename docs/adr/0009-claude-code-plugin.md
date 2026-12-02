# ADR-0009: Claude Code 플러그인 패키징 — 명령 4개, 상태줄은 설정 명령으로, 오래 사는 것은 고정 사본에서

- 상태: 제안 (issue https://github.com/reddol18/moni_token/issues/14 1단계, 2026-11-28). 지휘부·사용자 검토 대기
- 관련: CLAUDE.md 절대 규칙 2(LLM 0회)·3(전송 없음), ADR-0004(127.0.0.1 서버), moni_pod ADR-0001(플러그인 구조)·ADR-0008(`!` 사전 실행 권한)
- 확인한 것: Claude Code 2.1.332, 공식 문서 2026-11-28 조회
  (https://code.claude.com/docs/en/plugins/manifest-reference, `/plugins/marketplace-reference`, `/plugins/loading`,
  `/skills`, `/statusline`)

## 맥락

`/plugin` 한 번으로 설치되고, 상태줄 연결, `/moni-token:map`, `/moni-token:usage`, `install-task` 실행 수단이 있어야 한다.
문서에서 확인한 사실:

| 주제 | 사실 |
|---|---|
| 매니페스트 | `.claude-plugin/plugin.json`은 `name`만 필수. `version`을 고정하면 사용자는 그 버전에 머문다 |
| 마켓플레이스 | `.claude-plugin/marketplace.json`: `name`, `owner.name`, `plugins[].name/source` 필수. 저장소 루트 플러그인은 `"source": "./"` |
| 상태줄 | `statusLine`은 사용자/프로젝트 settings에만 문서화돼 있고, 플러그인 구성 요소 목록에 없다 → **플러그인이 메인 상태줄을 직접 설정할 수 없다** |
| 설치 위치 | `~/.claude/plugins/cache/<마켓>/<플러그인>/<버전>/`. 업데이트하면 옛 버전 폴더에 `.orphaned_at`이 붙고 **14일 뒤 삭제**. `${CLAUDE_PLUGIN_ROOT}`는 "changes when the plugin updates" |
| 명령 | `commands/*.md`는 계속 지원(문서는 새 플러그인에 `skills/` 권장). 이름은 `/<플러그인>:<명령>` |
| `!` 사전 실행 | 권한이 allow가 아니면 명령 전체가 중단됨 → `allowed-tools`로 미리 허용(moni_pod ADR-0008과 같은 상황) |

## 결정

1. **구성**: moni_pod와 같은 방식. 저장소 루트가 곧 플러그인이자 단일 플러그인 마켓플레이스(`name: moni-token`).
   명령은 `commands/`의 `map`, `usage`, `statusline`, `install-task` 4개. 모두 `disable-model-invocation: true`
   (서버를 켜거나 설정·작업을 쓰므로 사용자가 직접 칠 때만).
2. **페이지 명령**(`map`, `usage`)은 `!` 사전 실행으로 `moni-token open <page>`(와 `status`)를 돌린다. `shell: powershell`,
   `allowed-tools`는 그 읽기·열기 호출만 정확히 허용한다(테스트로 고정). `open`은 127.0.0.1:포트에 서버가 없으면
   `moni-token map`을 분리된 프로세스로 띄우고, 응답을 확인한 뒤 브라우저로 연다.
3. **상태줄**: 플러그인이 못 하므로 `/moni-token:statusline` → `moni-token setup statusline`이 `~/.claude/settings.json`을
   고친다. 먼저 `--dry-run`으로 전후를 보여 주고 사용자 확인 뒤 쓴다. 다른 키는 건드리지 않고, 시각이 붙은 백업을 남기고,
   원자적으로 교체한다. 기존 명령이 남의 것이면 `--wrap "<기존>"`으로 감싸고(Git Bash 규칙으로 인용, 되돌리면 원문 그대로),
   이미 moni_token 것이면 실행 파일 경로만 바꾸고 `--wrap`/`--lang`은 유지한다. `--remove`는 감싼 것을 풀거나 항목을 지운다.
   경로는 슬래시(Git Bash가 역슬래시를 지움).
4. **오래 사는 진입점은 고정 사본에서**: 상태줄, 예약 작업 2개, 명령이 띄운 페이지 서버가 버전 폴더를 가리키면 업데이트
   14일 뒤 조용히 깨진다. 그래서 `setup`이 `uv venv` + `uv pip install`(편집 가능 설치 아님)로 `~/.moni_token/venv`에
   현재 버전을 설치하고(`moni_token.version` 도장), 그쪽의 `moni-token-statusline.exe`·`pythonw.exe`를 쓴다.
   `task.main_install`에 `python` 인자를 추가해 예약 작업이 이 사본을 실행하게 했다. 사본이 플러그인보다 오래되면
   페이지 명령이 `note:` 한 줄로 알린다(자동 갱신은 하지 않음).
5. **원칙 유지**: 새로 시작하는 프로세스는 `uv`(로컬 설치), Python, 127.0.0.1 주소를 여는 브라우저뿐. `socket`은
   127.0.0.1 연결 확인에만 쓴다(`test_no_llm.py` 허용 목록에 `plugin.py` 추가, `test_plugin.py`가 루프백만 쓰는지 고정).
   LLM 호출 없음.

## 근거

- 상태줄을 사람이 JSON으로 직접 고치게 두면 "역슬래시를 써서 조용히 안 도는" 사고(2026-10-07)가 그대로 반복된다.
  claude-hud도 같은 이유로 설정 명령(`/hud`)이 settings.json을 쓴다.
- 고정 사본은 플러그인 캐시 정리(14일)와 무관하고, 지우는 방법도 `~/.moni_token/` 하나로 끝난다.

## 대안

- **상태줄·작업이 `${CLAUDE_PLUGIN_ROOT}`를 직접 가리키기**: 가장 단순하지만 업데이트 14일 뒤 깨진다. 기각.
- **`${CLAUDE_PLUGIN_DATA}`에 사본**: 업데이트에는 살아남지만 플러그인 제거 시 기본으로 지워져, 남은 예약 작업·상태줄이
  깨진다. moni_token 데이터가 이미 `~/.moni_token`에 있어 거기에 둔다. 기각.
- **`uv tool install`**: 고정 경로를 주지만 사용자 전역 도구 목록과 PATH에 흔적이 남는다. 기각.
- **SessionStart 훅으로 사본 자동 갱신**: 매 세션 시작마다 `uv run`이 돈다(약 1초). 사용자가 실행하는 명령으로 충분해 보류.
- **`skills/`로 작성**: 문서 권장 형식이지만 보조 파일이 필요 없고 moni_pod와 맞추려고 `commands/` 유지. 필요해지면 옮긴다.

## 결과

- 테스트 200개 통과(새 `tests/test_plugin.py` 31개).
- `claude plugin validate .` 통과(경고: 아이콘 없음, 루트 `CLAUDE.md`는 플러그인 컨텍스트로 안 읽힘 — 둘 다 동작 무관).
- 격리된 `CLAUDE_CONFIG_DIR`에 로컬 마켓플레이스로 설치 → `moni-token@moni-token` 0.3.0 enabled, 명령 4개 인식.
- 실측: 고정 사본 설치 1.3초, 생성된 상태줄 명령을 Git Bash로 실행 → 기록·출력 정상, `--wrap`한 기존 명령 출력 그대로
  통과. 역슬래시 경로는 Git Bash에서 `command not found`(재현). 서버가 없을 때 `open`이 고정 사본으로 서버를 띄우고
  `/usage` HTTP 200.
- 남은 확인(소유자): 실제 Claude Code 세션에서 `/moni-token:*` 4개 실행(`!` 사전 실행 권한 포함), GitHub에서 설치
  (캐시 복사본 경로), macOS·Linux 전부.
