/* 一站式校园服务智能体 · 前端（原生 JS，无构建步骤） */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));

/* 每次打开页面都新建会话：保证开场演示固定，不受上一次对话状态影响 */
const SID = (() => {
  const v = "web-" + Math.random().toString(36).slice(2, 10);
  try { localStorage.setItem("campus_sid", v); } catch (e) {}
  return v;
})();

const esc = (s) => String(s == null ? "" : s)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
  .replace(/"/g, "&quot;").replace(/'/g, "&#39;");

const api = async (path, body) => {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  if (!r.ok) throw new Error(await r.text());
  return r.json();
};

/* ---------------- 视图切换 */
const views = ["chat", "workbench", "dashboard", "kb"];
function show(name) {
  views.forEach((v) => {
    $("#view-" + v).classList.toggle("on", v === name);
    $(`.tab[data-view="${v}"]`).classList.toggle("on", v === name);
  });
  $("#composer").style.display = name === "chat" ? "" : "none";
  if (name === "workbench") loadTickets();
  if (name === "dashboard") loadStats();
  if (name === "kb") loadKB();
  window.scrollTo({ top: 0, behavior: "smooth" });
}
$("#tabs").addEventListener("click", (e) => {
  const b = e.target.closest(".tab");
  if (b) show(b.dataset.view);
});

/* ---------------- 对话渲染 */
const COLOR_TEXT = { green: "绿档 · 直接回答", yellow: "黄档 · 追问补全", red: "红档 · 转人工", tool: "工具调用 · 已核验身份" };

function bubbleUser(text) {
  const d = document.createElement("div");
  d.className = "msg me";
  d.innerHTML = `<div class="bubble">${esc(text)}</div>`;
  $("#messages").appendChild(d);
  scrollBottom();
}

function scrollBottom() {
  window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
}

function renderReply(res, text) {
  const r = res.reply, d = res.debug;
  const dEl = document.createElement("div");
  dEl.className = "msg bot";

  let inner = `<div class="bubble">`;
  inner += `<span class="tag ${r.type === "tool" ? "green" : r.type}">${COLOR_TEXT[r.type]} · 置信度 ${(d.confidence * 100).toFixed(0)}%</span>`;

  if (r.type === "green") {
    inner += `<div class="answer-title">${esc(r.title)}</div>`;
    inner += `<div class="section-label">结论</div><div class="conclusion">${esc(r.conclusion)}</div>`;
    inner += `<div class="section-label">办理入口</div><div class="entry-line">${esc(r.entry)}</div>`;
    if (r.need && r.need.length) {
      inner += `<div class="section-label">还需要什么</div><ul class="need-list">` +
        r.need.map((n) => `<li>${esc(n)}</li>`).join("") + `</ul>`;
    }
    if (r.fee_hint) inner += `<div class="fee-hint">💰 ${esc(r.fee_hint)}</div>`;
    if (r.guide && r.guide.pitfalls && r.guide.pitfalls.length) {
      inner += `<div class="section-label">易错提醒</div><ul class="need-list">` +
        r.guide.pitfalls.map((n) => `<li>${esc(n)}</li>`).join("") + `</ul>`;
    }
    inner += `<div class="meta-row">
      <span>📄 来源：${esc(r.source)}</span>
      <span>🏛 责任部门：${esc(r.department)}</span>
      ${r.hotline ? `<span>☎ ${esc(r.hotline)}</span>` : ""}
      ${r.location ? `<span>📍 ${esc(r.location)}</span>` : ""}
    </div>`;
    inner += `<div class="foot">${esc(r.footer)}</div>`;
    inner += `<div class="actions">
      <button data-fb="up" data-turn="${res.turn_id}">👍 有用</button>
      <button data-fb="down" data-turn="${res.turn_id}" class="danger">👎 不对</button>
      <button data-human="1" class="danger">转人工</button>
    </div>`;
  } else if (r.type === "yellow") {
    inner += `<div>${esc(r.text)}</div>`;
    inner += `<div class="chips">` +
      (r.options || []).map((o) => `<button data-opt="${esc(o.label)}">${esc(o.label)}</button>`).join("") +
      `</div>`;
    inner += `<div class="foot">${esc(r.footer)}</div>`;
  } else if (r.type === "tool") {
    inner += `<div class="answer-title">${esc(r.title)}</div>`;
    inner += `<table class="data" style="margin-top:4px">` +
      (r.rows || []).map(([k, v]) => `<tr><td style="width:96px;color:var(--ink-3)">${esc(k)}</td><td>${esc(v)}</td></tr>`).join("") +
      `</table>`;
    inner += `<div class="foot">${esc(r.note)}<br>${esc(r.footer)}</div>`;
  } else {
    inner += `<div>${esc(r.text)}</div>`;
    const t = r.ticket || {};
    const s = t.summary || {};
    inner += `<div class="ticket">
      <div class="tk-head"><span>工单 ${esc(t.id)}</span><span>${esc(t.priority)} · ${esc(t.status)}</span></div>
      <div class="summary-grid">
        <div class="k">学生诉求</div><div class="v">${esc(s["学生诉求"] || t.question)}</div>
        <div class="k">已确认信息</div><div class="v">${esc(s["已确认信息"])}</div>
        <div class="k">已尝试回答</div><div class="v">${esc(s["已尝试回答"])}</div>
        <div class="k">建议转交</div><div class="v">${esc(s["建议转交部门"])}</div>
      </div>
    </div>`;
    inner += `<div class="foot">${esc(r.footer)}　触发原因：${esc(r.reason)}</div>`;
  }

  inner += `<details class="debug"><summary>判断依据（评委可展开）</summary>
    <table>
      <tr><td>识别意图</td><td>${esc(d.intent)}</td></tr>
      <tr><td>Top1 相似度</td><td>${d.sim1}　Top2：${d.sim2}　间距：${d.margin}</td></tr>
      <tr><td>路由原因</td><td>${esc(d.route_reason || "-")}</td></tr>
      <tr><td>候选条目</td><td>${(d.top3 || []).map((t) => `${esc(t.id)} ${t.sim}`).join("　")}</td></tr>
      <tr><td>引擎耗时</td><td>${d.latency_ms} ms（本地检索+抽取生成，不含大模型推理）</td></tr>
      <tr><td>分档规则</td><td>${esc(d.policy.green)}</td></tr>
    </table></details>`;

  inner += `</div>`;
  dEl.innerHTML = inner;
  $("#messages").appendChild(dEl);
  scrollBottom();
}

async function send(text) {
  text = (text || $("#input").value).trim();
  if (!text) return;
  $("#input").value = "";
  bubbleUser(text);
  $("#send").disabled = true;
  try {
    const res = await api("/api/chat", { session_id: SID, text });
    renderReply(res, text);
  } catch (e) {
    const d = document.createElement("div");
    d.className = "msg bot";
    d.innerHTML = `<div class="bubble" style="color:#dc2626">服务未响应：${esc(e.message)}</div>`;
    $("#messages").appendChild(d);
  } finally {
    $("#send").disabled = false;
    $("#input").focus();
  }
}

$("#send").addEventListener("click", () => send());
$("#input").addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
$("#quick").addEventListener("click", (e) => { if (e.target.tagName === "BUTTON") send(e.target.textContent); });

document.addEventListener("click", async (e) => {
  const opt = e.target.closest("[data-opt]");
  if (opt) return send(opt.dataset.opt);

  const human = e.target.closest("[data-human]");
  if (human) return send("转人工");

  const fb = e.target.closest("[data-fb]");
  if (fb) {
    await api("/api/feedback", { turn_id: fb.dataset.turn, rating: fb.dataset.fb });
    fb.textContent = fb.dataset.fb === "up" ? "👍 已记录" : "👎 已记录";
    fb.disabled = true;
    if (fb.dataset.fb === "down") send("不对");
    return;
  }
});

/* ---------------- 工作台 */
async function loadTickets() {
  const box = $("#tickets");
  const data = await api("/api/tickets");
  const list = data.tickets || [];
  $("#tkCount").textContent = `共 ${list.length} 张`;
  if (!list.length) {
    box.className = "empty";
    box.textContent = "暂无工单。去「对话」里问一个需要人工的问题试试。";
    return;
  }
  box.className = "";
  box.innerHTML = list.map((t) => {
    const s = t.summary || {};
    const cls = t.priority === "P1" ? "P1" : "P2";
    return `<div class="ticket-item ${cls}">
      <div class="row1">
        <span><b>${esc(t.id)}</b> · ${esc(t.priority)} · ${esc(t.department)}</span>
        <span class="badge ${t.status === "已回复" ? "done" : "wait"}">${esc(t.status)}</span>
      </div>
      <div class="q">${esc(t.question)}</div>
      <div class="summary-grid">
        <div class="k">已确认</div><div class="v">${esc(s["已确认信息"])}</div>
        <div class="k">已尝试</div><div class="v">${esc(s["已尝试回答"])}</div>
        <div class="k">建议转交</div><div class="v">${esc(s["建议转交部门"])}</div>
      </div>
      <div class="tiny" style="margin-top:6px">创建：${esc(t.created_at)}　接单人：${esc(t.claimed_by || "—")}${t.reply ? "　回复：" + esc(t.reply) : ""}</div>
      <div class="actions">
        ${t.status === "待接单" ? `<button data-claim="${esc(t.id)}">接单</button>` : ""}
        ${t.status !== "已回复" ? `<button data-reply="${esc(t.id)}">回复并结单</button>` : ""}
      </div>
    </div>`;
  }).join("");
}

document.addEventListener("click", async (e) => {
  const c = e.target.closest("[data-claim]");
  if (c) { await api("/api/tickets/claim", { id: c.dataset.claim, by: "值班客服" }); loadTickets(); return; }
  const r = e.target.closest("[data-reply]");
  if (r) {
    const txt = prompt("请输入回复内容（会记入工单）", "已处理，请查看短信通知。");
    if (txt) { await api("/api/tickets/reply", { id: r.dataset.reply, text: txt }); loadTickets(); }
  }
});
$("#refreshTickets").addEventListener("click", loadTickets);

/* ---------------- 看板 */
async function loadStats() {
  const s = await api("/api/stats");
  const total = s.total_turns || 0;
  $("#kpis").innerHTML = [
    { n: total, l: "总会话轮次", cls: "" },
    { n: (s.auto_solve_rate * 100).toFixed(0) + "%", l: "自动解决率（绿档）", cls: "green" },
    { n: (s.human_rate * 100).toFixed(0) + "%", l: "转人工率（红档）", cls: "red" },
    { n: s.avg_latency_ms + "ms", l: "平均引擎耗时", cls: "" },
  ].map((k) => `<div class="kpi ${k.cls}"><div class="n">${k.n}</div><div class="l">${k.l}</div></div>`).join("");

  const c = s.colors || {};
  const maxv = Math.max(1, c.green || 0, c.yellow || 0, c.red || 0);
  $("#colorBars").innerHTML = [
    ["green", "绿档", c.green || 0], ["yellow", "黄档", c.yellow || 0], ["red", "红档", c.red || 0],
  ].map(([k, name, v]) => `
    <div class="bar-row"><span class="name">${name}</span>
      <span class="bar ${k}"><i style="width:${(v / maxv) * 100}%"></i></span>
      <span class="val">${v} 次</span></div>`).join("");

  const g = s.gaps || [];
  $("#gaps").className = g.length ? "" : "empty";
  $("#gaps").innerHTML = g.length
    ? `<table class="data"><tr><th>学生问题</th><th class="num">出现</th></tr>` +
      g.map((x) => `<tr><td>${esc(x.question)}</td><td class="num">${x.count}</td></tr>`).join("") + `</table>`
    : "暂无未命中问题。";

  try {
    const rep = await api("/api/report");
    const rows = Object.entries(rep.splits || {}).map(([name, m]) => `
      <tr><td>${name === "dev" ? "开发集（调阈值）" : "留出集（只测一次）"}</td>
      <td class="num">${(m.intent_acc * 100).toFixed(1)}%</td>
      <td class="num">${(m.route_acc * 100).toFixed(1)}%</td>
      <td class="num">${(m.auto_solve * 100).toFixed(1)}%</td>
      <td class="num">${m.green_precision == null ? "—" : (m.green_precision * 100).toFixed(1) + "%"}</td>
      <td class="num">${m.latency_ms_p95}ms</td></tr>`).join("");
    $("#reportBox").className = "";
    $("#reportBox").innerHTML = `<table class="data">
      <tr><th>数据切分</th><th class="num">意图准确率</th><th class="num">分档准确率</th>
      <th class="num">自动解决</th><th class="num">绿档准确率</th><th class="num">P95 耗时</th></tr>${rows}</table>
      <p class="tiny" style="margin:8px 0 0">生成时间：${esc(rep.generated_at)}　引擎：${esc(rep.engine)}</p>`;
  } catch (e) {
    $("#reportBox").textContent = "尚未生成评测报告，请先运行 python tools/run_eval.py";
  }
}

/* ---------------- 知识库 */
let KB_CACHE = null;
async function loadKB() {
  if (!KB_CACHE) {
    const [kb, gd] = await Promise.all([api("/api/kb"), api("/api/guides")]);
    KB_CACHE = { kb, gd };
    $("#kbCount").textContent = `${kb.entries.length} 条 · 8 类意图`;
    $("#guideList").innerHTML = gd.guides.map((g) => `
      <div class="kb-item">
        <div class="q"><span class="pill">${esc(g.id)}</span>${esc(g.title)}</div>
        <div class="a">${esc(g.summary)}</div>
        <div class="tiny">负责部门：${esc(g.department)}　时限：${esc(g.duration)}</div>
      </div>`).join("");
  }
  renderKB();
}

function renderKB() {
  if (!KB_CACHE) return;
  const kw = ($("#kbSearch").value || "").trim();
  const list = KB_CACHE.kb.entries.filter((e) => !kw ||
    [e.question, e.conclusion, e.entry, ...(e.similar || [])].join(" ").includes(kw));
  $("#kbList").innerHTML = list.length ? list.map((e) => `
    <div class="kb-item">
      <div class="q">
        <span class="pill">${esc(e.intent)}</span>
        ${e.must_human ? `<span class="pill human">必须人工</span>` : ""}
        ${esc(e.question)}
      </div>
      <div class="a">${esc(e.conclusion)}</div>
      <div class="tiny">${esc(e.id)}　来源：${esc(e.source)}　部门：${esc(e.department)}</div>
    </div>`).join("") : `<div class="empty">没有匹配的条目</div>`;
}

/* ---------------- 启动 */
/* ---------------- 启动：空白开场，只填引擎信息，不预先发问
   （演示时自己输入第一句，画面更自然） */
(async function boot() {
  try { $("#messages").innerHTML = ""; } catch (e) {}
  try {
    const h = await api("/api/health");
    $("#engineTag").textContent =
      (h.engine === "offline" ? "检索增强引擎" : "LLM 模式") + " · " + h.kb + " 条知识";
  } catch (e) {
    $("#messages").innerHTML = '<div class="empty">后端未启动：请先运行 python -m app.server</div>';
  }
})();
$("#kbSearch").addEventListener("input", renderKB);


/* ---------------- 录屏字幕条：/?cap=1 打开，→ 或点击「下一句」逐条翻
   目的：把解说词直接烧进录屏画面，录完不用再剪辑加字幕。 */
(function () {
  const q = new URLSearchParams(location.search);
  if (q.get("cap") !== "1") return;
  const list = window.CAPTIONS || [];
  if (!list.length) return;

  let i = Math.max(0, Math.min(list.length - 1, (parseInt(q.get("n") || "1", 10) || 1) - 1));

  const bar = document.createElement("div");
  bar.id = "capbar";
  bar.innerHTML = '<div class="inner"><span class="idx"></span>'
    + '<span class="txt"></span>'
    + '<button class="next" type="button">下一句 →</button></div>';
  document.body.appendChild(bar);
  bar.classList.add("on");

  const idx = bar.querySelector(".idx");
  const txt = bar.querySelector(".txt");
  const btn = bar.querySelector(".next");

  function paint() {
    idx.textContent = (i + 1) + "/" + list.length;
    txt.textContent = list[i];
  }
  function next(step) {
    const n = i + step;
    if (n < 0 || n >= list.length) return;
    i = n;
    paint();
  }

  btn.addEventListener("click", () => next(1));
  document.addEventListener("keydown", (e) => {
    if (["ArrowRight", "]", "PageDown"].includes(e.key)) { e.preventDefault(); next(1); }
    else if (["ArrowLeft", "[", "PageUp"].includes(e.key)) { e.preventDefault(); next(-1); }
    else if (e.key === "Escape") { bar.classList.toggle("on"); }
  });

  paint();
})();


