# ADR-0011: 내 클론을 빼는 추정 — 로그에서 센 내 클론, 외부 추정, GitHub 트래픽 켜고 끄기

- 상태: 채택 (issue https://github.com/reddol18/moni_token/issues/20, 2026-12-03)
- 관련: CLAUDE.md 절대 규칙 1(원문 미저장)·2(LLM 0회)·5(원본 로그를 컨텍스트로 읽지 않음), ADR-0008(AWS 켜고 끄기 방식), ADR-0010(GitHub 트래픽)

## 맥락

`/github`(ADR-0010)의 클론 수는 GitHub 값 그대로라 사용자 자신의 개발용 클론이 섞여 있다. 사용자는 외부 관심만 보고 싶어
한다(2026-12-03). 그런데 트래픽 API는 하루 합계 `count`·`uniques`만 주고, 사용자·IP·클라이언트별 분해가 없다. 정확히 빼는 것은
불가능하므로 결과는 **추정**이어야 한다.

### GitHub이 클론으로 세는 것 (2026-12-03 공식 문서 확인)

| 사실 | 출처 |
|---|---|
| 트래픽 화면은 "full clones (not fetches)"를 보여 준다. 즉 **fetch는 세지 않는다.** pull은 따로 언급이 없지만 git 프로토콜상 fetch다. | https://docs.github.com/en/repositories/viewing-activity-and-data-for-your-repository/viewing-traffic-to-a-repository |
| 모든 트래픽 데이터는 UTC+0 기준. 클론과 방문자 정보는 매시간, 유입 경로·인기 콘텐츠는 매일 갱신. | 같은 문서 |
| REST: "the total number of clones and breakdown per day or week for the last 14 days", "Timestamps are aligned to UTC midnight". `count`·`uniques`의 정의는 문서에 없음. | https://docs.github.com/en/rest/metrics/traffic?apiVersion=2022-11-28 |
| 고유 클론(uniques): 공식 문서에 정의가 없다. GitHub 블로그(2014)가 "how many unique GitHub users (or anonymous IP addresses) did the cloning"이라고 설명한다. | https://github.blog/news-insights/product-news/clone-graphs/ |

결론: 빼야 할 것은 **전체 클론**뿐이다. `git fetch`/`pull`과 마켓플레이스 업데이트(캐시된 클론에서 pull)는 GitHub 클론
수에 더해지지 않는다. 고유 클론은 GitHub 사용자(익명이면 IP) 단위라, 내가 클론한 날 이 PC는 고유 1명으로 본다.

## 결정

1. **로그에서 내 클론을 센다** (`ownclones.py`). 사용량 수집기와 같은 로그 파일 목록(`collector.log_files`)을 읽기
   전용으로, 파일별 오프셋을 따로 두고 증분으로 읽는다. 대상은 Bash/PowerShell 도구 호출의 `command`와 `/plugin`
   슬래시 명령의 인자다. 결정론적 정규식으로 메모리에서만 맞춰 보고 버린다.
   - 종류: `clone`(git clone, gh repo clone), `fetch`(URL을 적은 git fetch/pull), `plugin_add`(marketplace add),
     `plugin_update`, `plugin_install`(마켓플레이스 이름이 내 저장소 이름 하나와 같을 때만), `pip`(uv/uvx/pip/pipx의
     `git+https://github.com/...`).
   - 저장소는 URL·`owner/name`에서 뽑고, **추적 중인 내 저장소**(마지막 gh-traffic 실행의 목록 ∪ 설정의 `repos` ∪
     Mnemento에 이미 있는 저장소, 읽기 전용)에 없으면 버린다. `git commit -m "… clone <url>"`처럼 `clone`이 git의
     하위 명령이 아니면 세지 않는다.
   - 빼는 종류(`SUBTRACT`)는 `clone`, `plugin_add`, `pip`. 나머지는 세어서 표시만 한다(위 GitHub 사실).
2. **저장: 선택지 A** — moni_token 자체 `usage.db`에 `own_clones(day, repo, kind, count)`. 날짜는 GitHub과 같은 UTC 날짜.
   같은 줄을 두 번 세지 않도록(재개한 세션은 앞선 줄을 새 파일에 복사한다) 도구 호출 id만 `own_clone_seen`에 둔다.
   모두 `CREATE TABLE IF NOT EXISTS`라 스키마 버전을 올리지 않았고, Claude Code가 오래된 로그를 지우므로 스키마 재구성
   때도 보존(PRESERVE)한다. Mnemento 스키마는 바꾸지 않는다(선택지 B는 사용자 승인이 필요한 스키마 변경이라 기각).
3. **`/github`에 전체 / 내 것 / 외부 추정.** 페이지가 열릴 때 두 출처를 합친다.
   - 외부 ≈ `max(0, count − ours)`, 외부 고유 ≈ 내가 클론한 날 `max(0, uniques − 1)`, 아니면 `uniques`.
   - 둘 다 "추정" 표시와 한 줄 방법 설명, 알려진 빈틈 한 줄을 함께 보인다.
   - 봇·자동화 표시: 하루 클론 20회 이상이고 고유 1명당 5회 이상. 실제 데이터에서 pnu_api_mcp 11-26(206회/고유 85)은
     고유가 많아 해당하지 않고, 11-30(31회/고유 2)이 해당한다.
   - 집계는 `/github`를 열 때(증분)와 매일 `gh-traffic collect` 전에 돈다. `gh-traffic own-clones`로 직접 돌릴 수 있다.
4. **켜고 끄기를 화면에서** (같은 날 추가 요구). AWS 카드(ADR-0008)와 같은 방식이다.
   - 사용량 페이지에 GitHub 트래픽 카드: 점검(`gh-traffic check`, 쓰지 않음), 켜기/끄기, 꺼져 있을 때 설정 안내.
   - POST `/api/gh/check`(필드 없음), `/api/gh/settings`(`enabled`만). 같은 Host·Origin, 프로세스별 `X-Moni-Token`, JSON만.
   - 켜기는 현재 설정으로 통과한 점검이 있어야 한다(설정 키가 다르면 다시 점검).
   - `config.toml`은 `[gh_traffic]`의 `enabled` 줄만 고친다(없으면 넣는다). 다른 키·표·주석은 그대로이고, 쓰기 전에
     다시 읽어 바뀐 값이 `enabled` 하나뿐인지 확인한다. AWS처럼 표 전체를 다시 쓰지 않는 이유: 이 표에는 화면에서 다루지
     않는 키(`mnemento_db`, `repos` …)가 있다.
   - CLI: `gh-traffic enable`(점검을 먼저 하고 통과해야 켬), `disable`.
   - 끄면: 매일 작업은 그대로 두고, 실행되면 프로세스 없이 바로 끝난다. AWS 쪽도 갱신 스레드를 남겨 둔 채 설정을 매번
     읽고 꺼져 있으면 아무것도 하지 않으므로 같은 방식이다. 작업을 지우면 다시 켤 때 예약을 다시 해야 하고, 켜고 끄기가
     작업 스케줄러 권한에 묶인다. `/github`는 데이터를 보이지 않고 짧은 안내만, 상단 링크는 숨긴다. Mnemento에 저장된
     데이터는 지우지 않으며 화면에 그렇게 적는다.

## 실측 비교 (2026-12-03, 최근 14일 = 11-20 ~ 12-03 UTC)

로그 916개 파일 전체를 한 번 읽었다(72초). 일치한 명령 16건, 모두 `clone`(git clone 12, gh repo clone 4). fetch·pull은
URL을 적은 경우가 없었고(URL 없는 pull 122건, fetch 33건은 저장소를 알 수 없음), `/plugin` 슬래시 명령은 로그에 0건,
`marketplace add`는 로컬 폴더 대상 2건뿐이었다. 14일 안에서 내 클론이 있던 날:

| 날짜(UTC) | 저장소 | GitHub 클론 | GitHub 고유 | 내 것 | 외부 추정 | 외부 고유 추정 |
|---|---|---|---|---|---|---|
| 11-23 | dev5min | 10 | 5 | 1 | 9 | 4 |
| 11-23 | play-launch-skill | 38 | 22 | 1 | 37 | 21 |
| 11-25 | video-agent | 45 | 31 | 2 | 43 | 30 |
| 12-01 | gyj_release | 6 | 4 | 1 | 5 | 3 |
| 12-02 | dev5min | (아직 없음) | | 1 | | |
| 12-02 | play-launch-skill | (아직 없음) | | 1 | | |

14일 합계(26개 저장소, GitHub 행 13일치): GitHub 클론 1,771 / 고유 814 / 내 것 7 / 외부 추정 1,766. 내 클론이 있던 날은
모두 GitHub 클론 ≥ 내 것, 고유 ≥ 1이라 모순은 없다. 다만 내 몫(0.4%)이 작아서 이 비교로 "fetch가 세지 않는다"를 독립적으로
검증할 수는 없다. 그 판단은 위 공식 문서에 기댄다.

## 대안

- 선택지 B(Mnemento 시계열에 `own_clones` 값 추가): 스키마 변경 승인이 필요하고, 로컬 추정값을 GitHub 원자료와 섞게 된다.
- 사용량 수집기(`collector`)에 붙이기: 이미 읽은 로그를 다시 읽지 않으므로 과거분을 채우려면 DB 재구성이 필요하다. 별도
  오프셋으로 독립시켰다.
- URL 없는 `git pull`을 현재 폴더의 원격으로 추정: 폴더 경로와 git 설정을 읽어야 하고, 어차피 GitHub이 fetch를 세지 않아
  얻는 것이 없다.

## 결과

- 외부 관심을 "추정"으로 볼 수 있다. 로그에 남지 않는 클론(일반 터미널, IDE, 다른 PC)은 못 보고, CI와 다른 기기는 외부로
  센다. 이 빈틈은 페이지와 README에 적었다.
- 첫 집계는 로그 전체를 한 번 읽는다(약 1분). 이후는 증분이다.
- 저장되는 것은 날짜·저장소·종류·횟수, 그리고 중복 방지용 도구 호출 id와 로그 파일별 읽은 위치뿐이다.
- 후속(2026-12-03, ADR-0012): 원격(클라우드) 세션의 클론을 종류 `remote_session`으로 더해 "내 것"에 넣는다. 커밋
  트레일러로 찾으며, 로컬 세션 id는 해시로만 둔다.
