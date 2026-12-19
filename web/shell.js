import { updateBell } from "./tickets.js";
import { $, all, esc, api, modal, hide, notify } from "./base.js";
import { icon, logo } from "./visual.js";
const sections = [
  [
    "工作空间",
    [
      ["home", "运维仪表盘", "首页 dashboard"],
      ["projects", "项目分组", "业务"],
      ["messages", "消息中心", "通知 未读"],
    ],
  ],
  [
    "资源管理",
    [
      ["new", "创建与纳管", "导入 新建"],
      ["inventory", "资源与任务", "资产 任务"],
      ["cmdb", "资源拓扑", "CMDB 关系"],
      ["changes", "变更审批", "复核 申请"],
      ["runs", "运维编排", "顺序 巡检"],
      ["machines", "机器管理", "主机 linux 服务器"],
      ["cluster", "集群管理", "k8s kubernetes pod"],
      ["ipam", "地址池", "ip 网络 vpc"],
    ],
  ],
  [
    "可观测性",
    [
      ["observe", "监控中心", "apm 指标"],
      ["monitor", "巡检与告警", "异常"],
      ["tickets", "事故工单", "值班 通知 复盘"],
      ["logs", "日志中心", "日志"],
    ],
  ],
  [
    "系统管理",
    [
      ["accounts", "云账号", "凭据"],
      ["costs", "成本分析", "预算 费用"],
      ["billing", "账单导入", "CSV 月账单"],
      ["access", "用户与授权", "权限 ldap sso"],
      ["audit", "审计记录", "操作记录"],
      ["license", "商业授权", "席位 许可证"],
    ],
  ],
];
const pref = (key, value) => {
  try {
    const k = "atlas.ui." + key;
    if (value == null) return window.localStorage.getItem(k);
    window.localStorage.setItem(k, value);
  } catch {
    return null;
  }
};
const root = document.documentElement;
root.dataset.theme = pref("theme") === "night" ? "night" : "day";
const tool = (key, label, glyph) =>
  `<button type="button" id="${key}" class="iconBtn" aria-label="${label}" title="${label}">${icon(glyph)}</button>`;
function quickFind(routes) {
  if ($("#modal").open) return;
  modal(
    "快速前往",
    `<div id="finder"><label class="finderField">${icon("search")}<input id="jump" type="search" placeholder="搜索功能、云资源、机器或集群" aria-label="菜单和资源搜索" autocomplete="off"></label><div id="hits"></div><small id="lookupState" role="status">↑ ↓ 选择　↵ 打开　Esc 关闭</small></div>`,
  );
  const input = $("#jump"),
    hits = $("#hits"),
    state = $("#lookupState");
  const list = routes.map(([id, label, keys]) => ({
    id,
    label,
    keys,
    type: "功能",
    glyph: id,
  }));
  let pos = 0,
    failed = false;
  function draw() {
    const q = input.value.trim().toLowerCase();
    const found = list
      .filter((x) =>
        [x.label, x.keys, x.type, x.id].join(" ").toLowerCase().includes(q),
      )
      .slice(0, 35);
    pos = Math.max(0, Math.min(pos, found.length - 1));
    hits.innerHTML =
      found
        .map(
          (x, i) =>
            `<a href="#${esc(x.id)}" class="hit ${pos === i ? "selected" : ""}">${icon(x.glyph)}<span>${esc(x.label)}</span><small>${esc(x.type)}</small></a>`,
        )
        .join("") || '<div class="empty">没有匹配的可见结果</div>';
    all("a", hits).forEach((a) => (a.onclick = hide));
    if (failed) state.textContent = "部分资源暂时无法查询，已展示可用结果。";
  }
  input.oninput = () => {
    pos = 0;
    draw();
  };
  input.onkeydown = (e) => {
    const links = all("a", hits);
    if (!links.length) return;
    if (e.key === "Enter") {
      e.preventDefault();
      links[pos].click();
      return;
    }
    if (!["ArrowUp", "ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    links[pos].classList.remove("selected");
    pos =
      (pos + (e.key === "ArrowDown" ? 1 : -1) + links.length) % links.length;
    links[pos].classList.add("selected");
    links[pos].scrollIntoView?.({ block: "nearest" });
  };
  draw();
  input.focus();
  for (const [path, items] of [
    [
      "cloud/dashboard",
      (d) =>
        d.items.map((x) => ({
          id: "inventory/" + x.id,
          label: x.name,
          type: "资源 · " + x.project,
          keys: x.product + " " + x.environment,
          glyph: "inventory",
        })),
    ],
    [
      "operations/machines",
      (d) =>
        d.map((x) => ({
          id: "machines/" + x.id,
          label: x.name,
          type: "机器 · " + x.project,
          keys: x.environment,
          glyph: "machines",
        })),
    ],
    [
      "cluster/contexts",
      (d) =>
        Object.entries(d.clusters).map(([k, v]) => ({
          id: "cluster/" + encodeURIComponent(k),
          label: k,
          type: "集群 · " + v.project,
          keys: "k8s " + v.environment,
          glyph: "cluster",
        })),
    ],
  ]) {
    api(path)
      .then((d) => {
        if (input.isConnected && $("#modal").open) {
          list.push(...items(d));
          draw();
        }
      })
      .catch(() => {
        failed = true;
        draw();
      });
  }
}
export function shell(user, catalog) {
  const groups = sections.slice(0, user.admin ? 4 : 3);
  const routes = groups.flatMap((s) => s[1]);
  $("#root").innerHTML =
    `<aside id="sidebar">${logo}<nav aria-label="主菜单">${groups.map(([title, items]) => `<small>${title}</small>${items.map(([id, label]) => `<a href="#${id}" title="${label}" aria-label="${label}">${icon(id)}<span>${label}</span></a>`).join("")}`).join("")}</nav><div class="sideFoot">${icon("access")}<span>Atlas Ops · ${esc(user.tenant || "多云运维")}</span></div></aside>
 <button id="shade" aria-label="收起导航" hidden></button>
 <main><header class="topbar"><div class="row">${tool("menu", "切换导航", "fold")}<div class="crumb"><span id="groupTitle"></span><i>/</i><b id="screenTitle"></b></div></div>
 <div class="tools"><button id="quickFind" aria-label="快速搜索">${icon("search")}<span>搜索功能与资源</span><kbd>⌘ / Ctrl K</kbd></button>
 ${catalog.live ? '<a href="#inventory" class="badge bad">云端执行已开启</a>' : ""}
 <button title="检查平台就绪状态" id="platformState" class="statusBtn"><i></i><span>检查中</span></button>
 <a id="ticketBell" class="iconBtn" href="#messages" aria-label="消息中心">${icon("monitor")}<b></b></a>
 ${tool("theme", "切换主题", "moon")}
 <div class="identity"><strong>${esc(user.name[0].toUpperCase())}</strong><span>${esc(user.name)}<small>${user.admin ? "管理员" : "成员"}</small></span></div>${tool("logout", "退出登录", "exit")}</div></header><div class="stack" id="page"></div></main>`;
  $("#menu").setAttribute("aria-controls", "sidebar");
  const mobile = () => window.matchMedia?.("(max-width: 760px)").matches;
  const drawer = (open) => {
    root.classList.toggle("drawer", open);
    $("#shade").hidden = !open;
    $("main").inert = open;
    $("#menu").setAttribute(
      "aria-expanded",
      String(mobile() ? open : !root.classList.contains("folded")),
    );
  };
  root.classList.toggle("folded", pref("fold") === "yes");
  drawer(false);
  $("#menu").onclick = () => {
    if (mobile()) {
      drawer(!root.classList.contains("drawer"));
      $("nav a.active")?.focus();
      return;
    }
    pref("fold", root.classList.toggle("folded") ? "yes" : "no");
    drawer(false);
  };
  $("#shade").onclick = () => drawer(false);
  $("#sidebar").onclick = (e) => {
    if (e.target.closest("a")) drawer(false);
  };
  window
    .matchMedia?.("(max-width: 760px)")
    .addEventListener("change", () => drawer(false));
  function theme() {
    const night = root.dataset.theme === "night";
    const label = night ? "切换到浅色模式" : "切换到深色模式";
    $("#theme").innerHTML = icon(night ? "sun" : "moon");
    $("#theme").title = label;
    $("#theme").setAttribute("aria-label", label);
  }
  theme();
  $("#theme").onclick = () => {
    root.dataset.theme = root.dataset.theme === "night" ? "day" : "night";
    pref("theme", root.dataset.theme);
    theme();
  };
  $("#quickFind").onclick = () => quickFind(routes);
  document.onkeydown = (e) => {
    if (e.key === "Escape" && root.classList.contains("drawer")) drawer(false);
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      drawer(false);
      quickFind(routes);
    }
  };
  async function checkState(clicked = false) {
    const node = $("#platformState");
    node.disabled = true;
    try {
      const res = await fetch("/ready");
      const healthy = res.ok && (await res.json()).ready === true;
      node.title =
        "平台就绪检查 · " +
        new Date().toLocaleTimeString("zh-CN", { hour12: false }) +
        " · 点击复查";
      node.dataset.state = healthy ? "up" : "down";
      $("span", node).textContent = healthy ? "平台就绪" : "未就绪";
      if (clicked)
        notify(
          healthy
            ? "平台内部服务已就绪，外部云与集群需单独检查。"
            : "平台依赖未就绪，请检查存储、服务及 Worker。",
        );
    } catch {
      node.title = "无法连接平台，点击重试";
      node.dataset.state = "unknown";
      $("span", node).textContent = "状态未知";
      if (clicked) notify("暂时无法读取就绪状态");
    } finally {
      node.disabled = false;
    }
  }
  $("#platformState").onclick = () => checkState(true);
  checkState();
  updateBell();
  window.setInterval(() => {
    if (
      document.visibilityState === "visible" &&
      !$("#platformState")?.disabled
    )
      checkState();
    if (document.visibilityState === "visible") updateBell();
  }, 60000);
  return (id) => {
    drawer(false);
    const active = { discover: "inventory", agents: "accounts" }[id] || id;
    const group = groups.find(([, items]) => items.some(([k]) => k === active));
    const label = routes.find(([k]) => k === active)?.[1] || "运维工作台";
    $("#screenTitle").textContent = label;
    $("#groupTitle").textContent = group?.[0] || "工作空间";
    document.title = label + " · Atlas Ops";
    $("#page").dataset.screen = active;
    all("nav a").forEach((a) => {
      if (a.hash === "#" + active) {
        a.classList.add("active");
        a.setAttribute("aria-current", "page");
      } else {
        a.classList.remove("active");
        a.removeAttribute("aria-current");
      }
    });
  };
}
