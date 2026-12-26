# gitcontrol

깃허브를 조작해서 다른 사람과 프로젝트 공유 저장소를 만드는 사이트. 파이썬 표준 라이브러리 + HTML · CSS · JavaScript, 설치할 것 없음.

```
python server.py          # http://127.0.0.1:8850  (리눅스 ./start.sh · 윈도우 start.cmd)
```

## 할 수 있는 것

| | |
|---|---|
| **새 프로젝트** | 내 GitHub에 저장소를 만들고(README 포함) 프로젝트 폴더 위치에 같은 이름으로 클론 |
| **함께 쓰는 사람** | 프로젝트마다 GitHub 아이디나 프로필 주소를 넣어 협업자로 초대 · 초대 취소 · 빼기 (권한 pull~admin) |
| **홈페이지 게시** | GitHub Pages 켜기 (맨 위 폴더 또는 `docs/`) → `https://아이디.github.io/저장소/` |
| **변경 올리기** | 프로젝트 폴더의 변경을 커밋 + push (강제 push는 하지 않는다) |
| **대표 기능 버튼** | 코드 · 웹에서 고치기(github.dev) · 이슈 · PR · 토론 · 프로젝트 보드 · 액션 · 위키 · 릴리스 · 커밋 · 기여자 · 협업자 설정 · Pages 설정 |
| **이슈 나누기** | 이슈를 만들고 협업자에게 맡기기, 열린 이슈 · PR 보기 |

## 연결 방식

1. **GitHub API (기본)** — 토큰을 `GITHUB_TOKEN` 환경변수 → `.env` → `gh auth token` 순서로 찾는다. 코드 · 저장소에는 토큰을 넣지 않는다. git 클론 · push 때도 원격 주소에 토큰을 박지 않고 그 한 번만 머리글로 넘긴다.
2. **브라우저 (API가 안 될 때)** — 토큰이 없거나 401 · 403이면 둘 중 고른다.
   - **GitHub 화면 열기** — 새 저장소 · 협업자 설정 · Pages 설정 · 새 이슈 화면을 값이 채워진 채로 연다. 누르는 건 사람이.
   - **브라우저 에이전트에게 맡기기** — Paseo로 Claude 에이전트를 띄워(`prompts/github_browser.md`) 로그인된 브라우저를 대신 조작한다. 저장소 만들기(+클론) · 초대 · 게시 · 이슈만. 로그인 화면이나 결제 화면이 나오면 멈춘다. 진행은 화면의 「브라우저 작업」(`data/jobs.json`, `job.py`로 기록).
     - **윈도우 노트북 → ego 브라우저, 리눅스 PC → Claude in Chrome** (`os.name == "nt"`로 가른다, `AGENT_BROWSER=ego|chrome`으로 바꿀 수 있다). higsmake · makeshort와 같은 방식.

## 돈

- 공개 저장소의 Pages · 협업자 초대 · 이슈는 무료.
- **비공개 저장소의 Pages는 GitHub 유료 플랜이 필요하다** → 이 사이트는 거기서 멈추고 알려 준다(결제 화면으로 가지 않는다).

## 설정 (환경변수)

| 이름 | 기본 | |
|---|---|---|
| `GITCONTROL_PROJECTS_DIR` | 홈 폴더 | 새 프로젝트를 클론할 위치 · 목록을 읽는 위치 |
| `GITCONTROL_PORT` | 8850 | 폰은 Tailscale https 8850 |
| `AGENT_BROWSER` | 윈도우 `ego` · 리눅스 `chrome` | 브라우저 에이전트가 쓸 브라우저 |
| `GITCONTROL_MODE` | `auto` | 에이전트 모드 (`default`면 매번 허가) |
| `GITCONTROL_DRY_RUN` | (꺼짐) | `1`이면 만들기 · 초대 · 게시 · push를 실제로 하지 않고 할 일만 보여 준다 |

## 안전

- `127.0.0.1`에서만 연다 (폰은 Tailscale serve로).
- 바꾸는 요청(POST)은 이 화면만 보낼 수 있다 (`X-Gitcontrol` 머리글 — 다른 사이트가 몰래 부르지 못함).
