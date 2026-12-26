// gitcontrol 화면
const $ = (s) => document.querySelector(s);
let current = null;   // 지금 연 프로젝트 이름
let allProjects = [];
let lastBody = null;  // 마지막 POST 값 — 브라우저 에이전트에게 같은 일을 맡길 때 쓴다

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Gitcontrol": "1" },
    body: JSON.stringify(body),
  };
  if (body !== undefined && path !== "/api/agent") lastBody = body;
  const r = await fetch(path, opt);
  let data;
  try { data = await r.json(); } catch { data = { ok: false, error: `응답을 읽지 못했어요 (${r.status})` }; }
  return data;
}

let toastTimer;
function toast(html, bad = false, keep = false) {
  const t = $("#toast");
  t.innerHTML = html;
  t.className = "toast" + (bad ? " bad" : "");
  clearTimeout(toastTimer);
  if (!keep) toastTimer = setTimeout(() => t.classList.add("hidden"), 6000);
}

// 결과 보여 주기 — API가 안 되면 브라우저의 GitHub 화면을 여는 버튼을 준다
function show(res) {
  if (res.dry_run) {
    const w = Array.isArray(res.would) ? res.would.join("<br>") : esc(res.would);
    toast(`시험 모드 — 실제로 하지 않았어요.<br>${w}`);
    return true;
  }
  if (res.fallback_url) {
    const agentBtn = res.agent_action ? ` <button id="fb-agent">${esc(res.agent_browser)} 에이전트에게 맡기기</button>` : "";
    toast(`${esc(res.error)}<br>${esc(res.hint)}<br><button id="fb">GitHub 화면 열기</button>${agentBtn}`, true, true);
    $("#fb").onclick = () => { window.open(res.fallback_url, "_blank", "noopener"); $("#toast").classList.add("hidden"); };
    if (res.agent_action) {
      const body = { ...lastBody, action: res.agent_action, reason: res.error };
      $("#fb-agent").onclick = async () => { $("#fb-agent").disabled = true; if (show(await api("/api/agent", body))) loadJobs(); };
    }
    return false;
  }
  if (!res.ok) {
    toast((res.payment ? "💳 결제가 필요한 일이라 멈췄어요.<br>" : "") + esc(res.error), true, !!res.payment);
    return false;
  }
  let msg = esc(res.message || "됐어요.");
  if (res.url) msg += `<br><a href="${esc(res.url)}" target="_blank" rel="noopener">${esc(res.url)}</a>`;
  if (res.html_url) msg += `<br><a href="${esc(res.html_url)}" target="_blank" rel="noopener">${esc(res.html_url)}</a>`;
  if (res.path) msg += `<br>폴더: <code>${esc(res.path)}</code>`;
  toast(msg);
  return true;
}

async function busy(form, fn) {
  const btns = form.querySelectorAll("button");
  btns.forEach((b) => (b.disabled = true));
  try { return await fn(); } finally { btns.forEach((b) => (b.disabled = false)); }
}

// ---------- 상태 · 목록 ----------
async function loadStatus() {
  const s = await api("/api/status");
  $("#pdir").textContent = s.projects_dir || "?";
  $("#dry").classList.toggle("hidden", !s.dry_run);
  $("#agent-note").textContent = s.paseo ? `API가 안 되면 ${s.agent_browser} 에이전트에게 맡길 수 있어요.` : "Paseo가 없어 브라우저 에이전트는 못 써요 — GitHub 화면 열기만 돼요.";
  if (s.login) {
    $("#who").innerHTML = `${s.avatar ? `<img src="${esc(s.avatar)}" alt="">` : ""}<span>${esc(s.login)}</span>
      <small style="color:#8c959f">${esc(s.token_source)}${s.plan ? " · " + esc(s.plan) : ""}</small>`;
  } else {
    $("#who").innerHTML = `<span style="color:#ffb3b3">GitHub 로그인 안 됨</span>
      <small style="color:#8c959f">${esc(s.login_error || "gh auth login 또는 .env의 GITHUB_TOKEN")} — 브라우저 방식으로 돌아가요</small>`;
  }
}

async function loadProjects() {
  const res = await api("/api/projects");
  allProjects = res.projects || [];
  renderProjects();
}

function renderProjects() {
  const q = $("#filter").value.trim().toLowerCase();
  const items = allProjects.filter((p) => !q || p.name.toLowerCase().includes(q));
  $("#projects").innerHTML = items.length ? items.map((p) => `
    <li data-name="${esc(p.name)}" class="${p.name === current ? "on" : ""}">
      <span>${esc(p.name)}</span><span class="owner">${esc(p.owner)}/${esc(p.repo)}${p.mine ? "" : " · 남의 것"}</span>
    </li>`).join("") : `<li class="hint">GitHub에 연결된 프로젝트 폴더가 없어요.</li>`;
}

$("#filter").addEventListener("input", renderProjects);
$("#projects").addEventListener("click", (e) => {
  const li = e.target.closest("li[data-name]");
  if (li) openProject(li.dataset.name);
});

// ---------- 대표 기능 버튼 ----------
const FEATURES = [
  ["📄", "코드", "", "파일 보기"],
  ["✏️", "웹에서 고치기", "github.dev", "설치 없이 편집"],
  ["🐞", "이슈", "/issues", "할 일 · 버그"],
  ["🔀", "풀 리퀘스트", "/pulls", "고친 것 합치기"],
  ["💬", "토론", "/discussions", "자유 대화"],
  ["🗂️", "프로젝트 보드", "/projects", "칸반"],
  ["⚙️", "액션", "/actions", "자동 실행"],
  ["📚", "위키", "/wiki", "문서"],
  ["🏷️", "릴리스", "/releases", "배포판"],
  ["🕘", "커밋 기록", "/commits", "누가 무엇을"],
  ["📈", "기여자", "/graphs/contributors", "누가 얼마나"],
  ["👥", "협업자 설정", "/settings/access", "권한 관리"],
  ["🌐", "Pages 설정", "/settings/pages", "홈페이지"],
];

function renderFeatures(d) {
  const base = d.html_url;
  const off = { "/wiki": d.info && !d.info.has_wiki, "/discussions": d.info && !d.info.has_discussions, "/issues": d.info && !d.info.has_issues };
  $("#features").innerHTML = FEATURES.map(([ico, label, path, sub]) => {
    const href = path === "github.dev" ? `https://github.dev/${d.owner}/${d.repo}` : base + path;
    const note = off[path] ? "꺼져 있음 — 설정에서 켜기" : sub;
    return `<a class="feature" href="${esc(href)}" target="_blank" rel="noopener"><span class="ico">${ico}</span>${esc(label)}<small>${esc(note)}</small></a>`;
  }).join("");
}

// ---------- 프로젝트 자세히 ----------
async function openProject(name) {
  current = name;
  renderProjects();
  $("#detail").classList.remove("hidden");
  $("#d-title").textContent = name;
  $("#d-desc").textContent = "불러오는 중…";
  $("#d-local").textContent = "";
  const d = await api("/api/project?name=" + encodeURIComponent(name));
  if (current !== name) return;
  if (!d.ok) { $("#d-desc").textContent = d.error; return; }
  $("#d-title").textContent = `${d.owner}/${d.repo}`;
  $("#d-link").href = d.html_url;
  $("#d-desc").textContent = d.api_error ? `GitHub에서 못 읽었어요: ${d.api_error}`
    : `${d.info.private ? "🔒 비공개" : "🌍 공개"} · ${d.info.description || "설명 없음"}${d.can_admin ? "" : " · (관리 권한 없음 — 초대 · 게시는 주인만)"}`;
  $("#d-local").innerHTML = d.local
    ? `이 컴퓨터: <code>${esc(d.local.path)}</code> · ${esc(d.local.branch)} · 안 올린 변경 ${d.local.changes}개${d.local.ahead ? ` · push 안 한 커밋 ${d.local.ahead}개` : ""}`
    : `이 컴퓨터에는 아직 없어요. <button class="small ghost" id="do-clone">내려받기</button>`;
  if (!d.local) $("#do-clone").onclick = async () => { if (show(await api("/api/clone", { name: d.repo, owner: d.owner }))) refresh(); };
  renderFeatures(d);
  renderPeople(d);
  renderPages(d);
  const opts = (d.collaborators || []).map((c) => `<option value="${esc(c.login)}">${esc(c.login)}</option>`).join("");
  $("#issue-form [name=assignee]").innerHTML = `<option value="">맡을 사람 (없음)</option>` + opts;
  const li = (x) => `<li><a href="${esc(x.url)}" target="_blank" rel="noopener">#${x.number} ${esc(x.title)}</a> <span class="hint">${esc(x.user)}</span></li>`;
  $("#issues").innerHTML = (d.issues || []).map(li).join("") || `<li class="hint">없음</li>`;
  $("#pulls").innerHTML = (d.pulls || []).map(li).join("") || `<li class="hint">없음</li>`;
}

function renderPeople(d) {
  const people = (d.collaborators || []).map((c) => `
    <li><img src="${esc(c.avatar)}" alt=""><a href="https://github.com/${esc(c.login)}" target="_blank" rel="noopener">${esc(c.login)}</a>
      <span class="tag">${esc(c.role || "")}</span>
      ${d.can_admin && c.login.toLowerCase() !== d.owner.toLowerCase() ? `<button class="small ghost" data-remove="${esc(c.login)}">빼기</button>` : ""}</li>`);
  const waits = (d.invitations || []).map((i) => `
    <li><span>${esc(i.login)}</span><span class="tag wait">수락 기다림 · ${esc(i.permission)}</span>
      <button class="small ghost" data-cancel="${i.id}">초대 취소</button></li>`);
  $("#people").innerHTML = [...people, ...waits].join("") || `<li class="hint">${esc(d.collaborators_error || "아직 나만 있어요.")}</li>`;
}

$("#people").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.remove && !confirm(`${b.dataset.remove} 을(를) 협업자에서 뺄까요?`)) return;
  b.disabled = true;
  const res = b.dataset.cancel
    ? await api("/api/uninvite", { name: current, invitation_id: Number(b.dataset.cancel) })
    : await api("/api/remove", { name: current, username: b.dataset.remove });
  if (show(res)) openProject(current);
  b.disabled = false;
});

function renderPages(d) {
  const p = d.pages;
  if (p && p.url) {
    $("#pages").innerHTML = `🌐 게시됨: <a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a> <span class="hint">${esc(p.status || "")}</span>`;
    return;
  }
  const priv = d.info && d.info.private;
  $("#pages").innerHTML = `<p class="hint">${priv ? "비공개 저장소는 GitHub 유료 플랜에서만 게시돼요." : "저장소의 index.html(없으면 README)이 홈페이지가 돼요. 무료."}</p>
    <form id="publish-form" class="inline">
      <select name="path"><option value="/">맨 위 폴더</option><option value="/docs">docs 폴더</option></select>
      <button type="submit" ${!d.can_admin ? "disabled" : ""}>홈페이지에 게시</button>
    </form>`;
  $("#publish-form").addEventListener("submit", (e) => {
    e.preventDefault();
    busy(e.target, async () => {
      if (show(await api("/api/publish", { name: current, path: e.target.path.value }))) openProject(current);
    });
  });
}

// ---------- 폼 ----------
$("#create-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  busy(f, async () => {
    toast("만드는 중…", false, true);
    const res = await api("/api/create", { name: f.name.value.trim(), description: f.description.value, private: f.private.checked });
    if (show(res) && !res.dry_run) { f.reset(); await loadProjects(); openProject(res.name); }
  });
});

$("#invite-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  busy(f, async () => {
    const res = await api("/api/invite", { name: current, username: f.username.value, permission: f.permission.value });
    if (show(res) && !res.dry_run) { f.username.value = ""; openProject(current); }
  });
});

$("#push-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  busy(f, async () => {
    if (show(await api("/api/push", { name: current, message: f.message.value }))) { f.message.value = ""; openProject(current); }
  });
});

$("#issue-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target;
  busy(f, async () => {
    const a = f.assignee.value;
    const res = await api("/api/issue", { name: current, title: f.title.value, body: f.body.value, assignees: a ? [a] : [] });
    if (show(res) && !res.dry_run) { f.reset(); openProject(current); }
  });
});

// ---------- 브라우저 작업 (API 대신 에이전트) ----------
const JOB_STATE = { queued: "기다림", running: "하는 중", done: "끝남", failed: "안 됨" };
async function loadJobs() {
  const res = await api("/api/jobs");
  const jobs = res.jobs || [];
  $("#jobs-card").classList.toggle("hidden", !jobs.length);
  $("#jobs").innerHTML = jobs.map((j) => `
    <li><b>${esc(JOB_STATE[j.status] || j.status)}${j.stale ? " (에이전트 멈춤)" : ""}</b> ${esc(j.title)}
      <span class="hint">${esc(j.browser)} · ${esc(j.created.replace("T", " "))}</span>
      ${j.url ? `<a href="${esc(j.url)}" target="_blank" rel="noopener">결과 ↗</a>` : ""}
      ${(j.log || []).length ? `<div class="hint">${esc(j.log[j.log.length - 1])}</div>` : ""}</li>`).join("");
  if (jobs.some((j) => j.status === "queued" || j.status === "running")) setTimeout(loadJobs, 8000);
}

function refresh() { loadProjects(); if (current) openProject(current); }

loadStatus();
loadProjects();
loadJobs();
