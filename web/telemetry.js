import { $, esc, date, options, table, badge, btn, api } from "./base.js";

const fmt = (n) =>
  Number.isFinite(n)
    ? n.toLocaleString("zh-CN", { maximumFractionDigits: 2 })
    : "—";
const clock = (t) =>
  new Date(t * 1000).toLocaleTimeString("zh-CN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
  });
export function plot(title, unit, points, color = "blue", gap = 150) {
  const valid = points.filter((p) => Number.isFinite(p.value));
  if (!valid.length)
    return `<article class="card signal"><h3>${esc(title)}</h3><p class="empty">等待有效采样</p></article>`;
  const end = points.at(-1).at,
    start = points[0].at,
    peak = Math.max(...valid.map((p) => p.value)),
    max = Math.max(0.01, peak * 1.1),
    avg = valid.reduce((s, p) => s + p.value, 0) / valid.length;
  const x = (p) =>
      end === start ? 350 : 48 + (302 * (p.at - start)) / (end - start),
    y = (p) => 98 - (88 * p.value) / max;
  const line = valid
    .map(
      (p, i) =>
        (i && p.at - valid[i - 1].at <= gap ? "L" : "M") + x(p) + " " + y(p),
    )
    .join(" ");
  return `<article class="card signal ${color}"><div class="between"><h3>${esc(title)}</h3><strong>${fmt(points.at(-1).value)} <small>${esc(unit)}</small></strong></div>
 <svg viewBox="0 0 362 120" role="img" aria-label="${esc(title)}，峰值 ${fmt(peak)} ${esc(unit)}">
 ${[0, 0.5, 1].map((r) => `<path d="M48 ${98 - r * 88}H352" stroke="var(--line)" stroke-dasharray="3 3"/><text x="42" y="${101 - r * 88}" text-anchor="end">${fmt(max * r)}</text>`).join("")}
 <path d="${line}" stroke="currentColor" stroke-width="1.9" fill="none" stroke-linejoin="round"/>
 ${valid.map((p) => `<circle cx="${x(p)}" cy="${y(p)}" r="${valid.length > 70 ? 1.4 : 3}" fill="currentColor"><title>${date(p.at)} · ${fmt(p.value)} ${esc(unit)}</title></circle>`).join("")}
 <text x="48" y="115">${end === start ? "" : clock(start)}</text><text x="350" y="115" text-anchor="end">${clock(end)}</text></svg>
 <small>均值 ${fmt(avg)}　峰值 ${fmt(peak)}　${valid.length} 次采样</small></article>`;
}
const scale = {
  n: 1e-9,
  u: 1e-6,
  m: 0.001,
  "": 1,
  Ki: 1024,
  Mi: 1048576,
  Gi: 1073741824,
  Ti: 1099511627776,
  K: 1e3,
  M: 1e6,
  G: 1e9,
};
export function amount(v, memory = false) {
  const m = /^([0-9.]+)([a-zA-Z]*)$/.exec(v);
  return m ? (Number(m[1]) * scale[m[2]]) / (memory ? 1048576 : 0.001) : NaN;
}
function sum(nodes, key) {
  if (!nodes?.length || nodes.some((n) => n[key] == null)) return NaN;
  return nodes.reduce(
    (s, n) =>
      s +
      (["cpu", "memory"].includes(key)
        ? amount(n[key], key === "memory")
        : Number(n[key])),
    0,
  );
}
function series(data, minutes, node) {
  const end = Date.now() / 1000;
  const rows = (data.history || [])
    .filter((p) => p.at >= end - minutes * 60)
    .reverse();
  return rows.map((p, i) => {
    const nodes = p.capacity
      ? []
      : (p.nodeSamples || []).filter((n) => !node || n.name === node);
    const prev = rows[i - 1],
      previous = prev?.nodeSamples?.filter((n) => !node || n.name === node);
    const rate = (k) => {
      const diff = sum(nodes, k) - sum(previous, k),
        dt = p.at - prev?.at;
      return dt > 5 &&
        dt < 150 &&
        diff >= 0 &&
        nodes.length === previous?.length
        ? diff / dt / 1024
        : NaN;
    };
    return {
      at: p.at,
      cpu: sum(nodes, "cpu"),
      memory: sum(nodes, "memory"),
      rx: rate("rx"),
      tx: rate("tx"),
      fs: (100 * sum(nodes, "used")) / sum(nodes, "size"),
      calls: p.services ? p.calls : null,
      errors: p.calls ? (100 * p.errors) / p.calls : null,
    };
  });
}
function ranking(data, ns, key) {
  const pods =
    data.pods
      ?.filter((p) => !ns || p.namespace === ns)
      .sort((a, b) => b[key] - a[key])
      .slice(0, 10) || [];
  const max = pods[0]?.[key] || 1;
  return (
    pods
      .map(
        (p) =>
          `<div class="podRank"><span title="${esc(p.namespace + "/" + p.name)}">${esc(p.namespace + "/" + p.name)}</span><meter max="${max}" value="${p[key]}"></meter><b>${fmt(p[key])}</b></div>`,
      )
      .join("") || '<p class="empty">没有可用的 Pod 采样</p>'
  );
}
export function clusterBoard(box, data, alias, reload) {
  const { nodes, services, pods, probe, history = [] } = data;
  const names = [...new Set((pods || []).map((p) => p.namespace))].sort();
  const collectors = (pods || []).filter(
    (p) => p.namespace === "atlas-observe" && p.name.startsWith("atlas-otel-"),
  );
  const online = services != null;
  const state = !online
    ? "指标端点不可达"
    : data.unrecognized
      ? "指标格式未识别"
      : services.length
        ? "已收到业务 Span"
        : "等待业务上报";
  const calls = services?.reduce((s, r) => s + r.calls, 0);
  const latest = history[0];
  box.innerHTML = `<div class="card between monitorBar"><div><b>${esc(alias)}</b>　${badge(data.capacity ? "仅容量" : nodes?.length ? (data.source === "kubelet" ? "Kubelet" : "Metrics API") : "节点不可用", nodes?.length && !data.capacity ? "ok" : "bad")}　<small>${latest ? "最近采样 " + date(latest.at) : "暂无历史"}</small></div><div class="row"><select id="nodePick" aria-label="节点">${options({ "": "全部节点", ...Object.fromEntries((nodes || []).map((n) => [n.name, n.name])) })}</select><select id="windowPick" aria-label="趋势范围">${options({ 15: "近 15 分钟", 60: "近 1 小时", 180: "近 3 小时" }, "60")}</select><select id="livePick" aria-label="自动刷新">${options({ 0: "手动刷新", 30: "30 秒刷新", 60: "每分钟刷新" }, "60")}</select><a href="#cluster/${encodeURIComponent(alias)}">管理集群</a></div></div>
 <section class="card between"><div><b>atlas-observe / atlas-otel</b>　${badge(online ? "采集端可达" : "端点不可达", online ? "ok" : "bad")}　${badge(state)}<br><small>${collectors.map((p) => esc(p.name) + " · CPU " + fmt(p.cpu) + " m · 内存 " + fmt(p.memory) + " MiB").join(" / ") || "OTLP 4317 / 4318 · 指标端口 8889"}</small></div><button id="showApm">应用诊断 ↓</button></section>
 ${nodes?.length > 100 ? "<small>历史曲线仅包含各次采样的前 100 个节点，节点明细显示本次完整结果。</small>" : ""}
 <div class="metrics">${[
   ["节点", nodes?.length],
   ["有采样的 Pod", data.podCount],
   ["上报服务", services?.length],
   ["业务 Span", calls],
 ]
   .map(
     ([k, v]) =>
       `<div class="card metric"><span>${k}</span><b>${fmt(v)}</b></div>`,
   )
   .join("")}</div>
 <div class="between"><h2>节点性能</h2><small>后台约每分钟采集 · 缺失时段断开显示</small></div>
 ${data.capacity || !nodes?.length ? '<div class="note">本次没有实时用量，请检查 Metrics API 和节点摘要访问权限。可分配容量不计入趋势。</div>' : ""}
 <div class="signalGrid" id="nodeGraphs"></div>
 <details class="card"><summary>节点明细 · ${data.capacity ? "可分配容量" : "最近用量"}</summary>${table(
   ["节点", "CPU (m)", "内存 (MiB)", data.capacity ? "Ready" : "采样时间"],
   (nodes || []).map((n) => [
     esc(n.name),
     fmt(amount(n.cpu)),
     fmt(amount(n.memory, true)),
     esc(n.timestamp),
   ]),
 )}</details>
 <div class="between"><h2>Pod 资源排行</h2><select id="podScope" aria-label="Pod 命名空间">${options({ "": "全部命名空间", ...Object.fromEntries(names.map((n) => [n, n])) })}</select></div>
 ${pods == null ? '<div class="note">未读取到 Pod 指标，请检查 Pod Metrics API 或节点摘要权限。</div>' : data.podCount > 1000 ? "<small>仅统计 CPU 最高的 1000 个 Pod</small>" : ""}
 <div class="signalGrid" id="podGraphs"></div>
 <section class="card stack" id="apmPanel"><div class="between"><h2>应用性能 · OpenTelemetry</h2><div class="row">${badge(state, services?.length ? "ok" : "")}${btn(online ? "更新采集端" : "安装 / 检查采集端", "installApm")}</div></div>
 ${probe ? `<small>诊断通路已验证 · ${probe.calls} 条测试 Span，未计入业务统计</small>` : ""}
 ${!online ? '<div class="note">无法读取 atlas-observe / atlas-otel 的 8889 端口，请检查服务端点、Pod 就绪状态及 services/proxy 权限。</div>' : !services.length ? '<div class="note">采集器已响应。业务应用需接入 OpenTelemetry SDK 或自动插桩，并产生请求。配置 OTEL_SERVICE_NAME 和 OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf，设置 OTEL_EXPORTER_OTLP_ENDPOINT=http://atlas-otel.atlas-observe.svc:4318 后检查应用导出日志。</div>' : ""}
 <div id="apmGraphs" class="signalGrid"></div>
 ${table(
   ["服务", "累积 Span", "错误", "错误率", "平均耗时"],
   (services || []).map((s) => [
     esc(s.service),
     fmt(s.calls),
     fmt(s.errors),
     s.calls ? fmt((100 * s.errors) / s.calls) + "%" : "—",
     s.ms == null ? "—" : fmt(s.ms) + " ms",
   ]),
   state,
 )}
 <small>累计值会随采集器重启或指标过期重置。Span 数不等同于 HTTP 请求数。</small></section>
 <details class="card"><summary>采样记录 · ${history.length} 条</summary>${table(
   ["采样时间", "节点", "Pod", "服务", "业务 Span", "错误"],
   history.map((p) => [
     date(p.at),
     ...["nodes", "podCount", "services", "calls", "errors"].map((k) =>
       fmt(p[k]),
     ),
   ]),
 )}</details>`;
  const find = (q) => $(q, box);
  find("#showApm").onclick = () =>
    find("#apmPanel").scrollIntoView({ block: "center" });
  function draw() {
    const rows = series(
      data,
      Number(find("#windowPick").value),
      find("#nodePick").value,
    );
    const graph = ([k, title, unit, c]) =>
      plot(
        title,
        unit,
        rows.map((r) => ({ at: r.at, value: r[k] })),
        c,
      );
    find("#nodeGraphs").innerHTML = [
      ["cpu", "CPU 用量", "m"],
      ["memory", "内存工作集", "MiB", "green"],
      ["rx", "网络接收", "KiB/s", "green"],
      ["tx", "网络发送", "KiB/s"],
      ["fs", "文件系统使用率", "%", "gold"],
    ]
      .filter(
        ([k]) =>
          ["cpu", "memory"].includes(k) ||
          rows.some((r) => Number.isFinite(r[k])),
      )
      .map(graph)
      .join("");
    find("#apmGraphs").innerHTML = rows.some((r) => r.calls != null)
      ? [
          ["calls", "累计 Span", "次"],
          ["errors", "累计错误率", "%", "gold"],
        ]
          .map(graph)
          .join("")
      : "";
  }
  function ranks() {
    find("#podGraphs").innerHTML = [
      ["cpu", "CPU · m"],
      ["memory", "内存 · MiB"],
    ]
      .map(
        ([k, t]) =>
          `<div class="card stack"><h3>${t}　Top 10</h3>${ranking(data, find("#podScope").value, k)}</div>`,
      )
      .join("");
  }
  const controls = ["#nodePick", "#windowPick", "#podScope", "#livePick"];
  function refresh() {
    const wait = Number(find("#livePick").value);
    if (!wait) return;
    const marker = find("#livePick");
    const timer = window.setTimeout(async () => {
      if (!marker.isConnected) return;
      if (document.hidden) {
        refresh();
        return;
      }
      try {
        const next = await reload();
        if (!marker.isConnected) return;
        const values = controls.map((q) => find(q).value);
        clusterBoard(box, next, alias, reload);
        controls.forEach((q, i) => {
          if ([...find(q).options].some((o) => o.value === values[i]))
            find(q).value = values[i];
        });
        controls.forEach((q) => find(q).onchange());
      } catch {
        if (marker.isConnected) {
          marker.title = "刷新失败，将自动重试";
          find(".monitorBar small").textContent = "刷新失败 · 保留上次数据";
          refresh();
        }
      }
    }, wait * 1000);
    marker.onchange = () => {
      window.clearTimeout(timer);
      refresh();
    };
  }
  find("#nodePick").onchange = find("#windowPick").onchange = draw;
  find("#podScope").onchange = ranks;
  draw();
  ranks();
  refresh();
}
