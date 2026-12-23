// 知禾 CampusPilot 前端交互：双向断言↔卡片溯源、检索/推理双色时间线、上下文漏斗与三方案对照
const $ = id => document.getElementById(id);
const tabs = [...document.querySelectorAll("[data-tab]")];

const MODES = {
  full: "完整知禾", minimal: "无控多步", single: "单步检索", replay: "标准证据重放",
  generic: "通用搜索", tools: "四工具分工", path_only: "仅看路径", fixed: "固定片段",
  locked: "锁定单步", parallel: "检索前预拆解", verification: "草稿核验", snapshot: "活动快照切换"
};
const ROUTES = {multi_step: "多步交替", single_step: "单步快查", no_retrieval: "免检直答", replay: "跳过检索", minimal: "无控循环"};
const STOPS = {
  answer: "缺口已闭合", stop_with_gap: "带未决缺口收尾", budget_exhausted: "预算耗尽",
  step_limit: "达轮数上限", gold_evidence: "注入标准卡片", single: "单步结束",
  fixed: "固定输入结束", locked: "锁定单步结束", parallel: "单轮并发结束",
  draft: "固定草稿核验", snapshot: "快照状态核验", running: "正在查证…"
};
const VERDICTS = {
  correct: {label: "证据齐备", tone: "teal"},
  ambiguous: {label: "待补缺口", tone: "amber"},
  incorrect: {label: "候选跑偏", tone: "red"},
  navigation: {label: "目录导航", tone: "blue"},
  unassessed: {label: "无新候选", tone: ""}
};
const ROLES = {
  primary_rule: {label: "主干条款", cls: "blue"},
  bridge_fact: {label: "桥接依据", cls: ""},
  amendment: {label: "修订与补充", cls: "violet"},
  conflict_peer: {label: "冲突并列条款", cls: "amber"}
};
const DOCS = {
  academic_handbook: "学业手册", dormitory_guide: "宿舍指南",
  notice_2026_autumn: "2026 秋季通知", notice_2026_spring: "2026 春季旧通知",
  wiki_concepts: "通用百科", staff_attendance_rules: "教职工考勤", college_elective_rules: "学院选课细则"
};
const SOURCES = {demo: "本地规则演示", recorded: "历史轨迹", live: "实时语言模型"};

const STORAGE_KEY = "campuspilot_config_v2";
const list = v => Array.isArray(v) ? v : [];
const fmt = v => Number.isFinite(v) ? v.toLocaleString("zh-CN", {maximumFractionDigits: 1}) : "—";
const ms = v => Number.isFinite(v) ? fmt(v) + " ms" : "—";
const joinItems = v => list(v).map(x => typeof x === "string" ? x : JSON.stringify(x)).join("；");

let cases = [], traces = [], current = null, busy = false, imported = false, noticeTimer;
let envInfo = {env_configured: false, default_base_url: "", default_model: ""};
let config = loadSavedConfig();

function loadSavedConfig() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || "{}");
    return {
      live: Boolean(saved.live),
      hybrid: Boolean(saved.hybrid),
      settings: typeof saved.settings === "object" && saved.settings ? saved.settings : {}
    };
  } catch {
    return {live: false, hybrid: false, settings: {}};
  }
}
function saveConfig() {
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify(config)); } catch {}
}

function el(tag, cls = "", text = "") {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== "") node.textContent = text;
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
function badge(text, tone = "") {
  return el("span", "pill-badge" + (tone ? " " + tone : ""), text);
}
function appendRichText(parent, text) {
  for (const token of String(text).split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/)) {
    if (!token) continue;
    if (token.startsWith("**") && token.endsWith("**") && token.length > 4) {
      parent.append(el("strong", "", token.slice(2, -2)));
    } else if (token.startsWith("`") && token.endsWith("`") && token.length > 2) {
      parent.append(el("code", "", token.slice(1, -1)));
    } else {
      // 清除因跨 [C*] 引用切分而被截断的孤立 ** 星号
      parent.append(token.replace(/\*\*/g, ""));
    }
  }
}
function noteLine(cls, text) {
  const div = el("div", "step-note-line " + cls);
  appendRichText(div, text);
  return div;
}
function bar(value, max, tone = "blue", mini = false) {
  const track = el("div", mini ? "mini-bar" : "bar-track");
  const fill = el("div", "bar-fill " + tone);
  const pct = max > 0 && value > 0 ? Math.min(100, Math.max(4, (value / max) * 100)) : 0;
  fill.style.width = pct.toFixed(1) + "%";
  track.append(fill);
  return track;
}
function notice(text, keep = false) {
  clearTimeout(noticeTimer);
  $("notice").textContent = text;
  $("notice").hidden = !text;
  if (text && !keep) noticeTimer = setTimeout(() => notice(""), 5500);
}

function switchTab(name) {
  for (const btn of tabs) {
    const active = btn.dataset.tab === name;
    btn.setAttribute("aria-selected", String(active));
    $(btn.dataset.tab).hidden = !active;
  }
}
tabs.forEach(btn => btn.onclick = () => switchTab(btn.dataset.tab));

function syncEnvHeader() {
  const pill = $("env-pill");
  const modelName = config.settings.model || envInfo.default_model || "已启用";
  pill.classList.toggle("live", config.live);
  $("env-label").textContent = config.live ? `实时模型 · ${modelName}` : "本地规则演示";
  $("retrieval-tag").textContent = config.hybrid ? "BM25 + 向量混合重排" : "BM25 词项索引";
}

function highlightByCard(cardId, scrollRight = true) {
  document.querySelectorAll("[data-ref]").forEach(node => {
    node.classList.toggle("chosen", node.dataset.ref === cardId);
  });
  document.querySelectorAll(".claim-seg").forEach(seg => {
    const refs = (seg.dataset.cites || "").split(",");
    seg.classList.toggle("active-claim", refs.includes(cardId));
  });
  if (scrollRight) {
    const target = [...$("evidence").children].find(n => n.dataset.ref === cardId);
    if (!target) return notice(`工作区中未找到卡片 ${cardId}。`);
    switchTab("evidence");
    target.scrollIntoView({behavior: "smooth", block: "nearest"});
  } else {
    const seg = [...document.querySelectorAll(".claim-seg")].find(s => (s.dataset.cites || "").split(",").includes(cardId));
    if (seg) seg.scrollIntoView({behavior: "smooth", block: "nearest"});
  }
}

function renderCasePills(activeId) {
  const wrap = $("case-pills");
  wrap.replaceChildren();
  cases.forEach((item, idx) => {
    const btn = el("button", "case-pill" + (item.id === activeId ? " active" : ""), `${idx + 1}. ${item.title}`);
    btn.type = "button";
    btn.title = item.question;
    btn.onclick = () => {
      if (busy) return;
      if (config.live) {
        $("input").value = item.question;
        renderCasePills(item.id);
        $("input").focus();
        notice("已填入体检题，点击「开始查证」调用实时模型。");
      } else {
        run($("mode").value, item);
      }
    };
    wrap.append(btn);
  });
}

function renderAnswer(t) {
  $("question").textContent = t.question;
  const badges = $("answer-badges");
  badges.replaceChildren(
    badge(MODES[t.mode] || t.mode, t.mode === "full" ? "blue" : t.mode === "replay" ? "violet" : ""),
    badge(SOURCES[t.source] || t.source, t.source === "live" ? "teal" : "")
  );
  if (t.route_upgrade) badges.append(badge("单步缺口升级 ↗", "violet"));

  const body = $("answer");
  body.replaceChildren();
  const validIds = new Set(list(t.cards).map(c => c.card_id));
  const normalized = (t.answer || "").replace(
    /\[C\d+(?:[ \t]*[,，、/][ \t]*C\d+)+\]/g,
    g => g.match(/C\d+/g).map(id => `[${id}]`).join("")
  );

  for (const rawLine of normalized.split(/\n+/)) {
    let trimmed = rawLine.trim();
    if (!trimmed) continue;
    const isWholeBold = trimmed.startsWith("**") && trimmed.endsWith("**") && trimmed.length > 4;
    if (isWholeBold) trimmed = trimmed.slice(2, -2).trim();
    const isBullet = /^[-*•]\s+/.test(trimmed);
    const para = isBullet ? trimmed.replace(/^[-*•]\s+/, "") : trimmed.replace(/^#{1,4}\s+/, "");
    const p = el("p", [isBullet ? "bullet-line" : "", isWholeBold ? "lead-summary" : ""].filter(Boolean).join(" "));
    // 按分句切分，使每个分句可与对应 [C*] 双向联动高亮
    const clauses = para.split(/(?<=[。！？；])/).filter(Boolean);
    for (const clause of clauses) {
      const cited = [...clause.matchAll(/\[(C\d+)\]/g)].map(m => m[1]);
      const seg = el("span", cited.length ? "claim-seg" : "");
      if (cited.length) seg.dataset.cites = [...new Set(cited)].join(",");
      for (const part of clause.split(/(\[C\d+\])/)) {
        if (!/^\[C\d+\]$/.test(part)) {
          appendRichText(seg, part);
          continue;
        }
        const id = part.slice(1, -1);
        const btn = el("button", "cite" + (validIds.has(id) ? "" : " invalid"), part);
        btn.type = "button";
        btn.dataset.ref = id;
        btn.title = validIds.has(id) ? `点击定位工作区卡片 ${id}` : `警告：工作区不存在卡片 ${id}`;
        btn.onclick = () => highlightByCard(id, true);
        seg.append(btn);
      }
      p.append(seg);
    }
    body.append(p);
  }

  const alerts = $("answer-alerts");
  alerts.replaceChildren();
  if (t.metrics?.uncited?.length) {
    alerts.append(el("div", "alert-box err", `检测到 ${t.metrics.uncited.length} 处硬性断言缺少有效句末卡片绑定，可点开右侧「生成核验与账单」排查。`));
  }
  if (list(t.open_gaps).length && hasCards(t)) {
    alerts.append(el("div", "alert-box", `未闭合证据缺口：${joinItems(t.open_gaps)}（知识库未覆盖部分须严格拒答，禁止凭常识猜测）。`));
  }

  const sources = $("sources");
  sources.replaceChildren();
  if (list(t.cards).length) {
    sources.append(el("div", "sources-title", `本轮采信的工作区证据卡片（共 ${t.cards.length} 张，点击可双向溯源）`));
    const grid = el("div", "source-grid");
    for (const c of t.cards) {
      const roleInfo = ROLES[c.role] || {label: c.role};
      const chip = el("button", "source-chip");
      chip.type = "button";
      chip.dataset.ref = c.card_id;
      chip.title = c.source_ref;
      const code = el("code", "", c.card_id);
      const docName = DOCS[c.doc_id] || c.doc_id;
      const label = [docName, c.section_id ? `第 ${c.section_id} 节` : "", roleInfo.label].filter(Boolean).join(" · ");
      chip.append(code, el("span", "", label));
      chip.onclick = () => highlightByCard(c.card_id, true);
      grid.append(chip);
    }
    sources.append(grid);
  }
}

const hasCards = t => !["single", "minimal", "generic", "path_only", "snapshot"].includes(t.mode);
const coverageText = t => t.metrics?.expected && hasCards(t) ? `${t.metrics.covered} / ${t.metrics.expected} 标准卡` : (hasCards(t) ? `${list(t.cards).length} 张有效卡` : "无工作区");

function renderKPIs(t) {
  const kpis = $("kpis");
  kpis.replaceChildren();
  const stopLabel = String(STOPS[t.stop_reason] || t.stop_reason || "—").replace(/^stagnant_steps>=(\d+)$/, "连续 $1 轮无增量停机");
  const routeLabel = t.route_upgrade ? "单步升级多步 ↗" : (ROUTES[t.route] || t.route || "—");
  const totalCalls = list(t.steps).reduce((acc, s) => acc + list(s.calls).length, 0);
  const u = t.usage || {};
  const callText = t.source === "live" ? `API ${fmt(u.calls)} 次` : `模拟 ${fmt(u.simulated_calls)} 次`;
  const tokText = t.source === "live" && (u.input_tokens || u.output_tokens)
    ? `${fmt(u.input_tokens + u.output_tokens)} tok · ${ms(t.elapsed_ms)}`
    : `耗时 ${ms(t.elapsed_ms)}`;

  const items = [
    ["路由与停机原因", routeLabel, stopLabel],
    ["检索执行轮次", `${list(t.steps).length} 轮`, t.mode === "replay" ? "直接注入标准卡片" : `累计 ${totalCalls} 次工具调用`],
    ["工作区证据留存", coverageText(t), t.metrics?.expected && t.mode !== "replay" ? `工具原始召回 ${t.metrics.recalled}/${t.metrics.expected}` : "按原文字符区间核验"],
    ["模型调用与耗时", callText, tokText]
  ];
  for (const [label, val, sub] of items) {
    const card = el("div", "kpi-card");
    card.append(el("div", "kpi-label", label), el("div", "kpi-val", val), el("div", "kpi-sub", sub));
    kpis.append(card);
  }
}

function renderMatrix(t) {
  const wrap = $("matrix");
  wrap.replaceChildren();
  if (traces.length < 2) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  const head = el("div", "matrix-head");
  head.append(el("span", "", "多方案同题横向对比（点击方案名称切换查看完整轨迹与答复）"), el("span", "", `共 ${traces.length} 条记录`));
  wrap.append(head);

  const table = el("table", "matrix-table");
  const thead = el("tr");
  for (const col of ["检索方案", "原文召回", "工作区入卡", "轮数", "模型调用", "总耗时"]) thead.append(el("th", "", col));
  table.append(thead);

  for (const item of traces) {
    const tr = el("tr", item === t ? "chosen" : "");
    const tdName = el("td");
    const title = [
      imported && item.case_id,
      MODES[item.mode] || item.mode,
      item.policy || item.forced_route,
      item.stagnant_limit && `阈值=${item.stagnant_limit}`
    ].filter(Boolean).join(" · ");
    const btn = el("button", "matrix-btn", title || "查看");
    btn.type = "button";
    btn.onclick = () => show(item);
    tdName.append(btn);
    tr.append(tdName);

    const recall = item.metrics?.expected && item.mode !== "replay" ? `${item.metrics.recalled}/${item.metrics.expected}` : "—";
    const cov = item.metrics?.expected && hasCards(item) ? `${item.metrics.covered}/${item.metrics.expected}` : "—";
    const apiCount = item.source === "live" ? fmt(item.usage?.calls) : `模拟 ${fmt(item.usage?.simulated_calls)}`;
    for (const v of [recall, cov, list(item.steps).length, apiCount, ms(item.elapsed_ms)]) {
      tr.append(el("td", "", String(v)));
    }
    table.append(tr);
  }
  wrap.append(table);
}

function renderFunnel(t) {
  const box = $("funnel");
  box.replaceChildren();
  const c = t.context;
  if (!c || (c.raw_tokens === 0 && !c.card_tokens && !c.input_tokens)) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  const head = el("div", "funnel-head");
  head.append(el("h3", "", "上下文水位与去噪筛选漏斗"));
  if (hasCards(t) && c.raw_tokens > 0 && c.card_tokens > 0 && c.raw_tokens > c.card_tokens) {
    const saved = Math.round((1 - c.card_tokens / c.raw_tokens) * 100);
    head.append(badge(`去噪精炼压缩 ${saved}%`, "teal"));
  } else if (!hasCards(t)) {
    head.append(badge("基线未启用证据工作区", "amber"));
  }
  box.append(head);

  const ceiling = Math.max(c.raw_tokens || 0, c.card_tokens || 0, c.input_tokens || 0, c.budget || 2048);
  const rowsData = [["原始召回累计", c.raw_tokens, "slate", `${fmt(c.raw_tokens)} tok`]];
  if (hasCards(t)) {
    rowsData.push(["工作区有效卡片", c.card_tokens, "teal", `${fmt(c.card_tokens)} tok`]);
  }
  if (c.input_tokens != null) {
    const budgetText = hasCards(t) ? `${fmt(c.input_tokens)} / ${fmt(c.budget)} tok` : `${fmt(c.input_tokens)} tok`;
    rowsData.push(["最终生成输入", c.input_tokens, "blue", budgetText]);
  }
  for (const [name, val, tone, label] of rowsData) {
    const row = el("div", "funnel-row");
    row.append(el("span", "funnel-name", name), bar(val || 0, ceiling, tone), el("span", "funnel-val", label));
    box.append(row);
  }
}

function renderTimeline(t) {
  const pane = $("timeline");
  pane.replaceChildren();
  const steps = list(t.steps);
  $("tab-count-steps").textContent = String(steps.length);

  if (!steps.length) {
    pane.append(el("div", "verify-card", t.mode === "replay"
      ? "本次为「标准证据注入重放」：已跳过全部上游检索与建卡步骤，直接将人工核实的理想证据卡片装入空白工作区检验下游生成与核验。"
      : "本次请求走免检直答分支，未发起检索工具调用。"));
    return;
  }

  const maxDur = Math.max(1, ...steps.flatMap(s => [
    s.planning_ms || 0, s.assessment_ms || 0, ...list(s.calls).map(c => c.elapsed_ms || 0)
  ]));

  for (const s of steps) {
    const card = el("section", "step-card");
    const head = el("div", "step-head");
    const left = el("div", "step-title");
    left.append(el("span", "step-num", String(s.round).padStart(2, "0")));

    const calls = list(s.calls);
    if (t.mode === "snapshot") {
      left.append(el("span", "", ["导入秋季通知前", "仅更新数据库（未刷快照）", "刷新内存活动快照后"][s.round - 1] || `阶段 ${s.round}`));
    } else if (!calls.length) {
      left.append(el("span", "", "外层去重拦截重复查询"));
    } else if (calls.length > 1) {
      left.append(el("span", "", s.serial ? `串行调用 · ${calls.length} 次` : `同轮并发检索 · ${calls.length} 路`));
    } else {
      left.append(el("span", "", `第 ${s.round} 轮检索`));
    }
    head.append(left);

    const rightBadges = el("div", "badge-row");
    if (calls.length > 1 && !s.serial) rightBadges.append(badge("并发执行", "teal"));
    if (s.changed_cards != null) {
      rightBadges.append(badge(s.changed_cards > 0 ? `卡片变更 +${s.changed_cards}` : "无卡片增量 (0)", s.changed_cards > 0 ? "teal" : "amber"));
    }
    if (s.verdict) {
      const vInfo = VERDICTS[s.verdict] || {label: s.verdict, tone: "amber"};
      rightBadges.append(badge(`评估: ${vInfo.label}`, vInfo.tone));
    }
    head.append(rightBadges);
    card.append(head);

    for (const c of calls) {
      const det = el("details", "call-box");
      const sum = el("summary", "call-summary");
      const argText = Object.entries(c.arguments || {}).map(([k, v]) => `${k}="${v}"`).join(", ");
      const dur = el("span", "dur-chip");
      dur.append(el("span", "", `检索 ${ms(c.elapsed_ms)}`), bar(c.elapsed_ms || 0, maxDur, "blue", true));
      sum.append(el("span", "tool-name", c.name), el("span", "tool-args", argText || (c.error ? "参数校验未通过" : "固定输入")), dur);
      det.append(sum);

      const body = el("div", "call-body");
      if (c.error) {
        det.open = true;
        body.append(el("div", "alert-box err", c.error));
      } else {
        const outline = list(c.hits).find(h => h.kind === "outline");
        if (outline) {
          body.append(el("div", "ev-meta", `文档目录大纲 · ${DOCS[outline.doc_id] || outline.doc_id}（共 ${list(outline.outline).length} 节）`));
          const qBox = el("div", "quote-box");
          qBox.textContent = list(outline.outline).map(e => `${e.section_id}  ${e.section_path}`).join("\n");
          body.append(qBox);
        } else {
          body.append(el("div", "ev-meta", `命中 ${list(c.hits).length} 段候选原文（点击各小节展开核对表头、附注或章首前提）`));
          for (const h of list(c.hits)) {
            const hitDet = el("details", "hit-item");
            const hitSum = el("summary");
            const statusTag = h.status === "deprecated" ? " [已废止 deprecated]" : "";
            hitSum.append(
              el("span", "", (h.section_path || DOCS[h.doc_id] || h.doc_id) + statusTag),
              el("span", "ev-meta", `[${h.start}, ${h.end})`)
            );
            hitDet.append(hitSum);
            for (const sp of list(h.prefix_spans)) {
              const sup = el("div", "supplement-box");
              sup.append(el("strong", "", sp.kind === "table_header" ? "自动补齐表头" : "附带表末附注"), el("div", "quote-box", sp.text));
              hitDet.append(sup);
            }
            if (h.kind === "parent_guard") {
              hitDet.open = true;
              hitDet.append(el("div", "supplement-box", "沿目录树自动带回的上级章首适用前提（parent_guard）"));
            }
            hitDet.append(el("div", "quote-box", h.text));
            body.append(hitDet);
          }
        }
      }
      det.append(body);
      card.append(det);
    }

    if (s.planning_ms != null || s.assessment_ms != null) {
      const llmRow = el("div", "llm-timing-row");
      for (const [label, val] of [["模型规划耗时", s.planning_ms], ["评估建卡耗时", s.assessment_ms]]) {
        if (val == null) continue;
        const chip = el("span", "dur-chip");
        chip.append(el("span", "", `${label} ${ms(val)}`), bar(val, maxDur, "violet", true));
        llmRow.append(chip);
      }
      card.append(llmRow);
    }

    const notes = el("div", "step-notes");
    for (const added of list(s.added)) {
      notes.append(noteLine("add", `入卡 ${added.card_id}（${ROLES[added.role]?.label || added.role}）：${added.excerpt.slice(0, 78)}${added.excerpt.length > 78 ? "…" : ""}`));
    }
    if (s.removed?.length) {
      notes.append(noteLine("up", `淘汰过期卡片：${joinItems(s.removed)}（保留桥接线索卡）`));
    }
    if (s.rejected?.length) {
      notes.append(noteLine("rej", `工作区去噪拒收：${joinItems(s.rejected)}`));
    }
    if (s.open_gaps?.length) {
      notes.append(noteLine("gap", `剩余待查缺口：${joinItems(s.open_gaps)}`));
    }
    if (s.fallback) {
      notes.append(noteLine("up", `触发校内受控回退：${s.fallback.name}(${JSON.stringify(s.fallback.arguments)})`));
    }
    if (s.duplicate_attempt) {
      notes.append(noteLine("rej", `拦截重复查询请求：${JSON.stringify(s.duplicate_attempt)}`));
    }
    if (s.round === 1 && t.route_upgrade) {
      notes.append(noteLine("up", `单步快查发现未闭合缺口 → 继承已获卡片 [${t.route_upgrade.cards.join(", ")}] 与查询记录升级多步追查（无增量计数重置为 0）`));
    }
    if (notes.childElementCount) card.append(notes);
    pane.append(card);
  }
}

function renderCards(t) {
  const pane = $("evidence");
  pane.replaceChildren();
  const cards = list(t.cards);
  $("tab-count-cards").textContent = String(cards.length);

  if (!cards.length) {
    pane.append(el("div", "verify-card", hasCards(t)
      ? "本次运行工作区未留存有效证据卡（可能所有候选均因适用前提不符被拒收）。"
      : "当前所选基线方案未启用结构化证据工作区，请切换至「检索轨迹与时间线」查看原始检索片段。"));
    return;
  }

  const hits = list(t.steps).flatMap(s => list(s.calls).flatMap(c => list(c.hits)));
  const spans = hits.flatMap(h => [h, ...list(h.prefix_spans).map(sp => ({...sp, doc_id: h.doc_id, version: h.version}))]);

  for (const c of cards) {
    const roleInfo = ROLES[c.role] || {label: c.role, cls: ""};
    const box = el("article", "ev-card");
    box.dataset.ref = c.card_id;
    box.dataset.role = c.role;

    const head = el("div", "ev-head");
    const left = el("div", "badge-row");
    left.append(el("span", "ev-id", c.card_id), badge(roleInfo.label, roleInfo.cls));
    if (c.applicability) left.append(badge(c.applicability, ""));
    const locateBtn = el("button", "link-btn", "← 高亮左侧引用句");
    locateBtn.type = "button";
    locateBtn.onclick = () => highlightByCard(c.card_id, false);
    head.append(left, locateBtn);
    box.append(head);

    box.append(el("div", "ev-meta", c.source_ref || c.doc_id));

    const hit = spans.find(h => h.doc_id === c.doc_id && h.start <= c.start && h.end >= c.end && (!c.version || !h.version || c.version === h.version));
    const qBox = el("div", "quote-box");
    const chars = Array.from(hit?.text || "");
    const sIdx = c.start - (hit?.start || 0), eIdx = c.end - (hit?.start || 0);
    const orig = c.original || c.excerpt;
    if (hit && chars.slice(sIdx, eIdx).join("") === orig) {
      qBox.append(chars.slice(0, sIdx).join(""), el("mark", "", orig), chars.slice(eIdx).join(""));
    } else {
      qBox.append(el("mark", "", orig));
    }
    box.append(qBox);
    box.append(el("div", "ev-foot", `原文精确字符坐标 [${c.start}, ${c.end})`));
    pane.append(box);
  }

  if (t.metrics?.missing?.length) {
    pane.append(el("div", "alert-box err", `标准证据覆盖缺口：尚未覆盖「${joinItems(t.metrics.missing)}」对应的原文区间。`));
  }
}

function renderVerification(t) {
  const pane = $("verification");
  pane.replaceChildren();
  const v = t.verification || {}, u = t.usage || {};

  const statusCard = el("div", "verify-card");
  if (!v.strategy) {
    statusCard.append(el("h4", "", "未启用按需支撑核验"), el("p", "ev-meta", "单步与无控多步基线直接输出生成文本，不执行句级引用绑定核查。"));
  } else if (v.triggered) {
    statusCard.append(
      el("h4", "", "已触发高风险二次支撑核验"),
      el("div", "alert-box", `触发策略：${v.strategy} ｜ 风险信号：${joinItems(v.reasons) || "强制全量核验"}`)
    );
  } else {
    statusCard.append(
      el("h4", "", "零额外调用通过（常规满证据路径）"),
      el("div", "alert-box ok", "工作区无未闭合缺口、无跨源/冲突混用，且回答中所有硬性断言均已绑定有效卡片编号，直接放行输出（省去二次大模型核验延迟，同时避免纯字面规则误杀数值区间换算）。")
    );
  }
  if (v.draft) {
    const changed = v.draft.trim() !== (t.answer || "").trim();
    const draftBox = el("div", "quote-box");
    appendRichText(draftBox, v.draft);
    statusCard.append(
      el("div", "ev-meta", changed ? "核验器修订前的初始草稿（对比左侧最终答复可见被剔除的无据推测）：" : "生成初稿（与最终输出一致）："),
      draftBox
    );
  }
  pane.append(statusCard);

  const billCard = el("div", "verify-card");
  billCard.append(el("h4", "", `调用账单与阶段明细（${t.model || "本地规则"}）`));
  billCard.append(el("p", "ev-meta", [
    `真实 API 调用 ${fmt(u.calls)} 次`,
    `本地模拟步骤 ${fmt(u.simulated_calls)} 次`,
    `累计输入 ${fmt(u.input_tokens)} tok`,
    `累计输出 ${fmt(u.output_tokens)} tok`
  ].join(" · ")));

  if (list(t.events).length) {
    const tbl = el("table", "matrix-table");
    const trHead = el("tr");
    for (const h of ["序号", "执行阶段", "耗时 / 模式", "输入 Tokens", "输出 Tokens"]) trHead.append(el("th", "", h));
    tbl.append(trHead);
    list(t.events).forEach((ev, idx) => {
      const tr = el("tr");
      tr.append(
        el("td", "", `#${idx + 1}`),
        el("td", "", ev.stage),
        el("td", "", ev.simulated ? "本地规则模拟" : ms(ev.elapsed_ms)),
        el("td", "", ev.input_tokens != null ? fmt(ev.input_tokens) : "—"),
        el("td", "", ev.output_tokens != null ? fmt(ev.output_tokens) : "—")
      );
      tbl.append(tr);
    });
    billCard.append(tbl);
  }
  pane.append(billCard);
}

function show(t) {
  current = t;
  if (["full", "minimal", "single"].includes(t.mode)) $("mode").value = t.mode;
  renderCasePills(t.case_id || "");
  renderAnswer(t);
  renderKPIs(t);
  renderMatrix(t);
  renderFunnel(t);
  renderTimeline(t);
  renderCards(t);
  renderVerification(t);
  if (t.mode === "replay") switchTab("evidence");
  toggleBusy(busy);
}

function toggleBusy(val) {
  busy = val;
  for (const id of ["mode", "load", "run", "input", "setup", "env-pill"]) $(id).disabled = busy;
  document.querySelectorAll(".case-pill").forEach(b => b.disabled = busy);
  $("run-label").textContent = busy ? "查证中…" : "开始查证";
  const isStandard = Boolean(current && cases.some(c => c.id === current.case_id && c.question === current.question));
  $("compare").disabled = busy || !current || (!isStandard && !config.live);
  $("replay").disabled = busy || !isStandard;
  $("save").disabled = busy || !current;
}

async function apiFetch(path, options) {
  const res = await fetch(path, options);
  if (res.headers.get("Content-Type")?.startsWith("application/x-ndjson")) {
    return readStream(res.body);
  }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "请求执行失败。");
  return data;
}

async function readStream(stream) {
  const reader = stream.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "", finalResult = null;
  switchTab("timeline");
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    const lines = (buf + value).split("\n");
    buf = lines.pop();
    for (const line of lines) {
      if (!line.trim()) continue;
      const entry = JSON.parse(line);
      if (entry.error) throw new Error(entry.error);
      if (!entry.progress) {
        finalResult = entry;
        continue;
      }
      const p = entry.progress;
      renderAnswer({...p, answer: `已完成第 ${p.steps.length} 轮检索与证据建卡，正在继续查证或汇编答复…`});
      renderKPIs(p);
      renderFunnel(p);
      renderTimeline(p);
      renderCards(p);
    }
  }
  if (!finalResult) throw new Error("流式连接中断，未收到完整结果。");
  return finalResult;
}

async function run(mode, example, customQuestion = "") {
  if (busy) return;
  if (!config.live && !example) {
    openSettings();
    return notice("自定义问题需要大模型实时推理，请先开启「实时语言模型」。");
  }
  toggleBusy(true);
  notice(config.live ? "正在调用实时语言模型逐步查证…" : "正在检索本地青禾大学规章语料…", true);
  try {
    const payload = {...config, mode, ...(example ? {case_id: example.id} : {question: customQuestion})};
    const headers = {"Content-Type": "application/json", Accept: config.live ? "application/x-ndjson" : "application/json"};
    const data = await apiFetch("/api/run", {method: "POST", headers, body: JSON.stringify(payload)});
    if (!data.results?.length) throw new Error("服务端未返回有效轨迹。");
    traces = mode === "replay" && current && !imported
      ? [...traces.filter(t => t.mode !== "replay"), ...data.results]
      : data.results;
    imported = false;
    const pick = mode === "compare" ? (traces.find(t => t.mode === "full") || traces[0]) : traces.at(-1);
    show(pick);
    if (!example) $("input").value = "";
    notice("");
  } catch (err) {
    if (current) show(current);
    notice(err.message, true);
  } finally {
    toggleBusy(false);
  }
}

function currentStandardCase() {
  return cases.find(c => c.id === current?.case_id && c.question === current?.question);
}

$("composer").onsubmit = ev => {
  ev.preventDefault();
  const text = $("input").value.trim();
  if (text) {
    const matched = cases.find(c => c.question === text);
    run($("mode").value, matched || null, text);
  } else if (current) {
    run($("mode").value, currentStandardCase() || null, current.question);
  } else {
    notice("请输入校园问题或点击上方预置体检题。");
  }
};

$("input").onkeydown = ev => {
  if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
    ev.preventDefault();
    $("composer").requestSubmit();
  }
};

$("compare").onclick = () => run("compare", currentStandardCase(), current?.question || "");
$("replay").onclick = () => run("replay", currentStandardCase());

/* Settings Modal & Connectivity Test */
const form = $("preferences").elements;

function refreshSettingsForm() {
  $("api").hidden = !form.live.checked;
  const banner = $("env-banner");
  if (envInfo.env_configured) {
    banner.className = "env-banner ready";
    banner.textContent = `已检测到服务端环境变量配置（默认模型：${envInfo.default_model}，接口：${envInfo.default_base_url}）。下方输入框留空即可直接使用。`;
  } else {
    banner.className = "env-banner";
    banner.textContent = "服务端尚未设置 LLM_BASE_URL / LLM_MODEL_ID / LLM_API_KEY 环境变量。开启实时模型后，请在下方填写兼容 OpenAI Chat Completions 的接口信息。";
  }
}

function openSettings() {
  form.live.checked = config.live;
  form.hybrid.checked = config.hybrid;
  for (const k of ["base_url", "model", "api_key"]) form[k].value = config.settings[k] || "";
  $("ping-status").textContent = "";
  $("ping-status").className = "ping-status";
  refreshSettingsForm();
  $("settings").showModal();
}

$("setup").onclick = $("env-pill").onclick = openSettings;
$("close").onclick = $("cancel-settings").onclick = () => $("settings").close();
form.live.onchange = refreshSettingsForm;

$("ping-btn").onclick = async () => {
  const status = $("ping-status");
  status.className = "ping-status";
  status.textContent = "正在连接模型接口…";
  $("ping-btn").disabled = true;
  try {
    const settings = {base_url: form.base_url.value, model: form.model.value, api_key: form.api_key.value};
    const res = await apiFetch("/api/ping", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({settings})
    });
    status.className = "ping-status ok";
    status.textContent = `连接成功（${res.model} · ${fmt(res.elapsed_ms)} ms）`;
  } catch (err) {
    status.className = "ping-status err";
    status.textContent = err.message;
  } finally {
    $("ping-btn").disabled = false;
  }
};

$("preferences").onsubmit = ev => {
  ev.preventDefault();
  const settings = form.live.checked
    ? {base_url: form.base_url.value.trim(), model: form.model.value.trim(), api_key: form.api_key.value.trim()}
    : {};
  config = {live: form.live.checked, hybrid: form.hybrid.checked, settings};
  saveConfig();
  syncEnvHeader();
  $("settings").close();
  toggleBusy(false);
  notice(config.live ? "已切换至实时语言模型模式。" : "已切换至离线规则演示模式。");
};

/* Export & Import JSON Traces */
$("save").onclick = () => {
  const a = el("a");
  a.download = `campuspilot-trace-${Date.now()}.json`;
  a.href = URL.createObjectURL(new Blob([JSON.stringify({results: traces}, null, 2)], {type: "application/json"}));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 10000);
};

$("load").onclick = () => $("file").click();
$("file").onchange = async () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  try {
    if (file.size > 16 * 1024 * 1024) return notice("导入的轨迹文件请控制在 16 MB 以内。");
    const parsed = JSON.parse(await file.text());
    const rows = Array.isArray(parsed.results) ? parsed.results : [parsed];
    if (!rows.length || rows.some(r => typeof r?.question !== "string" || typeof r.answer !== "string")) {
      throw new Error("无效格式");
    }
    imported = true;
    traces = rows;
    show(traces[0]);
    notice(`已导入 ${rows.length} 条历史轨迹记录。`);
  } catch {
    notice("文件格式不匹配，请选择知禾或实验脚本导出的 report.json。");
  }
};

async function init() {
  const [caseList, status] = await Promise.all([
    apiFetch("/api/cases"),
    apiFetch("/api/status").catch(() => envInfo)
  ]);
  cases = caseList;
  envInfo = status;
  syncEnvHeader();
  renderCasePills("ai101");
  // 首次打开页面始终先以零成本离线方式秒开默认缓考案例，确保无 API 时即开即看
  const initialCase = cases.find(c => c.id === "ai101") || cases[0];
  const savedLive = config.live;
  if (savedLive && !envInfo.env_configured && !config.settings.api_key) {
    config.live = false;
    saveConfig();
    syncEnvHeader();
  }
  const data = await apiFetch("/api/run", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({live: false, hybrid: false, mode: "full", case_id: initialCase.id})
  });
  traces = data.results;
  show(traces[0]);
}

init().catch(err => notice(err.message, true));
