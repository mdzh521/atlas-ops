import {
  $,
  all,
  esc,
  date,
  badge,
  btn,
  clouds,
  cats,
  options,
  page,
  table,
} from "./base.js";
import { icon, landscape } from "./visual.js";
import { triage } from "./machines.js";
import { startView, viewBar, bindViews } from "./views.js";
import { dataset, link, scope } from "./projects.js";
const colors = ["#3067ff", "#00adad", "#815be5", "#ee963c", "#429ada"];
function composition(rows) {
  let offset = 0;
  const parts = Object.entries(cats).map(([key, label], i) => {
    const n = rows.filter((x) => x.category === key).length;
    const percentage = (100 * n) / (rows.length || 1);
    const arc = `<circle cx="60" cy="60" r="50" pathLength="100" stroke="${colors[i]}" stroke-dasharray="${percentage} 100" stroke-dashoffset="${-offset}"/>`;
    offset += percentage;
    return { n, arc, label, color: colors[i], key };
  });
  return `<section class="card stack"><div class="between"><h2>资源构成</h2><small>按产品类型</small></div><div class="composition"><svg viewBox="0 0 120 120" role="img" aria-label="资源记录 ${rows.length} 条"><g transform="rotate(-90 60 60)" fill="none" stroke-width="14"><circle cx="60" cy="60" r="50" stroke="#eaf0f8"/>${parts.map((p) => p.arc).join("")}</g><text x="60" y="60" text-anchor="middle" font-size="21" font-weight="650" fill="#142339">${rows.length}</text><text x="60" y="77" font-size="10" text-anchor="middle" fill="#53657b">资源记录</text></svg><div>${parts.map((p) => `<div class="between"><span><svg width="10" height="10"><circle cx="5" cy="5" r="5" fill="${p.color}"/></svg>　${p.label}</span><b>${p.n}</b></div>`).join("")}</div></div></section>`;
}
function activity(rows, at, values) {
  const week = values.period === "7d";
  const size = week ? 7 : 24,
    step = 600 / size,
    seconds = week ? 86400 : 3600;
  const hours = Array.from({ length: size }, () => [0, 0]);
  for (const x of rows)
    for (const [i, n, f] of week ? x.week : x.jobs) {
      hours[size - 1 - i][0] += n;
      hours[size - 1 - i][1] += f;
    }
  const peak = Math.max(1, ...hours.map((x) => x[0]));
  const total = hours.reduce((sum, [n]) => sum + n, 0);
  const failed = hours.reduce((sum, [, n]) => sum + n, 0);
  const marks = hours.map(([n], i) => [
    step * (i + 0.5),
    138 - (n * 119) / peak,
  ]);
  const trace = marks
    .map(([x, y], i) => (i ? "L" : "M") + x + " " + y)
    .join(" ");
  return `<section class="card stack"><div class="between"><h2>云任务趋势</h2><div class="period"><a href="${link("home", { ...values, period: "" })}" aria-current="${!week}">24 小时</a><a href="${link("home", { ...values, period: "7d" })}" aria-current="${week}">7 天</a></div><small>${total} 次提交　${badge(failed + " 次失败", failed ? "bad" : "")}</small></div>
 <svg class="activity" viewBox="0 0 600 166" role="img" aria-label="每${week ? "日" : "小时"}任务提交量，红色表示失败">
 ${[0, 1, 2, 3].map((i) => `<line x1="0" x2="600" y1="${12 + i * 42}" y2="${12 + i * 42}" stroke="#e4ecf4"/>`).join("")}
 <defs><linearGradient id="taskTint" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#397fff" stop-opacity=".29"/><stop offset="1" stop-color="#397fff" stop-opacity=".03"/></linearGradient></defs>
 <path d="${trace} L${marks.at(-1)[0]} 138 L${marks[0][0]} 138 Z" fill="url(#taskTint)"/>
 <path d="${trace}" stroke="#397fff" stroke-width="2.6" stroke-linejoin="round" fill="none"/>
 ${hours.map(([n, f], i) => `<g><title>${date(at - (size - i) * seconds)} 起 · ${n} 次提交 · ${f} 次失败</title><rect x="${i * step}" width="${step}" height="139" fill="transparent"/><circle cx="${marks[i][0]}" cy="${marks[i][1]}" r="${n ? 4 : 2}" fill="#397fff"/>${f ? `<circle cx="${marks[i][0]}" cy="${138 - (f * 119) / peak}" r="4" fill="#df4259"/>` : ""}</g>`).join("")}
 ${!total ? '<text x="300" y="81" text-anchor="middle" font-size="15" fill="#53657b">当前范围内暂无任务提交</text>' : ""}
 ${(week ? [7, 6, 5, 4, 3, 2, 1, 0] : [24, 18, 12, 6, 0]).map((x) => `<text x="${600 - x * step}" y="160" text-anchor="${x === size ? "start" : x ? "middle" : "end"}" fill="#53657b" font-size="13">${x ? x + (week ? "天前" : "h 前") : "现在"}</text>`).join("")}</svg></section>`;
}
function comparison(rows, values) {
  const groups = new Map();
  for (const x of rows) {
    const stats = groups.get(x.project) ?? {
      name: x.project,
      resources: 0,
      samples: 0,
      alerts: 0,
      total: 0,
      failed: 0,
    };
    stats.resources++;
    stats.samples += x.sample ? 1 : 0;
    stats.alerts += x.issues.length;
    for (const [, count, fail] of values.period === "7d" ? x.week : x.jobs) {
      stats.total += count;
      stats.failed += fail;
    }
    groups.set(x.project, stats);
  }
  if (groups.size < 2) return "";
  const ordered = [...groups.values()].sort(
    (a, b) =>
      b.alerts - a.alerts ||
      b.failed - a.failed ||
      b.resources - a.resources ||
      a.name.localeCompare(b.name),
  );
  return `<section id="comparison" class="card stack"><div class="between"><h2>项目对比 · ${groups.size}</h2><small>按告警数排序，任务统计为近 ${values.period === "7d" ? "7 天" : "24 小时"}</small></div>${table(
    ["项目", "资源记录", "采样主机", "提交任务", "失败任务", "当前告警"],
    ordered.map((g) => {
      const next = { ...values, project: g.name };
      return [
        `<a class="link" href="${link("home", next)}">${esc(g.name)}</a>`,
        `<a class="link" href="${link("inventory", next)}">${g.resources}</a>`,
        g.samples,
        g.total,
        g.failed,
        `<a href="${link("monitor", { ...next, alerts: "cloud" })}">${badge(g.alerts, g.alerts ? "bad" : "")}</a>`,
      ];
    }),
  )}</section>`;
}
export async function overview(cat) {
  const hash = location.hash;
  const data = await dataset(cat);
  if (hash !== location.hash || startView(data)) return;
  const { rows, projects, values, groups, matches } = scope(data);
  const clusters = Object.entries(data.clusters).filter(([, c]) => matches(c));
  const alarms = rows.filter((x) => x.issues.length);
  const samples = rows
    .filter((x) => x.sample)
    .sort((a, b) => b.sample - a.sample);
  const projectList = Object.fromEntries(projects.map((x) => [x, x]));
  const environments = [
    ...new Set(
      [...data.items, ...data.machines, ...Object.values(data.clusters)]
        .filter(
          (x) =>
            projects.includes(x.project) &&
            (!values.project || x.project === values.project),
        )
        .map((x) => x.environment),
    ),
  ];
  const byCloud = Object.fromEntries(
    Object.entries(clouds).map(([cloud, label]) => {
      const count = data.items.filter(
        (x) => matches(x, true) && x.cloud === cloud,
      ).length;
      return [cloud, label + " · " + count];
    }),
  );
  const filters = [
    [
      "group",
      "全部分组",
      Object.fromEntries(groups.map((g) => [g.id, g.name])),
    ],
    ["project", "全部项目", projectList],
    [
      "environment",
      "全部环境",
      Object.fromEntries(environments.map((e) => [e, e])),
    ],
    ["cloud", "全部云平台", byCloud],
  ];
  const metrics = [
    [
      "资源记录",
      rows.length,
      "已纳管 " +
        rows.filter((r) => r.managed).length +
        " · 预览 " +
        rows.filter((r) => r.state === "preview").length,
      "inventory",
    ],
    [
      "待应用计划",
      rows.filter((x) => x.state === "planned").length,
      "排队或执行中 " +
        rows.filter((x) => ["queued", "running"].includes(x.state)).length,
      "inventory",
    ],
    ["中间件采样主机", samples.length, "近 24 小时收到快照", "observe"],
    [
      "资源告警",
      alarms.reduce((n, x) => n + x.issues.length, 0),
      "涉及 " + alarms.length + " 个资源",
      "monitor",
    ],
  ];
  const target = (x) =>
    `<a class="link" href="${link("inventory/" + x.id, values)}">${esc(x.name)}</a><br><small>${esc(x.project + " / " + x.environment)} · ${clouds[x.cloud]}</small>`;
  const shortcut = link("new", {
    project: values.project,
    environment: values.environment,
    cloud: values.cloud,
  });
  page(
    `<section class="horizon">${landscape("dash")}<div><h1>运维仪表盘</h1><p>${values.project ? esc(values.project) : projects.length + " 个可见项目"}　·　数据更新于 ${date(data.at)}</p></div><div class="row"><a class="button" href="#projects">${icon("projects")}项目分组</a><a class="button primary" href="${shortcut}">＋ 创建与纳管</a></div></section><div class="card filterDeck">` +
      viewBar(data, values) +
      `<div id="dashFilters" class="row">${filters.map(([key, label, items]) => `<select name="${key}" aria-label="${label}">${options({ "": label, ...items, ...(values[key] && !Object.hasOwn(items, values[key]) ? { [values[key]]: values[key] } : {}) }, values[key])}</select>`).join("")}${btn("刷新", "dashRefresh")}<a class="link" href="#home">重置</a></div></div>
 <div class="metrics dashMetrics">${metrics.map(([label, count, sub, route], i) => `<a class="card metric" href="${link(route, { ...values, ...(i === 1 ? { state: "planned" } : route === "monitor" ? { alerts: "cloud" } : {}) })}"><span>${label} ${icon("diag")}</span><i class="metricIcon">${icon(["inventory", "plan", "observe", "monitor"][i])}</i><b class="${i === 3 && count ? "danger" : ""}">${count}</b><small>${sub}</small></a>`).join("")}</div>
 <div class="dashPlots">${activity(rows, data.at, values)}${composition(rows)}</div>
 <div class="fleetDeck">${triage(data, matches, values)}
 ${data.clusterError ? '<div class="note">集群目录暂不可用。</div>' : cat.admin ? `<section class="card stack"><div class="between"><h2>Kubernetes · ${clusters.length} 个接入集群</h2><a class="link" href="#cluster">集群管理 →</a></div>${clusters.map(([key, c]) => `<div class="between clusterLine"><a href="#cluster/${encodeURIComponent(key)}">${icon("cluster")} ${esc(key)} <small>${esc(c.project)} / ${esc(c.environment)}</small></a><a class="link" href="${link("observe/k-" + encodeURIComponent(key), values)}">节点与 APM ↗</a></div>`).join("") || "<small>当前范围没有已接入的集群。</small>"}</section>` : ""}</div>
 ${comparison(rows, values)}<div class="grid"><section class="card stack"><div class="between"><h2>异常资源</h2><a class="link" href="${link("monitor", { ...values, alerts: "cloud" })}">巡检与告警 →</a></div>${table(
   ["资源", "异常"],
   alarms
     .slice(0, 5)
     .map((x) => [target(x), x.issues.map((v) => badge(v, "bad")).join(" ")]),
   "当前范围暂无已报告异常",
 )}</section>
 <section class="card stack"><div class="between"><h2>中间件采样</h2><a class="link" href="${link("observe", values)}">监控中心 →</a></div>${table(
   ["主机", "组件 · CPU / 内存", "详情"],
   samples
     .slice(0, 5)
     .map((x) => [
       target(x),
       x.components
         .map(
           (c) =>
             esc(c.name) +
             " · " +
             (c.cpu == null ? "—" : c.cpu + "%") +
             " / " +
             (c.memory == null ? "—" : c.memory + "%") +
             `<br><small>${date(c.at)}</small>`,
         )
         .join("<br>"),
       `<a class="link" href="${link("observe/" + x.id, values)}">趋势与日志 →</a>`,
     ]),
   "近 24 小时未收到主机采样",
 )}</section></div>
 <section class="card stack"><div class="between"><h2>最近更新</h2><a class="link" href="${link("inventory", values)}">全部资源 →</a></div>${table(
   ["资源", "产品", "状态", "更新时间"],
   rows.slice(0, 6).map((x) => [
     target(x),
     esc(cat.products[x.product].title),
     badge(
       {
         managed: "已纳管",
         queued: "排队中",
         running: "执行中",
         planned: "待应用",
         preview: "预览",
         failed: "失败",
         stale: "需重新计划",
       }[x.state] || x.state,
       x.state === "failed" ? "bad" : "",
     ),
     date(x.updated),
   ]),
   "当前筛选范围没有资源",
 )}</section>
 <div class="row"><a href="${link("new/foundation", { project: values.project, environment: values.environment, cloud: values.cloud })}" class="button">网络基座</a>${Object.entries(
   cats,
 )
   .map(
     ([k, v]) =>
       `<a class="button" href="${link("new/" + k, { project: values.project, environment: values.environment, cloud: values.cloud })}">＋ ${v}</a>`,
   )
   .join("")}</div>`,
  );
  for (const el of all("#dashFilters select"))
    el.onchange = () => {
      const next = { ...values, [el.name]: el.value };
      if (el.name === "group") next.project = "";
      if (["group", "project"].includes(el.name)) next.environment = "";
      location.hash = link("home", next);
    };
  bindViews(data, values, () => overview(cat));
  $("#dashRefresh").onclick = () => overview(cat);
}
