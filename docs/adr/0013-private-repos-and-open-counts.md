# ADR-0013: 비공개 저장소도 `/github`에, 열린 이슈와 열린 PR을 따로

- 상태: 채택 (2026-12-12)
- 승인: **사용자 승인 2026-12-12** — `/github`가 사용자 본인의 비공개 저장소도 다룬다. `[gh_traffic] include_private`
  설정(기본 false)을 두고, 사용자 PC 설정에서만 true로 켠다(CLAUDE.md 절대 규칙 3의 GitHub 예외, ADR-0010).
- 관련: CLAUDE.md 절대 규칙 1(원문 미저장)·2(LLM 0회)·3(GitHub 예외), ADR-0010(GitHub 트래픽), ADR-0011(내 클론 추정),
  ADR-0012(커밋한 날)

## 맥락

ADR-0010은 저장소 목록을 `gh repo list --visibility public`으로 묶어 공개 저장소만 다뤘다. 사용자는 비공개 저장소의
조회·클론(협업자·배포 스크립트·원격 세션)과 커밋 추이도 같은 화면에서 보고 싶어 한다. 트래픽 API는 push 권한이 있으면
비공개 저장소에도 그대로 동작한다(2026-12-12 실측: `reddol18/video_agent`의 views·clones·referrers·paths·commits 모두 200).

또 `gh_repo_stats.open_issues`는 REST `open_issues_count`라 열린 PR이 섞여 있다.

## 결정

### 1. 저장소 목록: 호출 하나, `--visibility public`은 선택

```
gh repo list [--visibility public] --source --no-archived --json nameWithOwner,isPrivate,issues,pullRequests --limit N
```

- `include_private = false`(기본): `--visibility public`을 붙인다. 비공개 저장소 이름은 응답에 오지도 않는다.
  그래도 응답에 `isPrivate`가 `false`가 아닌 항목이 있으면 코드가 한 번 더 버린다(두 번째 잠금).
- `include_private = true`: `--visibility public`을 뺀다. 공개·비공개를 한 번에 받는다.
- `guard`: `--source`·`--no-archived`·`--json <위 필드 그대로>`·`--limit N`은 **필수**, `--visibility`는 값이 `public`일
  때만 선택적으로 허용. `--visibility private|internal|all`, 다른 필드, `--fork`·`--jq`·소유자 인자, 필수 플래그가 빠진
  호출은 모두 `NotAllowed`. 포크·보관 저장소는 이전처럼 빠진다.
- 저장소별 호출(`repos/{o}/{r}`, traffic 4종, commits)은 그대로이고 비공개 저장소에도 같은 모양으로 쓴다. 허용 목록에
  새 경로는 없다.

### 2. 열린 이슈·열린 PR: 같은 목록 호출에서 (호출 +0)

gh는 `issues`·`pullRequests` 필드를 GraphQL `issues(states: OPEN){totalCount}`, `pullRequests(states: OPEN){totalCount}`로
묻는다. 따라서 `issues.totalCount`는 PR이 빠진 열린 이슈 수다(실측: moni_token 2 = REST `open_issues_count` 2, PR 0).
추가 호출 없이 목록 호출 하나로 얻는다.

### 3. 저장: moni_token SQLite `gh_repo_meta` (Mnemento 스키마는 그대로)

```sql
CREATE TABLE IF NOT EXISTS gh_repo_meta (repo TEXT PRIMARY KEY, private INTEGER NOT NULL,
    open_issues INTEGER, open_prs INTEGER, snapshot_on TEXT NOT NULL)
```

- 최신 목록만(저장소당 한 행, `INSERT OR REPLACE`). 숫자와 저장소 이름뿐, 이슈 제목·본문 없음.
- `db.PRESERVE`에 넣어 스키마 재구성 때도 남긴다(다른 gh 표와 같은 방식). `SCHEMA_VERSION`은 그대로(`IF NOT EXISTS`).
- 비공개 저장소의 트래픽·통계·커밋 수는 공개 저장소와 같은 Mnemento 시계열·moni_token 표에 들어간다. 모두 로컬.

### 4. `/github`

- 비공개 저장소 이름 옆에 작은 "private / 비공개" 배지.
- `include_private`가 켜져 있으면 "전체 / 공개 / 비공개" 링크(`/github?vis=all|public|private`, 각 개수 표시). 서버가
  고른 집합만 그린다. 템플릿뿐, 스크립트·LLM 없음. 모르는 값은 `all`.
- `include_private`가 꺼져 있으면 `gh_repo_meta`가 비공개라고 아는 저장소는 Mnemento에 예전 점이 남아 있어도 숨긴다.
- `gh_repo_meta`에 수가 있으면 "열린 이슈"(이슈만)와 "열린 PR"을 따로 보이고, 섞인 "열린 이슈+PR"은 감춘다. 없으면
  예전처럼 섞인 수.

## 근거

- 두 번째 `--visibility private` 호출보다 플래그를 선택으로 두는 쪽이 guard가 단순하다(목록 호출은 여전히 한 모양, 값도
  `public` 하나). 호출 수도 하루 1회 그대로.
- 필수 플래그를 guard가 강제하도록 바꿔, 포크·보관 저장소·무제한 목록이 실수로 섞일 여지를 없앴다(이전에는
  `--visibility`만 필수였다).
- 이슈·PR 수를 위해 새 허용 호출(`gh api repos/{o}/{r}/pulls` 등)을 넣지 않아도 된다.

## 대안

- `--visibility private`로 두 번째 호출: guard에 값 두 개와 호출 두 모양이 생기고 호출 수가 늘어난다. 기각.
- REST `pulls?state=open`으로 PR 수를 따로 세서 `open_issues_count`에서 빼기: 저장소마다 호출 +1, 허용 목록 확장. 기각.
- `gh_repo_stats` Mnemento 스키마에 `open_prs`·`private` 추가: 사용자 지시로 Mnemento 스키마는 바꾸지 않는다. 기각.

## 결과

- 2026-12-12 실제 실행: `check` gh 호출 1회, 저장소 43개. `collect` 43개(비공개 17개 추가), gh 호출 259회
  (1 + 43 × 6), 실패 0. `/github` 200, 섹션 43, 배지 17, 필터 동작(공개 26 / 비공개 17).
- 비공개 저장소의 클론 수 해석: 협업자·CI·배포 스크립트의 클론이 섞여 "외부" 추정(ADR-0011)의 뜻이 공개 저장소와 다르다.
  화면 문구는 그대로이며, 필요하면 후속으로 구분한다.
- push 권한이 없는 비공개 저장소(다른 소유자의 저장소를 `repos`에 넣은 경우)는 이전처럼 `Forbidden`으로 그 저장소만 빠진다.
