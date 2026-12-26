"""GitHub REST API 얇은 포장 (표준 라이브러리만).

토큰은 코드 · 저장소에 넣지 않는다. 찾는 순서:
  1) 환경변수 GITHUB_TOKEN / GH_TOKEN
  2) 이 폴더의 .env (GITHUB_TOKEN=...) — .gitignore에 있다
  3) `gh auth token` (GitHub CLI에 로그인돼 있으면 그 토큰)
"""
import json
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com"
ROOT = Path(__file__).resolve().parent
_token_cache = {"t": 0.0, "token": "", "source": ""}


class GitHubError(Exception):
    def __init__(self, status, message, data=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.data = data or {}


def _env_file_token():
    env = ROOT / ".env"
    if not env.is_file():
        return ""
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        key, _, value = line.partition("=")
        if key.strip() in ("GITHUB_TOKEN", "GH_TOKEN") and value.strip():
            return value.strip().strip('"').strip("'")
    return ""


def get_token():
    """(토큰, 어디서 왔는지). 5분 동안 기억한다 — gh 토큰은 gh가 알아서 새로 고친다."""
    if time.time() - _token_cache["t"] < 300 and _token_cache["token"]:
        return _token_cache["token"], _token_cache["source"]
    token, source = "", ""
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(name):
            token, source = os.environ[name].strip(), f"환경변수 {name}"
            break
    if not token:
        token = _env_file_token()
        source = ".env" if token else ""
    if not token and shutil.which("gh"):
        try:
            r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15)
            if r.returncode == 0 and r.stdout.strip():
                token, source = r.stdout.strip(), "GitHub CLI (gh)"
        except (OSError, subprocess.SubprocessError):
            pass
    _token_cache.update(t=time.time(), token=token, source=source)
    return token, source


def forget_token():
    _token_cache.update(t=0.0, token="", source="")


def request(method, path, body=None, ok=(200, 201, 202, 204)):
    token, _ = get_token()
    if not token:
        raise GitHubError(401, "GitHub 토큰이 없어요 — `gh auth login` 하거나 .env에 GITHUB_TOKEN을 넣어 주세요.")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "gitcontrol-local")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
            status = resp.status
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            payload = {}
        msg = payload.get("message") or str(e)
        errors = payload.get("errors")
        if errors:
            msg += " — " + "; ".join(str(x.get("message", x)) if isinstance(x, dict) else str(x) for x in errors)
        if e.code == 401:
            forget_token()
        raise GitHubError(e.code, msg, payload)
    except urllib.error.URLError as e:
        raise GitHubError(0, f"GitHub에 연결하지 못했어요: {e.reason}")
    if status not in ok:
        raise GitHubError(status, f"예상하지 못한 응답 {status}")
    return json.loads(raw) if raw else {}


# ---- 자주 쓰는 호출 ----
def me():
    return request("GET", "/user")


def repo(owner, name):
    return request("GET", f"/repos/{owner}/{name}")


def create_repo(name, description="", private=False, auto_init=True):
    return request("POST", "/user/repos", {
        "name": name, "description": description, "private": private, "auto_init": auto_init,
    })


def collaborators(owner, name):
    return request("GET", f"/repos/{owner}/{name}/collaborators?per_page=100")


def invitations(owner, name):
    return request("GET", f"/repos/{owner}/{name}/invitations?per_page=100")


def invite(owner, name, username, permission="push"):
    # 201 = 초대 보냄, 204 = 이미 협업자
    return request("PUT", f"/repos/{owner}/{name}/collaborators/{username}", {"permission": permission})


def remove_collaborator(owner, name, username):
    return request("DELETE", f"/repos/{owner}/{name}/collaborators/{username}")


def cancel_invitation(owner, name, invitation_id):
    return request("DELETE", f"/repos/{owner}/{name}/invitations/{int(invitation_id)}")


def user_exists(username):
    try:
        request("GET", f"/users/{username}")
        return True
    except GitHubError as e:
        if e.status == 404:
            return False
        raise


def pages(owner, name):
    try:
        return request("GET", f"/repos/{owner}/{name}/pages")
    except GitHubError as e:
        if e.status == 404:
            return None
        raise


def enable_pages(owner, name, branch="main", path="/"):
    return request("POST", f"/repos/{owner}/{name}/pages", {"source": {"branch": branch, "path": path}})


def issues(owner, name):
    return request("GET", f"/repos/{owner}/{name}/issues?state=open&per_page=20")


def pulls(owner, name):
    return request("GET", f"/repos/{owner}/{name}/pulls?state=open&per_page=20")


def create_issue(owner, name, title, body="", assignees=None):
    payload = {"title": title, "body": body}
    if assignees:
        payload["assignees"] = assignees
    return request("POST", f"/repos/{owner}/{name}/issues", payload)
