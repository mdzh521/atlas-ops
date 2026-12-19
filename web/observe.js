import { clusterBoard, plot } from "./telemetry.js";
import { historyView } from "./history.js";
import { charts } from "./machines.js";
import { drill, link, query } from "./projects.js";
import {
  $,
  api,
  badge,
  btn,
  date,
  esc,
  head,
  notify,
  options,
  page,
} from "./base.js";
function hostView(data) {
  const entries = Object.entries(data.samples);
  if (!entries.length)
    return '<div class="card empty">尚无采样。检查主机采集定时器、私网 Worker 版本及健康巡检计划。</div>';
  return entries
    .map(([name, group]) => {
      const last = group.history.at(-1);
      return `<section class="card stack"><div class="between"><h2>${esc(name)}</h2>${badge(date(last.at))}</div><div class="grid">${[
        ["cpu", "CPU（每核 100%）"],
        ["memory", "内存占容器限额"],
      ]
        .map(([key, label]) =>
          plot(
            label,
            "%",
            group.history.map((x) => ({ at: x.at, value: x[key] })),
            key === "cpu" ? "blue" : "green",
            1900,
          ),
        )
        .join(
          "",
        )}</div><details><summary>最近容器日志 · ${data.logs ? group.lines.length + " 行" : "需日志权限"}</summary>${data.logs ? `<pre>${esc(group.lines.join("\n") || "未开启或暂无日志")}</pre>` : ""}</details></section>`;
    })
    .join("");
}
export async function observe(cat, param) {
  const hash = location.hash;
  const focus = await drill();
  const responses = await Promise.allSettled([
    api("cloud/monitor"),
    api("operations/machines"),
    cat.admin ? api("cluster/contexts") : Promise.resolve({ clusters: {} }),
    api("operations/archive-status"),
  ]);
  const archive = responses[3].value;
  const missing = responses.flatMap((v, i) =>
    v.status === "rejected" ? [["中间件", "机器", "集群", "历史归档"][i]] : [],
  );
  const rows = (responses[0].value || []).filter(focus.matches);
  const machines = (responses[1].value || []).filter(focus.matches);
  const clusters = responses[2].value?.clusters || {};
  if (hash !== location.hash) return;
  const targets = Object.fromEntries(
    rows
      .filter((x) => x.sampled || x.kinds.includes("health") || x.probes.health)
      .map((x) => [
        x.id,
        "主机 · " + x.name + " / " + x.project + " / " + x.environment,
      ]),
  );
  for (const m of machines)
    targets["m-" + m.id] =
      "机器 · " + m.name + " / " + m.project + " / " + m.environment;
  for (const key of Object.keys(clusters))
    if (focus.matches(clusters[key])) targets["k-" + key] = "集群 · " + key;
  if (missing.length)
    focus.bar += `<div class="note">${missing.join("、")}数据暂不可用，请稍后刷新。</div>`;
  const selected = decodeURIComponent(param || "");
  if (selected && !Object.hasOwn(targets, selected)) {
    page(
      head("监控中心") +
        focus.bar +
        `<div class="card empty">该对象不可用或不在当前范围。<a class="link" href="${link("observe", focus.values)}">重新选择监控对象</a></div>`,
    );
    return;
  }
  const first = Object.hasOwn(targets, selected)
    ? selected
    : Object.keys(targets).find((k) => k.startsWith("k-")) ||
      Object.keys(targets)[0];
  const cluster = first?.startsWith("k-");
  const days =
    !cluster &&
    ["7", "30", ...(archive?.enabled ? ["90"] : [])].includes(
      query().get("days"),
    )
      ? query().get("days")
      : "1";
  page(
    head(
      "监控中心",
      cluster
        ? "集群性能、Pod 资源和应用诊断"
        : "机器与中间件指标保留 30 天，可选长期归档。",
      `<a class="button" href="${link("monitor", focus.values)}">巡检与告警</a>`,
    ) +
      (!cluster && archive?.enabled
        ? `<div class="card">历史归档 · ${archive.available ? "在线" : "连接异常，短期查询仍可用"} · 从启用时开始采集${cat.admin ? ` · 待同步 ${Number(archive.pending)} 条 · 已同步 ${Number(archive.exported)} 条 · 过期 ${Number(archive.expired)} 条` : ""}</div>`
        : "") +
      focus.bar +
      (Object.keys(targets).filter((k) => k.startsWith("k-")).length > 1
        ? `<nav class="namespaceTabs" aria-label="集群监控">${Object.keys(
            targets,
          )
            .filter((k) => k.startsWith("k-"))
            .map(
              (k) =>
                `<a class="button" aria-current="${first === k}" href="${link("observe/" + encodeURIComponent(k), focus.values)}">${esc(targets[k])}</a>`,
            )
            .join("")}</nav>`
        : "") +
      (first
        ? `<div class="row card"><select id="source" aria-label="监控对象">${options(targets, first)}</select>${cluster ? "" : `<select id="metricRange" aria-label="指标时间范围">${options({ 1: "最近 24 小时", 7: "最近 7 天", 30: "最近 30 天", ...(archive?.enabled ? { 90: "90 天 · 归档" } : {}) }, days)}</select>`}${btn("刷新", "sampleRefresh")}</div><div id="signals" class="stack"></div>`
        : '<section class="card empty"><h2>暂无监控对象</h2><p>通过 VPC Worker 部署带采集端的中间件，或由管理员接入 Kubernetes 集群。</p><a class="button" href="#new/server">创建服务器</a></section>'),
  );
  if (!first) return;
  const box = $("#signals");
  if (!cluster)
    $("#metricRange").onchange = (e) =>
      (location.hash = link("observe/" + encodeURIComponent(first), {
        ...focus.values,
        days: e.target.value,
      }));
  const machine = first.startsWith("m-");
  const path = machine
    ? "operations/machines/" + first.slice(2)
    : cluster
      ? "cluster/observe/" + encodeURIComponent(first.slice(2))
      : "cloud/telemetry/" + first;
  $("#source").onchange = (e) =>
    (location.hash = link(
      "observe/" + encodeURIComponent(e.target.value),
      focus.values,
    ));
  $("#sampleRefresh").onclick = () => observe(cat, encodeURIComponent(first));
  box.textContent = "正在读取采样…";
  if (days !== "1") {
    const data = await api(
      "operations/trends/" +
        (machine ? "machine/" + first.slice(2) : "middleware/" + first) +
        "?days=" +
        days,
    );
    if (box.isConnected) box.innerHTML = historyView(data, machine);
    return;
  }
  const data = await api(path);
  if (!box.isConnected) return;
  if (machine) {
    const f = data.samples.at(-1);
    box.innerHTML = `<div class="between"><h2>${esc(data.name)} · ${data.samples.length} 次采样</h2><div class="row"><a href="#machines/${data.id}">查看机器与事件</a>${data.canLogs ? `<a href="#logs/${data.id}">查询日志</a>` : ""}</div></div>${f ? `<small>${esc(f.hostname)} · 最新采样 ${date(f.at)} · ${esc(f.system)}</small>${charts(data.samples)}` : '<div class="empty">24 小时内未收到机器样本</div>'}`;
    return;
  }
  if (!cluster) {
    box.innerHTML = hostView(data);
    return;
  }
  clusterBoard(box, data, first.slice(2), () => api(path));
  box.onclick = async (e) => {
    if (e.target.id !== "installApm") return;
    if (
      !confirm(
        "向 " +
          first.slice(2) +
          " 的 atlas-observe 名称空间部署 OpenTelemetry 并开放集群内 OTLP 接收端口？",
      )
    )
      return;
    e.target.disabled = true;
    try {
      await api(path, {});
      notify("已提交安装。Pod 就绪后刷新查看。");
    } finally {
      e.target.disabled = false;
    }
  };
}
