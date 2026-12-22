// 轨迹只作数据读取，导入的原文、回答和工具参数一律作为文本渲染。
const $ = id => document.getElementById(id);
const tabs = [...document.querySelectorAll("[data-tab]")];
const modes = {full: "完整知禾", minimal: "无控多步", single: "单步检索", replay: "证据重放",
  generic: "通用搜索", tools: "分工检索", path_only: "仅看路径", fixed: "固定片段",
  locked: "锁定单步", parallel: "预先拆解", verification: "草稿核验", snapshot: "快照切换"};
const routes = {multi_step: "多步检索", single_step: "单步检索", no_retrieval: "免检索"};
const stops = {answer: "已作答", stop_with_gap: "仍有缺口", budget_exhausted: "预算耗尽",
  step_limit: "达到轮数上限", gold_evidence: "已注入标准证据", single: "单步结束", fixed: "固定输入结束",
  locked: "锁定单步", parallel: "已完成并发检索", draft: "已检查固定草稿", snapshot: "已检查活动索引"};
const roles = {primary_rule: "主干条款", bridge_fact: "桥接依据", amendment: "修订与补充", conflict_peer: "冲突条款"};
const documents = {
  academic_handbook: "学业手册", dormitory_guide: "宿舍指南", notice_2026_autumn: "秋季补充通知",
  notice_2026_spring: "春季临时通知", wiki_concepts: "通用百科", staff_attendance_rules: "教职工考勤",
  college_elective_rules: "学院选课细则"
};
const sources = {demo: "本地演示", recorded: "预录轨迹", live: "实时模型"};
const byLabel = (mapping, key) => Object.hasOwn(mapping, key) ? mapping[key] : key;
const list = v => Array.isArray(v) ? v : [];
const format = v => Number.isFinite(v) ? v.toLocaleString("zh-CN", {maximumFractionDigits: 2}) : "—";
const duration = v => format(v) + " ms";
const rows = v => list(v).map(x => typeof x === "string" ? x : JSON.stringify(x)).join("、");
let cases = [], traces = [], current = null, busy = false, imported = false, noticeTimer;
let config = {live: false, hybrid: false, settings: {}};

function el(tag, cls = "", text = "") {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.textContent = text;
  return node;
}
function icon(id) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  use.setAttribute("href", "#" + id);
  svg.append(use);
  return svg;
}
function action(text, handler, cls = "") {
  const button = el("button", cls, text);
  button.type = "button";
  button.onclick = handler;
  return button;
}
function note(parent, text, warning = false) {
  parent.append(el("p", warning ? "warning" : "meta", text));
}
function notice(text, keep = false) {
  clearTimeout(noticeTimer);
  $("notice").textContent = text;
  $("notice").hidden = !text;
  if (text && !keep) noticeTimer = setTimeout(() => notice(""), 6500);
}
function switchTab(name) {
  for (const button of tabs) {
    const selected = button.dataset.tab === name;
    button.setAttribute("aria-pressed", String(selected));
    $(button.dataset.tab).hidden = !selected;
  }
}
tabs.forEach(button => button.onclick = () => switchTab(button.dataset.tab));

function focusCard(id) {
  const target = [...$("evidence").children].find(node => node.dataset.ref === id);
  if (!target) return notice("找不到这张卡片，请核对回答中的引用。");
  switchTab("evidence");
  document.querySelectorAll("[data-ref]").forEach(node => node.classList.toggle("chosen", node.dataset.ref === id));
  target.open = true;
  target.scrollIntoView({block: "nearest"});
  target.firstChild.focus({preventScroll: true});
}
function showAnswer(t) {
  $("question").textContent = t.question;
  $("answer").replaceChildren();
  const answer = t.answer.replace(/\[C\d+(?:[ \t]*[,，][ \t]*C\d+)+\]/g,
    group => group.match(/C\d+/g).map(id => "[" + id + "]").join(""));
  for (const line of answer.split(/\n+/)) {
    const p = el("p");
    for (const part of line.split(/(\[C\d+\])/)) {
      if (!/^\[C\d+\]$/.test(part)) { p.append(part); continue; }
      const id = part.slice(1, -1);
      const cite = action(part, () => focusCard(id), "cite");
      cite.dataset.ref = id;
      if (!list(t.cards).some(c => c.card_id === id)) cite.classList.add("warning");
      p.append(cite);
    }
    $("answer").append(p);
  }
  $("sources").replaceChildren();
  if (t.metrics?.uncited?.length) note($("answer"), "有断言缺少有效引用，请查看「生成核验」。", true);
  if (list(t.cards).length) $("sources").append(el("h4", "", "参考依据"));
  for (const card of list(t.cards)) {
    const title = [card.card_id, byLabel(documents, card.doc_id), card.section_id, byLabel(roles, card.role)];
    const link = action("", () => focusCard(card.card_id), "source");
    link.dataset.ref = card.card_id;
    link.title = card.source_ref;
    link.append(icon("sheet"), el("span", "", title.filter(Boolean).join(" · ")), icon("right"));
    $("sources").append(link);
  }
  $("reading").scrollTop = 0;
}
function showCards(t) {
  const panel = $("evidence");
  panel.replaceChildren();
  if (!list(t.cards).length) note(panel, "本次运行没有保留证据卡。可展开检索轨迹查看原始候选。");
  const hits = list(t.steps).flatMap(s => list(s.calls).flatMap(c => list(c.hits)));
  const spans = hits.flatMap(h => [h, ...list(h.prefix_spans).map(span => ({
    ...span, doc_id: h.doc_id, version: h.version
  }))]);
  for (const c of list(t.cards)) {
    const card = el("details", "card");
    card.dataset.ref = c.card_id;
    card.open = panel.childElementCount === 0;
    card.append(el("summary", "", c.card_id + " · " + byLabel(roles, c.role)));
    note(card, c.source_ref || c.doc_id);
    if (c.applicability) card.append(el("div", "", c.applicability));
    // Python 的偏移量以 Unicode 码点计数。优先展示同一次召回中的上下文。
    const hit = spans.find(h => h.doc_id === c.doc_id && h.start <= c.start && h.end >= c.end
                          && (!c.version || !h.version || c.version === h.version));
    const quote = el("div", "quote");
    const chars = Array.from(hit?.text || "");
    const start = c.start - hit?.start, end = c.end - hit?.start;
    const original = c.original || c.excerpt;
    if (hit && chars.slice(start, end).join("") === original) {
      quote.append(chars.slice(0, start).join(""), el("mark", "", original), chars.slice(end).join(""));
    } else quote.append(el("mark", "", original));
    card.append(quote);
    note(card, "原文字符区间 [" + c.start + ", " + c.end + ")");
    panel.append(card);
  }
  if (t.metrics?.missing?.length) note(panel, "未覆盖依据 · " + rows(t.metrics.missing), true);
}
function meter(value, max) {
  const bar = el("meter");
  bar.max = max > 0 ? max : 1;
  bar.value = value || 0;
  return bar;
}
function toolView(call, max, step, first) {
  const section = el("details", "call");
  const head = el("summary", "track");
  head.append(el("strong", "", call.name), el("span", "duration", duration(call.elapsed_ms)), meter(call.elapsed_ms, max));
  const info = el("div", "query");
  const query = Object.entries(call.arguments || {}).map(([k,v]) => k + " = " + v).join(" · ");
  info.append(el("span", "", query || (call.error ? "参数无效" : "固定输入")));
  if (first && step.changed_cards != null) info.append(el("small", "", "变更 " + step.changed_cards + " 张"));
  head.append(info);
  section.append(head);
  if (call.error) {
    section.open = true;
    note(section, call.error, true);
    return section;
  }
  const outline = list(call.hits).find(h => h.kind === "outline");
  if (outline) {
    note(section, "目录 · " + outline.doc_id);
    for (const entry of list(outline.outline)) note(section, entry.section_id + " · " + entry.section_path);
    return section;
  }
  note(section, "召回 " + list(call.hits).length + " 段原文");
  for (const h of list(call.hits)) {
    const hit = el("details", "hit");
    hit.append(el("summary", "", h.section_path || h.doc_id));
    for (const span of list(h.prefix_spans)) {
      const label = span.kind === "table_header" ? "表头" : "表末附注";
      const extra = el("div", "supplement");
      note(extra, label + " · [" + span.start + ", " + span.end + ")");
      extra.append(el("div", "quote", span.text));
      hit.append(extra);
    }
    // 较早的导出文件只有 prefix 字符串，展示补充文字时不推算原文位置。
    if (!list(h.prefix_spans).length && h.prefix && h.prefix !== "[" + h.section_path + "]") {
      note(hit, "检索前缀");
      hit.append(el("div", "quote", h.prefix));
    }
    hit.append(el("div", "quote", h.text));
    note(hit, h.doc_id + " · [" + h.start + ", " + h.end + ") " + (h.status || ""));
    section.append(hit);
  }
  return section;
}
function showTimeline(t) {
  const panel = $("timeline");
  const group = el("div");
  panel.replaceChildren(group);
  const steps = list(t.steps);
  const max = Math.max(0, ...steps.flatMap(s => [s.planning_ms || 0, s.assessment_ms || 0,
    ...list(s.calls).map(c => c.elapsed_ms || 0)]));
  if (!steps.length) note(group, t.mode === "replay" ? "标准证据已注入，跳过检索与建卡。" : "本次没有执行检索。");
  for (const s of steps) {
    const step = el("section", "step");
    step.append(el("span", "index", String(s.round).padStart(2, "0")));
    if (t.mode === "snapshot") {
      const stage = [t.before, t.stale, t.after][s.round - 1];
      step.append(el("h4", "", ["导入前", "只更新数据库", "刷新活动索引"][s.round - 1]));
      if (stage) note(step, "数据库现行 · " + (stage.autumn_active_in_db ? "秋季" : "春季") +
        "　查询命中 · " + list(stage.sources).map(id => byLabel(documents, id)).join("、"));
    }
    const calls = list(s.calls);
    if (calls.length > 1) step.append(el("h4", "", (s.serial ? "依次执行 · " : "同轮并发 · ") + calls.length + " 路"));
    if (!calls.length) step.append(el("strong", "", "未发起检索"));
    calls.forEach((c, i) => step.append(toolView(c, max, s, !i)));
    if (s.verdict === "navigation") {
      note(step, "目录导航 · 跳过建卡，连续无增量计数保持 " + s.stagnant_steps);
    }
    const log = el("details");
    const times = [];
    const timing = el("summary", "inline note");
    for (const [name, value] of [["规划", s.planning_ms], ["建卡", s.assessment_ms]]) {
      if (value == null) continue;
      const label = el("span", "processing", name + " " + duration(value));
      label.append(meter(value, max));
      timing.append(label);
    }
    if (s.rejected?.length) times.push("过滤 " + s.rejected.length + " 条");
    if (s.removed?.length) times.push("移除 " + rows(s.removed));
    if (s.open_gaps?.length) times.push("待查 " + s.open_gaps.length + " 项");
    if (times.length || timing.childElementCount) {
      if (times.length) timing.append(el("span", "", times.join(" · ")));
      log.append(timing);
      if (s.verdict) note(log, "评估 · " + s.verdict);
      for (const c of list(s.added)) note(log, "新增 " + c.card_id + " · " + c.excerpt);
      if (s.rejected?.length) note(log, "过滤 · " + rows(s.rejected));
      if (s.open_gaps?.length) note(log, "待查 · " + rows(s.open_gaps));
      if (s.fallback) note(log, "校内回退 · " + JSON.stringify(s.fallback));
      if (s.duplicate_attempt) note(log, "已拦截重复查询 · " + JSON.stringify(s.duplicate_attempt));
      step.append(log);
    }
    if (s.round === 1 && t.route_upgrade) {
      note(step, "单步升级 · 继承 " + (rows(t.route_upgrade.cards) || "首轮查询") +
           "，连续无增量轮数重置为 " + t.route_upgrade.stagnant_after);
    }
    group.append(step);
  }
  if (!t.context) return;
  const water = el("section", "context");
  water.append(el("h3", "", "上下文水位"));
  const c = t.context || {};
  const ceiling = Math.max(c.raw_tokens || 0, c.card_tokens || 0, c.input_tokens || 0);
  for (const [title, value] of [["原始召回", c.raw_tokens], ["保留证据", c.card_tokens], ["最终输入", c.input_tokens]]) {
    if (value == null || (title === "保留证据" && !hasCards(t))) continue;
    const row = el("div", "metric");
    row.append(el("span", "", title), meter(value, ceiling), el("span", "", format(value) + " tokens"));
    water.append(row);
  }
  note(water, hasCards(t) ? "估算值 · 卡片占用 " + format(c.card_tokens) + " / 预算 " +
    format(c.budget) + " tokens" : "估算值 · 本方案未使用证据卡片。");
  panel.append(water);
}
function showVerification(t) {
  const panel = $("verification"), v = t.verification || {}, u = t.usage || {};
  panel.replaceChildren(el("h3", "", !v.strategy ? "未执行支撑核验" : v.triggered ? "已触发二次核验" : "未触发二次核验"));
  if (!t.usage) return;
  if (v.strategy) note(panel, "策略 · " + v.strategy);
  if (v.reasons?.length) note(panel, "触发信号 · " + rows(v.reasons));
  if (t.open_gaps?.length) note(panel, "未闭合缺口 · " + rows(t.open_gaps), true);
  for (const claim of list(t.metrics?.uncited)) note(panel, "引用不足 · " + claim, true);
  if (v.draft) {
    panel.append(el("h4", "", "回答草稿"), el("p", "quote", v.draft));
    note(panel, v.draft === t.answer ? "草稿与最终回答一致。" : "核对左侧回答中发生变化的句子。");
  }
  panel.append(el("h4", "", "调用记录"));
  note(panel, [t.model, "API 调用 " + format(u.calls) + " 次", "输入 " + format(u.input_tokens),
               "输出 " + format(u.output_tokens) + " tokens"].filter(Boolean).join(" · "));
  if (u.unknown) note(panel, u.unknown + " 次调用未返回用量。", true);
  if (u.simulated_calls) note(panel, "另有 " + u.simulated_calls + " 次本地模拟，不计入模型调用。");
  for (const event of list(t.events)) note(panel, event.stage + " · " + (event.simulated ? "本地模拟" : duration(event.elapsed_ms)));
}
const hasCards = t => !["single", "minimal", "generic", "path_only", "snapshot"].includes(t.mode);
const coverage = t => t.metrics?.expected && hasCards(t) ? t.metrics.covered + "/" + t.metrics.expected : "—";
function showComparison(t) {
  const container = $("matrix");
  container.replaceChildren();
  if (traces.length < 2) return;
  const table = el("table"), header = el("tr");
  for (const name of ["查看方案", "召回", "留存", "轮数", "API", "耗时"]) header.append(el("th", "", name));
  table.append(header);
  for (const x of traces) {
    const row = el("tr", x === t ? "chosen" : "");
    const label = el("td");
    const title = [imported && x.case_id, byLabel(modes, x.mode), x.policy || x.forced_route,
                   x.stagnant_limit && "阈值 " + x.stagnant_limit].filter(Boolean).join(" · ");
    label.append(action(title || "查看", () => show(x)));
    row.append(label);
    const recall = x.metrics?.expected && x.mode !== "replay" ? x.metrics.recalled + "/" + x.metrics.expected : "—";
    for (const value of [recall, coverage(x), list(x.steps).length, format(x.usage?.calls), duration(x.elapsed_ms)]) row.append(el("td", "", value));
    table.append(row);
  }
  container.append(table);
}
function show(t) {
  current = t;
  $("cases").value = t.case_id || "";
  if (["full", "minimal", "single"].includes(t.mode)) $("mode").value = t.mode;
  const route = routes[t.route];
  const status = [byLabel(modes, t.mode), route, list(t.steps).length + " 轮",
    coverage(t) !== "—" && "证据 " + coverage(t), byLabel(sources, t.source), duration(t.elapsed_ms)];
  $("summary").replaceChildren(el("div", "", [...new Set(status.filter(Boolean))].join("　/　")));
  const reason = String(byLabel(stops, t.stop_reason) || "").replace(/^stagnant_steps>=(\d+)$/, "连续 $1 轮无增量");
  const labels = [imported && "已导入", t.source === "demo" && "模拟模型决策，仅计本地耗时", reason];
  note($("summary"), labels.filter(Boolean).join("　"));
  if (t.summary && t.mode !== "snapshot") note($("summary"), t.summary);
  if (t.record_notice) note($("summary"), t.record_notice, true);
  showAnswer(t);
  showComparison(t);
  showTimeline(t);
  showCards(t);
  showVerification(t);
  switchTab(t.mode === "replay" ? "evidence" : "timeline");
  $("review").scrollTop = 0;
  toggleBusy(busy);
}
function toggleBusy(value) {
  busy = value;
  for (const id of ["cases", "mode", "load", "run", "input", "setup", "environment"]) $(id).disabled = busy;
  const standard = current && cases.some(c => c.id === current.case_id && c.question === current.question);
  $("compare").disabled = busy || !current || (!standard && !config.live);
  $("replay").disabled = busy || !standard;
  $("save").disabled = busy || !current;
}

async function request(path, options) {
  const response = await fetch(path, options);
  if (response.headers.get("Content-Type")?.startsWith("application/x-ndjson")) {
    return readProgress(response.body);
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败。");
  return data;
}
async function readProgress(stream) {
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "", result;
  switchTab("timeline");
  $("review").scrollTop = 0;
  $("matrix").replaceChildren();
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    // 网络分包与 JSON 行没有一一对应关系，留到读到换行再解析。
    const lines = (buffer + value).split("\n");
    buffer = lines.pop();
    for (const line of lines) {
      const entry = JSON.parse(line);
      if (entry.error) throw new Error(entry.error);
      if (!entry.progress) {
        result = entry;
        continue;
      }
      const t = entry.progress;
      $("summary").textContent = modes[t.mode] + " · 已完成 " + t.steps.length + " 轮 · " + duration(t.elapsed_ms);
      showAnswer({...t, answer: "正在核对资料，稍后显示答复。"});
      showTimeline(t);
      showCards(t);
      showVerification(t);
      notice("");
    }
  }
  if (!result) throw new Error("连接已中断，未收到最终答复。");
  return result;
}
async function run(mode, example, question) {
  if (busy) return;
  if (!config.live && !example) return notice("自定义提问需要实时模型，请在设置中启用。");
  if (config.live && mode === "compare" && !confirm("将调用模型分别运行三种方案，会产生额外费用。继续吗？")) return;
  toggleBusy(true);
  notice(config.live ? "正在运行模型，请稍候…" : "正在读取本地资料…", true);
  try {
    const body = {...config, mode, ...(example ? {case_id: example.id} : {question})};
    const headers = {"Content-Type": "application/json", Accept: config.live ? "application/x-ndjson" : "application/json"};
    const data = await request("/api/run", {method: "POST", headers, body: JSON.stringify(body)});
    if (!data.results?.length) throw new Error("未返回可查看的轨迹。");
    traces = mode === "replay" && current && !imported
      ? [...traces.filter(t => t.mode !== "replay"), ...data.results] : data.results;
    imported = false;
    show(mode === "compare" ? traces.find(t => t.mode === "full") || traces[0] : traces.at(-1));
    $("input").value = "";
    notice("");
  } catch (error) {
    if (current) show(current);
    notice(error.message);
  } finally { toggleBusy(false); }
}
function selectedExample() {
  return cases.find(c => c.id === current?.case_id && c.question === current?.question);
}
$("composer").onsubmit = event => {
  event.preventDefault();
  const text = $("input").value.trim();
  const example = text ? cases.find(c => c.question === text) : cases.find(c => c.id === $("cases").value);
  run($("mode").value, example, text || current?.question);
};
$("input").onkeydown = event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
};
$("cases").onchange = () => {
  const example = cases.find(c => c.id === $("cases").value);
  if (!example) return;
  if (config.live) {
    $("input").value = example.question;
    notice("已填入体检题，点击运行后才会调用模型。");
  } else run($("mode").value, example);
};
$("compare").onclick = () => run("compare", selectedExample(), current.question);
$("replay").onclick = () => run("replay", selectedExample());

const form = $("preferences").elements;
function updateSettings() {
  $("api").hidden = !form.live.checked;
  $("api").disabled = !form.live.checked;
  form.api_key.required = Boolean(form.base_url.value.trim());
}
$("setup").onclick = $("environment").onclick = () => {
  form.live.checked = config.live;
  form.hybrid.checked = config.hybrid;
  for (const name of ["base_url", "api_key", "model"]) form[name].value = config.settings[name] || "";
  updateSettings();
  $("settings").showModal();
};
form.live.onchange = form.base_url.oninput = updateSettings;
$("close").onclick = () => $("settings").close();
$("preferences").onsubmit = event => {
  event.preventDefault();
  const settings = form.live.checked ? {base_url: form.base_url.value, api_key: form.api_key.value, model: form.model.value} : {};
  config = {live: form.live.checked, hybrid: form.hybrid.checked, settings};
  $("environment").textContent = config.live ? "实时模型" : "离线体验";
  $("environment").classList.toggle("live", config.live);
  $("settings").close();
  toggleBusy(false);
  notice("新设置将在下一次运行时生效。");
};
$("settings").onclose = () => $("preferences").reset();

$("save").onclick = () => {
  const link = el("a");
  link.download = "campus-trace-" + Date.now() + ".json";
  link.href = URL.createObjectURL(new Blob([JSON.stringify({results: traces}, null, 2)], {type: "application/json"}));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
};
$("load").onclick = () => $("file").click();
$("file").onchange = async () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  const previous = {current, traces, imported};
  try {
    if (file.size > 16 * 1024 * 1024) return notice("轨迹文件请控制在 16 MB 以内。");
    const data = JSON.parse(await file.text());
    const entries = Array.isArray(data.results) ? data.results : [data];
    if (!entries.length || entries.some(t => typeof t?.question !== "string" || typeof t.answer !== "string")) throw new Error();
    imported = true;
    traces = entries;
    show(traces[0]);
    notice("已在浏览器内打开轨迹。");
  } catch {
    traces = previous.traces;
    imported = previous.imported;
    if (previous.current) show(previous.current);
    notice("请导入知禾导出的 JSON 轨迹。");
  }
};

async function start() {
  cases = await request("/api/cases");
  $("cases").add(new Option("自定义问题", "", false, false));
  $("cases").options[0].disabled = true;
  for (const item of cases) $("cases").add(new Option("体检题 · " + item.title, item.id));
  await run("full", cases[2] || cases[0]);
}
start().catch(error => notice(error.message, true));
