"""gitcontrol — 깃허브를 조작해서 다른 사람과 프로젝트 공유 저장소를 만드는 사이트 (표준 라이브러리만)

    python server.py            # http://127.0.0.1:8850 (이 PC 전용, 폰은 Tailscale https 8850)
    python server.py 8850 --no-browser

하는 일
  1. 내 GitHub에 저장소를 만들고, 내 컴퓨터(프로젝트 폴더 위치)에 같은 이름으로 클론
  2. 프로젝트마다 다른 사람의 GitHub 아이디를 넣어 협업자로 초대 (초대 취소 · 협업자 빼기)
  3. GitHub Pages로 홈페이지에 게시 (공개 저장소 — 무료)
  4. GitHub API가 안 되면(토큰 없음 · 권한 없음) 로그인된 브라우저로 한다 — 둘 중 고른다
     · GitHub 화면을 값이 채워진 채로 열기 (누르는 건 사람이)
     · Paseo로 Claude 에이전트를 띄워 브라우저를 대신 조작하기
       (윈도우 노트북은 ego 브라우저, 리눅스 PC는 Claude in Chrome — higsmake와 같은 방식)
  5. Issues · Pull requests · Actions 같은 대표 기능 버튼

환경변수
  GITCONTROL_PROJECTS_DIR  클론할 위치 (기본: 홈 폴더 — 다른 프로젝트들과 같은 자리)
  GITCONTROL_PORT          포트 (기본 8850)
  GITCONTROL_DRY_RUN=1     만들기 · 초대 · 게시 · push를 실제로 하지 않고 무엇을 할지만 돌려준다 (시험용)
  GITHUB_TOKEN             토큰 (없으면 .env → `gh auth token` 순서로 찾는다)
  AGENT_BROWSER=ego|chrome 브라우저 에이전트가 쓸 브라우저 (기본: 윈도우 ego · 리눅스 chrome)
  GITCONTROL_MODE          에이전트 모드 (기본 auto — 결제 말고는 묻지 않음, default면 매번 허가)

API (POST는 모두 JSON, 머리글 X-Gitcontrol: 1 필요 — 다른 사이트가 몰래 부르지 못하게)
  GET  /api/status                 로그인 상태 · 프로젝트 폴더 위치
  GET  /api/projects               GitHub에 연결된 내 프로젝트 폴더 목록
  GET  /api/project?name=          저장소 · 협업자 · 초대 · Pages · 이슈/PR · 로컬 변경
  POST /api/create   {name, description, private}   저장소 만들기 + 클론
  POST /api/clone    {name, owner?}                  이미 있는 저장소 클론
  POST /api/invite   {name, username, permission}    협업자 초대
  POST /api/uninvite {name, invitation_id}           초대 취소
  POST /api/remove   {name, username}                협업자 빼기
  POST /api/push     {name, message}                 변경 커밋 + push
  POST /api/publish  {name, branch?, path?}          GitHub Pages 켜기
  POST /api/issue    {name, title, body, assignees?} 이슈 만들기
  POST /api/agent    {action, ...위와 같은 값}        API 대신 브라우저 에이전트에게 맡기기
  GET  /api/jobs                   브라우저 에이전트 작업 목록
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except AttributeError:
    pass

import github_api as gh
from github_api import GitHubError

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
PORT = int(os.environ.get("GITCONTROL_PORT", "8850"))
PROJECTS_DIR = Path(os.environ.get("GITCONTROL_PROJECTS_DIR") or Path.home()).expanduser()
DRY_RUN = os.environ.get("GITCONTROL_DRY_RUN", "") not in ("", "0", "false")
WINDOWS = os.name == "nt"

REPO_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
USER_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
ORIGIN = re.compile(r"github\.com[:/]([^/]+)/(.+?)(?:\.git)?/?$")
PERMISSIONS = {"pull", "triage", "push", "maintain", "admin"}
_me_cache = {}
_lock = threading.Lock()

# 브라우저 에이전트 — 윈도우 노트북은 ego 브라우저, 리눅스 PC는 Claude in Chrome. (higsmake와 같은 규칙)
AGENT_BROWSER = os.environ.get("AGENT_BROWSER") or ("ego" if WINDOWS else "chrome")
BROWSER_LABEL = {"ego": "ego 브라우저", "chrome": "Claude in Chrome"}.get(AGENT_BROWSER, AGENT_BROWSER)
PROVIDER = os.environ.get("GITCONTROL_PROVIDER", "claude")
MODE = os.environ.get("GITCONTROL_MODE", "auto")
MODE = "" if MODE == "default" else MODE
JOBS_FILE = ROOT / "data" / "jobs.json"
PROMPT_FILE = ROOT / "prompts" / "github_browser.md"
ROLE = {"pull": "Read", "triage": "Triage", "push": "Write", "maintain": "Maintain", "admin": "Admin"}
_jobs_lock = threading.Lock()


class UserError(Exception):
    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


# ---------- git ----------
def git_env():
    """토큰을 원격 주소에 박지 않고, 이번 한 번만 머리글로 넘긴다."""
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    token, _ = gh.get_token()
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
                   GIT_CONFIG_VALUE_0=f"Authorization: Basic {basic}")
    return env


def git(args, cwd=None, timeout=120):
    r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=git_env(), timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def origin_of(folder):
    code, out = git(["remote", "get-url", "origin"], cwd=folder, timeout=10)
    if code != 0:
        return None
    m = ORIGIN.search(out.strip())
    return (m.group(1), m.group(2)) if m else None


def local_state(folder):
    if not (folder / ".git").exists():
        return None
    code, branch = git(["symbolic-ref", "--short", "HEAD"], cwd=folder, timeout=10)
    if code != 0:
        branch = "(브랜치 없음)"
    _, status = git(["status", "--porcelain"], cwd=folder, timeout=20)
    code, ahead = git(["rev-list", "--count", "@{u}..HEAD"], cwd=folder, timeout=10)
    return {
        "path": str(folder),
        "branch": branch.strip(),
        "changes": len([x for x in status.splitlines() if x.strip()]),
        "ahead": int(ahead) if code == 0 and ahead.isdigit() else None,
    }


# ---------- 도움 ----------
def me():
    with _lock:
        token, source = gh.get_token()
        if _me_cache.get("token") != token:
            _me_cache.clear()
            _me_cache["token"] = token
            _me_cache["user"] = gh.me() if token else None
        return _me_cache["user"], source


def check_name(name):
    name = (name or "").strip()
    if not REPO_NAME.match(name) or name in (".", "..") or name.endswith(".git"):
        raise UserError("저장소 이름은 영문 · 숫자 · . _ - 만, 100자 안으로 써 주세요.")
    return name


def check_user(username):
    username = (username or "").strip().lstrip("@")
    m = re.search(r"github\.com/([^/?#]+)", username)  # 프로필 주소를 붙여 넣어도 된다
    if m:
        username = m.group(1)
    if not USER_NAME.match(username):
        raise UserError("GitHub 아이디나 프로필 주소(https://github.com/아이디)를 넣어 주세요.")
    return username


def project(name):
    """프로젝트 이름 → (폴더, owner, repo). 폴더가 없으면 내 계정의 같은 이름 저장소로 본다."""
    name = check_name(name)
    folder = PROJECTS_DIR / name
    if folder.is_dir():
        o = origin_of(folder)
        if not o:
            raise UserError(f"{folder} 는 GitHub 저장소에 연결돼 있지 않아요 (origin 없음).")
        return folder, o[0], o[1]
    user, _ = me()
    if not user:
        raise UserError("GitHub에 로그인돼 있지 않아요.", 401)
    return None, user["login"], name


def fallback(url, message, action=None):
    """API가 안 될 때: GitHub 화면 주소와, 브라우저 에이전트에게 맡길 수 있는 일(action)을 돌려준다."""
    return {"ok": False, "fallback_url": url, "error": message, "agent_action": action,
            "agent_browser": BROWSER_LABEL,
            "hint": "API로는 못 했어요. GitHub 화면을 직접 열거나, 브라우저 에이전트에게 맡길 수 있어요."}


def api_or_browser(e, url, action=None):
    if e.status in (0, 401, 403):
        return fallback(url, e.message, action)
    raise UserError(e.message, 400 if e.status in (404, 422) else 502)


# ---------- API 처리 ----------
def status():
    try:
        user, source = me()
        login_error = ""
    except GitHubError as e:
        user, source, login_error = None, "", e.message
    return {
        "ok": True,
        "login": user["login"] if user else None,
        "name": (user or {}).get("name"),
        "avatar": (user or {}).get("avatar_url"),
        "plan": ((user or {}).get("plan") or {}).get("name"),
        "token_source": source,
        "login_error": login_error,
        "projects_dir": str(PROJECTS_DIR),
        "dry_run": DRY_RUN,
        "git": bool(shutil.which("git")),
        "gh_cli": bool(shutil.which("gh")),
        "agent_browser": BROWSER_LABEL,
        "paseo": bool(paseo_cmd(quiet=True)),
    }


def projects():
    items = []
    if PROJECTS_DIR.is_dir():
        for folder in sorted(PROJECTS_DIR.iterdir(), key=lambda p: p.name.lower()):
            if folder.name.startswith(".") or not (folder / ".git").exists():
                continue
            o = origin_of(folder)
            if o:
                items.append({"name": folder.name, "owner": o[0], "repo": o[1], "path": str(folder)})
    try:
        user, _ = me()
    except GitHubError:
        user = None
    login = (user or {}).get("login")
    for it in items:
        it["mine"] = bool(login) and it["owner"].lower() == login.lower()
    return {"ok": True, "projects": items}


def project_detail(name):
    folder, owner, repo = project(name)
    out = {"ok": True, "name": name, "owner": owner, "repo": repo,
           "html_url": f"https://github.com/{owner}/{repo}",
           "local": local_state(folder) if folder else None}
    try:
        info = gh.repo(owner, repo)
    except GitHubError as e:
        out.update(api_error=e.message)
        return out
    out["info"] = {k: info.get(k) for k in ("description", "private", "default_branch", "has_issues",
                                           "has_wiki", "has_discussions", "open_issues_count", "homepage")}
    can_admin = (info.get("permissions") or {}).get("admin", False)
    out["can_admin"] = can_admin
    for key, call in (("collaborators", gh.collaborators), ("invitations", gh.invitations)):
        try:
            data = call(owner, repo) if can_admin or key == "collaborators" else []
            if key == "collaborators":
                out[key] = [{"login": c["login"], "avatar": c.get("avatar_url"),
                             "role": c.get("role_name")} for c in data]
            else:
                out[key] = [{"id": i["id"], "login": (i.get("invitee") or {}).get("login"),
                             "permission": i.get("permissions")} for i in data]
        except GitHubError as e:
            out[key] = []
            out[key + "_error"] = e.message
    try:
        p = gh.pages(owner, repo)
        out["pages"] = {"url": p.get("html_url"), "status": p.get("status"),
                        "source": p.get("source")} if p else None
    except GitHubError as e:
        out["pages"], out["pages_error"] = None, e.message
    try:
        out["issues"] = [{"number": i["number"], "title": i["title"], "url": i["html_url"],
                          "user": i["user"]["login"]} for i in gh.issues(owner, repo) if "pull_request" not in i]
        out["pulls"] = [{"number": p["number"], "title": p["title"], "url": p["html_url"],
                         "user": p["user"]["login"]} for p in gh.pulls(owner, repo)]
    except GitHubError as e:
        out["issues"], out["pulls"], out["issues_error"] = [], [], e.message
    return out


def clone_into(owner, repo, dest):
    if DRY_RUN:
        return {"dry_run": True, "would": f"git clone https://github.com/{owner}/{repo}.git {dest}"}
    dest.parent.mkdir(parents=True, exist_ok=True)
    code, out = git(["clone", f"https://github.com/{owner}/{repo}.git", str(dest)], timeout=300)
    if code != 0:
        raise UserError(f"클론하지 못했어요: {out[-400:]}", 502)
    return {"path": str(dest)}


def create(body):
    name = check_name(body.get("name"))
    description = (body.get("description") or "").strip()[:350]
    private = bool(body.get("private"))
    dest = PROJECTS_DIR / name
    if dest.exists():
        raise UserError(f"{dest} 폴더가 이미 있어요. 다른 이름을 쓰거나, 그 폴더를 먼저 정리해 주세요.", 409)
    new_url = (f"https://github.com/new?name={quote(name)}&description={quote(description)}"
               f"&visibility={'private' if private else 'public'}")
    if DRY_RUN:
        return {"ok": True, "dry_run": True,
                "would": [f"GitHub에 저장소 {name} 만들기 ({'비공개' if private else '공개'})", f"{dest} 에 클론"]}
    try:
        user, _ = me()
        if not user:
            return fallback(new_url, "GitHub 토큰이 없어요.", "create")
        made = gh.create_repo(name, description, private, auto_init=True)
    except GitHubError as e:
        return api_or_browser(e, new_url, "create")
    result = clone_into(made["owner"]["login"], made["name"], dest)
    return {"ok": True, "html_url": made["html_url"], "path": result.get("path"), "name": made["name"]}


def clone(body):
    name = check_name(body.get("name"))
    owner = (body.get("owner") or "").strip()
    if not owner:
        user, _ = me()
        if not user:
            raise UserError("GitHub에 로그인돼 있지 않아요 — 주인(owner)을 같이 넣어 주세요.", 401)
        owner = user["login"]
    elif not USER_NAME.match(owner):
        raise UserError("주인(owner) 이름이 이상해요.")
    dest = PROJECTS_DIR / name
    if dest.exists():
        raise UserError(f"{dest} 폴더가 이미 있어요.", 409)
    return {"ok": True, **clone_into(owner, name, dest)}


def invite(body):
    _, owner, repo = project(body.get("name"))
    username = check_user(body.get("username"))
    permission = body.get("permission") or "push"
    if permission not in PERMISSIONS:
        raise UserError("권한은 pull · triage · push · maintain · admin 중 하나예요.")
    access_url = f"https://github.com/{owner}/{repo}/settings/access"
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"{username} 을(를) {owner}/{repo} 에 {permission} 권한으로 초대"}
    try:
        if not gh.user_exists(username):
            raise UserError(f"GitHub에 {username} 이라는 사람이 없어요.", 404)
        result = gh.invite(owner, repo, username, permission)
    except GitHubError as e:
        return api_or_browser(e, access_url, "invite")
    if not result:
        return {"ok": True, "message": f"{username} 은(는) 이미 협업자예요."}
    return {"ok": True, "message": f"{username} 에게 초대를 보냈어요. 받은 사람이 수락하면 함께 쓸 수 있어요.",
            "invitation_url": result.get("html_url")}


def uninvite(body):
    _, owner, repo = project(body.get("name"))
    try:
        inv = int(body.get("invitation_id"))
    except (TypeError, ValueError):
        raise UserError("초대 번호가 없어요.")
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"초대 {inv} 취소"}
    try:
        gh.cancel_invitation(owner, repo, inv)
    except GitHubError as e:
        return api_or_browser(e, f"https://github.com/{owner}/{repo}/settings/access")
    return {"ok": True, "message": "초대를 취소했어요."}


def remove(body):
    _, owner, repo = project(body.get("name"))
    username = check_user(body.get("username"))
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"{username} 을(를) {owner}/{repo} 협업자에서 빼기"}
    try:
        gh.remove_collaborator(owner, repo, username)
    except GitHubError as e:
        return api_or_browser(e, f"https://github.com/{owner}/{repo}/settings/access")
    return {"ok": True, "message": f"{username} 을(를) 협업자에서 뺐어요."}


def push(body):
    folder, owner, repo = project(body.get("name"))
    if not folder:
        raise UserError("이 컴퓨터에 프로젝트 폴더가 없어요 — 먼저 클론해 주세요.")
    message = (body.get("message") or "").strip() or "gitcontrol에서 올림"
    state = local_state(folder)
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"{folder}: 변경 {state['changes']}개 커밋 + push"}
    log = []
    if state["changes"]:
        for args in (["add", "-A"], ["commit", "-m", message]):
            code, out = git(args, cwd=folder)
            log.append(out[-300:])
            if code != 0:
                raise UserError(f"git {args[0]} 실패: {out[-400:]}")
    code, out = git(["push", "-u", "origin", "HEAD"], cwd=folder, timeout=300)
    log.append(out[-300:])
    if code != 0:
        raise UserError(f"push 실패 (강제 push는 하지 않아요 — 먼저 pull 해 주세요): {out[-400:]}", 502)
    return {"ok": True, "message": "올렸어요.", "log": log}


def publish(body):
    folder, owner, repo = project(body.get("name"))
    pages_url = f"https://github.com/{owner}/{repo}/settings/pages"
    try:
        info = gh.repo(owner, repo)
        user, _ = me()
    except GitHubError as e:
        return api_or_browser(e, pages_url, "publish")
    branch = (body.get("branch") or info.get("default_branch") or "main").strip()
    path = body.get("path") or "/"
    if path not in ("/", "/docs"):
        raise UserError("게시할 폴더는 / (맨 위) 또는 /docs 만 돼요.")
    plan = ((user or {}).get("plan") or {}).get("name", "")
    if info.get("private") and plan not in ("pro", "team", "business", "enterprise"):
        # 비공개 저장소의 Pages는 유료 플랜(GitHub Pro 이상)이 필요하다 → 여기서 멈춘다.
        # 토큰에 따라 plan이 안 보일 때(None)도 무료로 보고 멈춘다.
        raise UserError("비공개 저장소를 홈페이지로 게시하려면 GitHub 유료 플랜(Pro 이상)이 필요해요. "
                        "결제는 이 사이트가 하지 않아요 — 저장소를 공개로 바꾸거나, 직접 결정해 주세요.", 402,
                        payment=True)
    existing = gh.pages(owner, repo)
    if existing:
        return {"ok": True, "message": "이미 게시돼 있어요.", "url": existing.get("html_url")}
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"{owner}/{repo} 의 {branch} 브랜치 {path} 를 GitHub Pages로 게시"}
    try:
        p = gh.enable_pages(owner, repo, branch, path)
    except GitHubError as e:
        return api_or_browser(e, pages_url, "publish")
    note = ""
    if folder and not any((folder / ("docs" if path == "/docs" else "") / f).exists()
                          for f in ("index.html", "index.md", "README.md")):
        note = " (폴더에 index.html이 없어서 빈 화면일 수 있어요)"
    return {"ok": True, "url": p.get("html_url"),
            "message": "게시를 켰어요. 1~2분 뒤에 주소가 열려요." + note}


def issue(body):
    _, owner, repo = project(body.get("name"))
    title = (body.get("title") or "").strip()
    if not title:
        raise UserError("이슈 제목을 써 주세요.")
    assignees = [check_user(a) for a in (body.get("assignees") or []) if a]
    new_url = f"https://github.com/{owner}/{repo}/issues/new?title={quote(title)}&body={quote(body.get('body') or '')}"
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"{owner}/{repo} 에 이슈 '{title}' 만들기"}
    try:
        made = gh.create_issue(owner, repo, title, body.get("body") or "", assignees)
    except GitHubError as e:
        return api_or_browser(e, new_url, "issue")
    return {"ok": True, "url": made["html_url"], "message": f"이슈 #{made['number']} 을(를) 만들었어요."}


# ---------- 브라우저 에이전트 (API가 안 될 때) ----------
def paseo_cmd(quiet=False):
    """윈도우에서는 paseo.cmd 대신 node로 직접 실행 (한글 인자 깨짐 방지) — higsmake와 같다."""
    if WINDOWS:
        js = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@getpaseo" / "cli" / "bin" / "paseo"
        node = shutil.which("node")
        if js.is_file() and node:
            return [node, "--disable-warning=DEP0040", str(js)]
    exe = shutil.which("paseo")
    if exe:
        return [exe]
    if quiet:
        return None
    raise UserError("paseo CLI를 찾지 못했어요 (npm install -g @getpaseo/cli).", 503)


def run_paseo(args, timeout=60):
    r = subprocess.run(paseo_cmd() + args, capture_output=True, timeout=timeout,
                       encoding="utf-8", errors="replace", cwd=str(ROOT))
    if r.returncode != 0:
        raise UserError("Paseo 실행 실패: " + (r.stderr or r.stdout).strip()[:600], 502)
    return r.stdout


def read_jobs():
    try:
        return json.loads(JOBS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def write_jobs(jobs):
    JOBS_FILE.parent.mkdir(exist_ok=True)
    tmp = JOBS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(JOBS_FILE)


def pick_browser(text):
    """지시서의 <!--ego-->…<!--/ego--> · <!--chrome-->…<!--/chrome--> 중 이 PC 쪽만 남긴다."""
    drop = "chrome" if AGENT_BROWSER == "ego" else "ego"
    text = re.sub(rf"<!--{drop}-->\n.*?<!--/{drop}-->\n", "", text, flags=re.S)
    return re.sub(rf"<!--/?{AGENT_BROWSER}-->\n", "", text)


def browser_task(action, body, login):
    """(할 일, 시작 주소, 사용자 입력, 끝난 뒤 할 일, 제목). 이름 · 아이디는 검사한 값만 넣는다."""
    who = login or "브라우저에 로그인된 계정"
    if action == "create":
        name = check_name(body.get("name"))
        private = bool(body.get("private"))
        dest = PROJECTS_DIR / name
        if dest.exists():
            raise UserError(f"{dest} 폴더가 이미 있어요.", 409)
        desc = (body.get("description") or "").strip()[:350]
        task = (f"- {who} 계정에 새 저장소를 만든다. 이름 `{name}` · **{'Private' if private else 'Public'}** · "
                f"「Add a README file」 켜기 · 설명(Description)은 아래 사용자 입력 그대로(비어 있으면 비움).\n"
                f"- 「Create repository」를 누른다. 이름이 이미 있다고 나오면 만들지 말고 failed로 끝낸다.")
        url = (f"https://github.com/new?name={quote(name)}&description={quote(desc)}"
               f"&visibility={'private' if private else 'public'}")
        after = (f"   그다음 이 PC에 내려받는다: `git clone https://github.com/<주인>/{name}.git \"{dest}\"` "
                 f"(<주인>은 만든 저장소 주소에서 읽는다). 클론이 안 되면 note에 남긴다.")
        return task, url, desc, after, f"저장소 만들기 {name}"
    if action == "invite":
        _, owner, repo = project(body.get("name"))
        username = check_user(body.get("username"))
        permission = body.get("permission") or "push"
        if permission not in ROLE:
            raise UserError("권한은 pull · triage · push · maintain · admin 중 하나예요.")
        task = (f"- `{owner}/{repo}` 의 Settings → Collaborators(Access)에서 「Add people」로 `{username}` 을 찾아 "
                f"역할 **{ROLE[permission]}** 로 초대한다. 검색 결과의 아이디가 정확히 `{username}` 인지 확인하고, 다르면 초대하지 않는다.")
        return task, f"https://github.com/{owner}/{repo}/settings/access", "", "", f"초대 {username} → {repo}"
    if action == "publish":
        _, owner, repo = project(body.get("name"))
        path = body.get("path") or "/"
        if path not in ("/", "/docs"):
            raise UserError("게시할 폴더는 / 또는 /docs 만 돼요.")
        branch = (body.get("branch") or "main").strip()
        if not REPO_NAME.match(branch):
            raise UserError("브랜치 이름이 이상해요.")
        task = (f"- `{owner}/{repo}` 의 Settings → Pages에서 Source를 「Deploy from a branch」, 브랜치 `{branch}`, "
                f"폴더 `{'/(root)' if path == '/' else '/docs'}` 로 두고 Save.\n"
                f"- 비공개 저장소라 유료 플랜(Upgrade)을 요구하면 **누르지 말고** 결제 규칙대로 멈춘다.\n"
                f"- 저장 뒤 화면에 나오는 사이트 주소(https://….github.io/…)를 결과 주소로 남긴다.")
        return task, f"https://github.com/{owner}/{repo}/settings/pages", "", "", f"게시 {repo}"
    if action == "issue":
        _, owner, repo = project(body.get("name"))
        title = (body.get("title") or "").strip()[:250]
        if not title:
            raise UserError("이슈 제목을 써 주세요.")
        assignees = [check_user(a) for a in (body.get("assignees") or []) if a]
        text = f"제목: {title}\n\n내용:\n{(body.get('body') or '')[:5000]}"
        task = (f"- `{owner}/{repo}` 에 새 이슈를 만든다. 제목 · 내용은 아래 사용자 입력 그대로."
                + (f" 맡을 사람(Assignees): `{'`, `'.join(assignees)}`." if assignees else "")
                + "\n- 「Submit new issue」를 누르고, 만들어진 이슈 주소를 결과 주소로 남긴다.")
        return task, f"https://github.com/{owner}/{repo}/issues/new", text, "", f"이슈 {repo}"
    raise UserError("브라우저 에이전트에게 맡길 수 없는 일이에요.")


FENCE = "`" * 3


def agent(body):
    action = body.get("action")
    try:
        user, _ = me()
    except GitHubError:
        user = None
    login = (user or {}).get("login")
    task, url, user_text, after, title = browser_task(action, body, login)
    job_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
    reason = (body.get("reason") or "토큰 없음 또는 권한 없음").replace("\n", " ")[:200]
    prompt = pick_browser(PROMPT_FILE.read_text(encoding="utf-8"))
    values = {"JOB_ID": job_id, "LOGIN": login or "(모름 — 브라우저에 로그인된 계정)", "REASON": reason,
              "TASK": task, "URL": url, "USER_TEXT": (user_text or "(없음)").replace(FENCE, "'" * 3),
              "AFTER": after, "BROWSER": BROWSER_LABEL}
    prompt = re.sub(r"\{\{(\w+)\}\}", lambda m: values.get(m.group(1), m.group(0)), prompt)
    job = {"id": job_id, "action": action, "title": title, "browser": BROWSER_LABEL, "status": "queued",
           "created": datetime.now().isoformat(timespec="seconds"), "start_url": url}
    if DRY_RUN:
        return {"ok": True, "dry_run": True, "would": f"{BROWSER_LABEL} 에이전트에게: {title}", "prompt": prompt}
    with _jobs_lock:
        out = run_paseo(["run", "--no-wait", "--json", "--provider", PROVIDER, *(["--mode", MODE] if MODE else []),
                         "--title", f"gitcontrol · {title}", "--label", "app=gitcontrol", "--label", f"job={job_id}",
                         "--cwd", str(ROOT), prompt], timeout=90)
        info = json.loads(out[out.find("{"):]) if "{" in out else {}
        job["agent_id"] = info.get("agentId") or info.get("id") or ""
        jobs = read_jobs()
        jobs.append(job)
        write_jobs(jobs[-100:])
    return {"ok": True, "message": f"{BROWSER_LABEL} 에이전트에게 맡겼어요 — 「브라우저 작업」에서 진행을 볼 수 있어요.",
            "job": job}


_agent_cache = {"t": 0.0, "data": {}}


def jobs_view():
    if time.time() - _agent_cache["t"] > 5 and paseo_cmd(quiet=True):
        data = {}
        try:
            for a in json.loads(run_paseo(["ls", "-a", "--json", "--label", "app=gitcontrol"], timeout=20) or "[]"):
                data[a.get("id")] = a.get("status")
                data[a.get("shortId", "")] = a.get("status")
        except (UserError, ValueError, subprocess.SubprocessError):
            pass
        _agent_cache.update(t=time.time(), data=data)
    jobs = read_jobs()
    for j in jobs:
        st = _agent_cache["data"].get(j.get("agent_id"))
        j["agent_status"] = st or "unknown"
        if j["status"] in ("queued", "running") and st and st not in ("running", "initializing"):
            j["stale"] = True  # 에이전트는 끝났는데 결과를 안 남김
    return {"ok": True, "browser": BROWSER_LABEL, "jobs": sorted(jobs, key=lambda j: j["created"], reverse=True)[:20]}


POSTS = {"/api/create": create, "/api/clone": clone, "/api/invite": invite, "/api/uninvite": uninvite,
         "/api/remove": remove, "/api/push": push, "/api/publish": publish, "/api/issue": issue,
         "/api/agent": agent}


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, fmt, *args):
        if "/api/" in (args[0] if args else ""):
            sys.stderr.write("  " + fmt % args + "\n")

    def send_json(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def run(self, fn, *args):
        try:
            self.send_json(fn(*args))
        except UserError as e:
            self.send_json({"ok": False, "error": e.message, **e.extra}, e.status)
        except GitHubError as e:
            self.send_json({"ok": False, "error": e.message}, 502)
        except Exception as e:  # noqa: BLE001 — 화면에 이유를 보여 준다
            self.send_json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 500)

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/api/status":
            return self.run(status)
        if url.path == "/api/projects":
            return self.run(projects)
        if url.path == "/api/jobs":
            return self.run(jobs_view)
        if url.path == "/api/project":
            return self.run(project_detail, q.get("name"))
        if url.path.startswith("/api/"):
            return self.send_json({"ok": False, "error": "없는 주소"}, 404)
        return super().do_GET()

    def do_POST(self):
        url = urlparse(self.path)
        fn = POSTS.get(url.path)
        if not fn:
            return self.send_json({"ok": False, "error": "없는 주소"}, 404)
        # 다른 사이트의 몰래 요청 막기: 직접 만든 머리글은 브라우저가 다른 출처에서 그냥 보내지 못한다
        if self.headers.get("X-Gitcontrol") != "1":
            return self.send_json({"ok": False, "error": "이 사이트 화면에서만 부를 수 있어요."}, 403)
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 1_000_000)
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send_json({"ok": False, "error": "JSON이 아니에요."}, 400)
        return self.run(fn, body)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    port = int(args[0]) if args else PORT
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"gitcontrol: {url}  (프로젝트 폴더: {PROJECTS_DIR}{' · 시험 모드' if DRY_RUN else ''})")
    if "--no-browser" not in sys.argv and not os.environ.get("GITCONTROL_NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
