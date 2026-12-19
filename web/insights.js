import { $, api, modal, esc, date, table, badge } from "./base.js";
export const strip = (items) =>
  `<section class="summaryStrip card">${items.map(([title, value, hint, alert]) => `<div><small>${esc(title)}</small><strong class="${alert ? "hot" : ""}">${esc(value)}</strong><small>${esc(hint)}</small></div>`).join("")}</section>`;
export function usage(value, limit) {
  if (value == null) return "—";
  return `<span class="usage ${value >= limit ? "hot" : ""}" title="阈值 ${limit}%">${value}%${value >= limit ? " ↑" : ""}<meter aria-label="使用率" min="0" max="100" value="${value}"></meter></span>`;
}
export async function snapshots(cluster, ns, kind) {
  const log = kind === "PodLog";
  modal(
    log ? "容器日志快照" : kind + " · 资源快照",
    `<small>${esc(cluster)} / ${esc(ns)} · 过去 24 小时 · ${log ? "手动保存，最多 10 份" : "按访问记录，最多 48 份，每份展示前 100 个对象"}</small><div id="snapshotRows">读取中…</div>`,
  );
  const box = $("#snapshotRows");
  try {
    const rows = await api(
      "cluster/history/" +
        encodeURIComponent(cluster) +
        "?" +
        new URLSearchParams({ ns, kind }),
    );
    box.innerHTML =
      rows
        .map(
          (r) =>
            `<details class="snapshot"><summary>${date(r.at)}　${log ? esc(r.pod + " / " + r.container + (r.previous ? " · 上次运行" : "")) : esc(r.total + " 个对象") + "　" + badge(r.issues + " 需关注", r.issues ? "bad" : "") + (kind === "Pod" ? "　重启 " + r.restarts + " 次" : "")}</summary>${
              log
                ? `<pre>${esc(r.text || "空日志")}</pre>`
                : table(
                    ["名称", "状态"],
                    r.objects.map((x) => [esc(x.name), esc(x.status)]),
                  )
            }</details>`,
        )
        .join("") ||
      "暂无快照。" + (log ? "请在容器日志窗口点击「采集并保存」。" : "");
  } catch (e) {
    box.textContent = e.message;
  }
}
