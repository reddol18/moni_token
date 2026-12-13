# ADR-0014: LangGraph 상황판 — 등록소, 도우미 라이브러리, 읽기 전용 board 판독

- 상태: 채택 (2026-12-14)
- 승인: **소유자 결정 2026-12-14** (지휘부 경유, https://github.com/reddol18/moni_token/issues/26 댓글) — 실행은 각 소유
  프로젝트가 맡는다. 판단은 대화형 Claude Code 세션(구독)에서만 하고 `claude -p`·Agent SDK·API 호출은 어디에도 없다.
  어떤 세션이든 그래프를 설계·등록할 수 있고, 세션·프로젝트별 화면과 그래프 사이 의존을 잇는 전체 그래프 화면을 둔다.
  합의된 `board` 상태 키, 요일 일정, 가짜 개인정보 테스트에 동의.
- 관련: CLAUDE.md 절대 규칙 1(원문 미저장)·2(LLM 0회)·3(전송 없음, 이번 변경으로 예외 추가 없음)·4(로그 읽기 전용)

## 맥락

fund_agent가 사용자의 반복 업무(월: 나라장터 주간 스캔·채용 공고·아침/마감 루틴, 목: 채용 공고·루틴, 화·수·금: 루틴)를
LangGraph로 감싸려 한다. 규칙 노드는 파이썬, 사람 확인은 `interrupt()`, 상태는 `langgraph-checkpoint-sqlite` 체크포인트.
상태에는 지원 기록·JD 같은 개인정보가 들어갈 수 있다. LangGraph Studio는 smith.langchain.com 계정·API 키가 필요하고 상태가
로컬에 머문다는 보장이 문서에 없어 제외했다. 소유자는 상황판을 moni_token 기능으로 원했다.

## 결정

### 1. 실행은 소유 프로젝트에 남는다

moni_token은 그래프를 실행하지 않고, 다른 프로젝트의 노드 코드를 import하지 않으며, `resume_command`를 실행하지 않는다
(표시용 문자열). moni_token이 하는 일은 넷뿐이다: 명세 등록소, 소유 프로젝트가 가져다 쓰는 도우미 라이브러리
(`moni_token.lg`), 체크포인트의 `board` 채널만 읽는 읽기 전용 판독기, 로컬 페이지·CLI 요약.

### 2. 명세: JSON, 알려진 필드만

`docs/langgraph/example-graph.json` 형식(`docs/langgraph-register.md`에 필드 표). YAML 의존을 피하려고 JSON. 모르는 필드는
거부해서 자유 텍스트가 등록소에 들어오지 않게 했다. 검증: `graph_id` 형식(파일 이름이 되므로 `..` 금지), 노드 id 유일·형식
(`__` 금지: 숨은 대기 노드 이름에 씀), 라벨 40자, 종류 rule/judge/human, 요일 mon~sun, 간선은 있는 노드끼리·순환 금지,
`depends_on.after`는 `<graph_id>:<node>`이고 자기 그래프 금지, `resume_command`는 한 줄 300자·자리표시자 `{thread}`
`{node}` `{graph}`만. 저장 위치 `~/.moni_token/langgraph/graphs/<graph_id>.json`(`MONI_TOKEN_HOME`을 따름). 소유
프로젝트는 `--project` > 명세 `owner.project` > 명령을 실행한 폴더. 다른 프로젝트가 등록한 `graph_id`는 `--force`로만 교체.

CLI: `moni-token lg register <file> [--project] [--session] [--force]`, `lg list [--json]`, `lg show <id>`,
`lg unregister <id>`, `lg pending [--one-line | --json] [--project] [--session]`.

이슈 본문 초안의 `[langgraph] checkpoint_db`(config.toml) 대신 명세마다 `checkpoint_db`를 둔다. 여러 프로젝트·그래프를
등록하는 구조가 되었기 때문이다. 켜고 끄기는 "등록된 그래프가 있는가"로 대신한다: 없으면 상단 탭도 없다.

### 3. 도우미 라이브러리 `moni_token.lg` (소유 프로젝트에서만)

`langgraph`는 선택 의존(`[project.optional-dependencies] langgraph`)이고 개발 그룹에도 넣어 테스트가 실제 체크포인트를
만든다. `lg.build(spec, {node: fn}, State, prompts=)`가 StateGraph를 만든다.

- 합의된 채널 `board: Annotated[dict, merge_board]` = `{node_id: {"status": done|waiting|failed|running, "at": ISO,
  "reason": <=40자}}`. `lg.BoardState`를 상속해 쓴다.
- 규칙 노드 래퍼: 성공 → done(반환 갱신의 `lg.REASON` 키로 짧은 사유 선택), `lg.Fail(사유)` → failed(그 사유), 그 밖의
  예외 → failed(**예외 클래스 이름만**, 메시지는 데이터를 인용할 수 있으므로). `GraphBubbleUp`(interrupt 등)은 다시 던진다.
- judge/human 노드: 노드 안에서 `interrupt()`가 나면 그 노드의 상태 갱신이 저장되지 않으므로, 앞에 숨은 노드
  `<id>__wait`를 두어 waiting(사유는 `prompts[id](state)` 또는 라벨)을 먼저 기록하고, 본 노드가 `interrupt({"reason"})`
  뒤 `fn(state, answer)`를 부른다. 재개는 `lg.resume(app, thread, answer)` = `Command(resume=answer)`.
- 실패한 노드 뒤로는 진행하지 않는다(조건부 간선이 END로). 실행일 요일이 `days`에 없으면 기록 없이 통과. 선행 노드가 둘
  이상이면 `defer=True`로 모두 끝난 뒤 실행.
- `running`은 형식에만 있다: 노드 실행 중의 쓰기는 노드가 끝나야 저장되므로 래퍼가 기록할 수 없다.
- `lg.pending(spec)`은 moni_token 판독기와 같은 경로로 이 그래프의 대기 목록을 돌려준다.

### 4. 판독기: `sqlite3 ?mode=ro` + `ormsgpack`, board만

공식 문서·소스 확인(2026-12-14):
- https://pypi.org/project/langgraph/ (1.3.3, 2026-12-12), https://pypi.org/project/langgraph-checkpoint-sqlite/
  (3.2.0, 2026-12-10), https://docs.langchain.com/oss/python/langgraph/persistence
- 설치된 `langgraph-checkpoint-sqlite` 3.2.0 소스: 표 `checkpoints(thread_id, checkpoint_ns, checkpoint_id,
  parent_checkpoint_id, type, checkpoint, metadata)`, `writes(...)`. 채널 값은 `checkpoint` 블롭 안 `channel_values`에
  있고, 블롭은 `JsonPlusSerializer.dumps_typed`가 만든 `("msgpack", ormsgpack 바이트)`(그 밖에 `json`, `pickle`,
  `bytes`, `null`). 확장 타입 코드 0~7(생성자·pydantic·numpy·delta snapshot 등).

라이브러리의 `SqliteSaver` API를 쓰지 않은 이유: 첫 커서에서 `setup()`이 `PRAGMA journal_mode=WAL`,
`CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD COLUMN`을 실행하고(쓰기 시도), 직렬화기는 상태 속 모든 객체를 다시
만든다(개인정보가 담긴 객체 생성, 신뢰할 수 없는 DB면 코드 실행 위험 — 패키지 문서도 `LANGGRAPH_STRICT_MSGPACK`을 권함).
그래서:

- 연결: 옆에 `-wal` 파일이 없으면(작성자가 닫고 체크포인트를 마친 상태) `?mode=ro&immutable=1` — SQLite가 `-wal`·`-shm`을
  만들지 않는다. `-wal`이 있으면(작성자가 열려 있을 수 있음) `?mode=ro`로 WAL까지 읽는다. 둘 다 `PRAGMA query_only=ON`.
  어느 경우든 DB 파일은 바뀌지 않는다(테스트: 해시·mtime 비교).
- 조회: 스레드마다 루트 네임스페이스(`checkpoint_ns=''`)의 최신 `checkpoint_id` 하나(최근 400 스레드).
- 해독: `ormsgpack.unpackb(..., ext_hook=불투명 표식, option=OPT_NON_STR_KEYS)` — 확장 타입은 객체로 만들지 않는다.
  `pickle` 블롭은 읽지 않는다. `channel_values["board"]`만 꺼내고 나머지는 즉시 버린다.
- 정리: 명세에 있는 노드 id, 알려진 상태, 해석 가능한 시각, 40자로 자른 사유만 남긴다. board 안의 다른 키도 버린다.
- `langgraph`는 import하지 않는다(`ormsgpack`만). 없으면 페이지가 "설치되지 않음"과 일정만 보여 준다.
- 표 구조가 다르면(`PRAGMA table_info`에 필요한 열이 없음) "모르는 구조"로 표시한다.

지원 확인 버전: langgraph 1.3.3, langgraph-checkpoint 4.3.2, langgraph-checkpoint-sqlite 3.2.0, ormsgpack 1.13.1
(선택 의존은 `langgraph>=1.3`, `langgraph-checkpoint-sqlite>=3.2`). 테스트가 이 버전으로 실제 체크포인트를 만들어 읽는다.

### 5. 화면 (127.0.0.1:4990, 서버 렌더링, 외부 자원 없음)

- `/lg`: 그래프마다 주간 표. 행 = 어떤 노드든 실행하는 요일(요일 없는 노드가 있으면 7일), 열 = 노드. 칸: ✅ 완료 /
  ⏸ 대기(사유) / ❌ 실패(사유) / ▶ 실행 중 / 🕒 예정(오늘 이후) / ○ 기록 없음(지난 날, 기록 없음) / — 해당 없음.
  `?week=`(그 날짜가 있는 주), 이전·다음 주, `?project=`·`?session=` 필터. 스레드가 날짜면 그 날짜 행, 아니면 board 시각의
  날짜 행에 놓는다. "기록 없음"은 이슈의 다섯 상태에 더한 것이다: 지난 날을 "예정"으로 보이면 거짓이 된다.
- `/lg/graph`: 전체 그래프. 그래프마다 묶음 상자, 노드는 최장 경로 층 순서(결정론적), 그래프 안 간선은 실선, 그래프 사이
  의존은 점선 곡선. 필터 밖·미등록 끝점은 점선 상자("화면 밖" 묶음). 상태는 색 막대 + 아이콘 + 글자(색만으로 구분하지
  않음), 색은 저장소의 상태 토큰(--good/--warn/--critical/--muted). 같은 내용의 표를 함께 둔다. 날짜 스레드는 오늘 실행
  기준, `id` 스레드는 가장 최근 실행 기준.
- `/lg/pending`: 모든 그래프의 대기 노드와 재개 명령(복사 버튼). 스레드 id가 `[A-Za-z0-9._:-]{1,64}`가 아니면 명령에는
  `<thread>`로 넣는다(명령 줄에 이상한 문자가 들어가지 않게).
- 상단 탭 "LangGraph"는 등록된 그래프가 있을 때만.

### 6. CLI 요약

`moni-token lg pending --one-line`은 대기가 있으면 `⏸ 대기 N건`(영어 `⏸ N waiting`, 언어 규칙은 다른 CLI와 같음),
**없으면 아무것도 출력하지 않는다** — SessionStart 훅이 빈 줄·잡음을 남기지 않게. 출력은 콘솔 코드 페이지와 무관하게
UTF-8(cp949에 `⏸`가 없음). `--json`은 graph, thread, node, label, reason, at, resume_command.

## 대안

- **LangGraph Studio / LangSmith**: 계정·API 키, 상태가 외부로 나갈 수 있음 → 제외(이슈 본문).
- **moni_token이 그래프를 실행**(스케줄러·러너): 다른 프로젝트 코드 import·실행, 절대 규칙 2·3과 충돌 → 제외(소유자 결정).
- **`SqliteSaver.get_tuple`/`get_state_history`로 읽기**: 위 4의 쓰기 시도·객체 재구성 때문에 제외. 내부 `is_setup`을
  미리 True로 두는 방법은 비공개 속성 의존이라 제외.
- **상태 전체 해독 후 걸러 보여 주기**: 개인정보가 화면 코드까지 오므로 제외. board만 꺼낸다.
- **`__interrupt__` 쓰기(writes 표)에서 대기 사유 읽기**: `Interrupt` 객체(확장 타입)를 만들어야 해서 제외. 대기는 숨은
  노드가 board에 먼저 적는다.
- **YAML 명세**: 의존 추가 → JSON.
- **config.toml `[langgraph] checkpoint_db` 하나**(이슈 초안): 여러 그래프·프로젝트를 담지 못함 → 명세마다 경로.

## 결과

- 원문·개인정보: 등록소에는 명세(알려진 필드)와 등록 시각만, 화면·CLI에는 노드 id/라벨·상태·시각·40자 사유만.
  테스트가 `{"jd": "SECRET-JD-TEXT"}`를 담은 실제 상태로 모든 페이지·CLI 출력·등록 파일에 안 나오는지 확인한다.
- 네트워크·LLM: 판독기·페이지·CLI는 소켓 차단 상태에서 동작(테스트). `lg.py`도 LangGraph 로컬 실행만 쓴다.
- 의존: moni_token 기본 설치는 그대로 의존 0. 상황판 판독에는 `ormsgpack`(langgraph 선택 의존에 포함)이 필요.
- 한계(보류): 그래프 사이 의존은 표시만 하고 실행 순서를 강제하지 않는다(실행은 소유 프로젝트 몫). `running`은 래퍼가
  기록하지 않는다. 노드별 토큰 사용량 연결(이슈의 nice-to-have)은 하지 않았다. 판독은 최근 400 스레드까지.
  `immutable=1` 판독 직후 작성자가 쓰기를 시작하면 그 순간의 판독은 직전 상태일 수 있다(다음 요청에서 바로잡힘).
