import { strip, snapshots } from "./insights.js";
import {
  $,
  all,
  api,
  head,
  esc,
  date,
  table,
  page,
  select,
  read,
  field,
  btn,
} from "./base.js";
import { logs as podLogs } from "./workloads.js";
export async function logs(cat, key = "") {
  const type =
    key === "kube" ? "kube" : key.startsWith("app-") ? "middleware" : "machine";
  const hash = location.hash;
  page(
    head(
      "日志中心",
      "按授权范围查询。快照时间为采集时间，日志内容可能包含敏感信息。",
    ) +
      `<div class="row">${[
        ["machine", "机器", ""],
        ["middleware", "中间件", "app-"],
        ["kube", "Kubernetes", "kube"],
      ]
        .map(
          ([id, label, v]) =>
            `<a class="button ${type === id ? "primary" : ""}" href="#logs${v ? "/" + v : ""}">${label}</a>`,
        )
        .join(
          "",
        )}</div><section class="stack card" id="searchLogs">正在读取来源…</section><div id="result"></div>`,
  );
  const box = $("#searchLogs"),
    out = $("#result");
  if (type === "kube") {
    const contexts = Object.keys((await api("cluster/contexts")).clusters);
    if (!contexts.length) {
      box.textContent = "暂无可见集群";
      return;
    }
    box.innerHTML = `<form id="pods" class="row">${select("context", "集群", contexts)}${field("ns", "命名空间", "default", "text", "required maxlength=63")}<button class="primary">查找 Pod</button>${btn("历史快照", "logSnapshots")}</form>`;
    $("#logSnapshots", box).onclick = () => {
      const { context, ns } = read($("#pods", box));
      return snapshots(context, ns, "PodLog");
    };
    $("#pods", box).onsubmit = async (e) => {
      e.preventDefault();
      const q = read(e.target);
      if (!/^[a-z0-9][a-z0-9-]*$/.test(q.ns)) throw Error("命名空间格式错误");
      const base =
        "cluster/" + encodeURIComponent(q.context) + "/" + q.ns + "/";
      out.textContent = "";
      const pods = await api(base + "Pod");
      out.innerHTML = table(
        ["Pod", "运行状态", "节点 / 重启", "容器", "操作"],
        pods.map((p, i) => [
          esc(p.name),
          esc(p.status),
          esc(p.node || "—") + " / " + p.restarts,
          esc(p.containers.map((x) => x.name).join(", ")),
          btn("读取日志", "pod" + i),
        ]),
      );
      pods.forEach(
        (p, i) => ($("#pod" + i, out).onclick = () => podLogs(base, p)),
      );
    };
    return;
  }
  const archive = await api("operations/archive-status").catch(() => null);
  const host = type === "machine",
    items = (await api(host ? "operations/machines" : "cloud/monitor")).filter(
      (x) => x.canLogs && (host || x.sampled),
    );
  if (!box.isConnected || hash !== location.hash) return;
  const target = key.replace(/^app-/, "");
  if (!items.length || (target && !items.some((x) => x.id === target))) {
    box.textContent = "没有可查询的来源，请检查采集状态与日志授权。";
    return;
  }
  box.innerHTML = `<small>${host ? "保留最近 7 天的增量采样，未开启采集的机器没有新日志。" : "中间件日志保留 7 天，为定期采集的日志尾部快照，同页相同组件的重复行仅展示一次。"}${archive?.enabled ? " 30 天归档从启用后开始记录，" + (archive.available ? "最新数据可能有延迟。" : "当前暂不可用。") : ""}</small><form class="row" id="logQuery">${select("key", "来源", Object.fromEntries(items.map((x) => [x.id, [x.project, x.environment, x.name, x.id.slice(0, 6)].join(" / ")])), target)}${select("minutes", "最近", { 15: "15 分钟", 60: "1 小时", 360: "6 小时", 1440: "24 小时", 4320: "3 天", 10080: "7 天", ...(archive?.enabled ? { 43200: "30 天 · 归档" } : {}) }, "60")}${host ? "" : field("component", "组件全名（可选）")}${select("level", "级别", { "": "全部", error: "错误", warn: "警告", info: "信息", debug: "调试", other: "未识别" })}${field("text", "关键词", "", "search", "maxlength=100")}<button class="primary">查询</button></form>`;
  box.insertAdjacentHTML(
    "beforeend",
    "<small>级别按日志中的首个英文级别词推断，统计仅含当前页。</small>",
  );
  let version = 0;
  async function search(q) {
    const current = ++version;
    out.textContent = "读取中…";
    let r;
    try {
      r = await api("operations/logs", q);
    } catch (err) {
      if (current === version) out.textContent = err.message;
      return;
    }
    if (version !== current) return;
    const count = (level) => r.rows.filter((x) => x.level === level).length;
    out.innerHTML =
      strip([
        [
          "本页日志",
          r.rows.length,
          r.before ? "可加载更早记录" : "已到查询范围末尾",
        ],
        ["错误", count("error"), "ERROR / FATAL", count("error")],
        ["警告", count("warn"), "WARN / WARNING", count("warn")],
        [
          "信息 / 调试",
          count("info") + " / " + count("debug"),
          count("other") + " 未识别",
        ],
      ]) +
      table(
        ["采集时间", "级别", "组件", "内容"],
        r.rows.map((x) => [
          date(x.at),
          esc(x.level.toUpperCase()),
          esc(x.component),
          `<code>${esc(x.text)}</code>`,
        ]),
        "当前时间范围没有匹配的日志",
      ) +
      (r.before ? btn("更早的记录", "older") : "");
    if (r.before)
      $("#older", out).onclick = () => search({ ...q, before: r.before });
  }
  const form = $("#logQuery", box);
  all("input,select", form).forEach(
    (x) =>
      (x.oninput = () => {
        version++;
        out.textContent = "";
      }),
  );
  form.onsubmit = async (e) => {
    e.preventDefault();
    const q = read(form);
    await search({ ...q, minutes: Number(q.minutes), source: type });
  };
}
