import { $, all, api, esc, badge, btn } from "./base.js";

const kinds = [
  "Deployment",
  "StatefulSet",
  "DaemonSet",
  "Pod",
  "Service",
  "Ingress",
];
export async function panorama(box, base, current, open) {
  box.innerHTML =
    '<h2>名称空间全景</h2><p role="status">正在读取工作负载与网络…</p>';
  const results = await Promise.allSettled(kinds.map((k) => api(base + k)));
  if (!current()) return;
  const sections = results.map((r, i) => ({
    kind: kinds[i],
    rows: r.status === "fulfilled" ? r.value : null,
    error: r.reason?.message,
  }));
  const rows = sections.flatMap((s) => s.rows || []);
  const failed = sections.filter((s) => !s.rows);
  const issues = rows.filter((r) => r.attention).length;
  const pods = sections.find((s) => s.kind === "Pod").rows;
  box.innerHTML = `<div class="between"><h2>名称空间全景</h2><small>读取于 ${new Date().toLocaleTimeString("zh-CN")}</small></div>
 ${failed.length ? '<div class="note" role="status">有 ' + failed.length + " 类资源无法读取。统计仅包含可见对象。</div>" : ""}
 <div class="mapStats">${[
   ["可见对象", failed.length === kinds.length ? "—" : rows.length],
   [
     "需要关注",
     failed.length >= 4 && sections.slice(0, 4).every((s) => !s.rows)
       ? "—"
       : issues,
   ],
   ["Pod 累计重启", pods ? pods.reduce((n, r) => n + r.restarts, 0) : "—"],
 ]
   .map(([title, v]) => `<div><small>${title}</small><b>${v}</b></div>`)
   .join("")}</div>
 <div class="row"><input type="search" id="mapSearch" placeholder="搜索名称、标签或镜像" aria-label="全景搜索"><label class="check"><input type="checkbox" id="issuesOnly">仅看异常</label>${btn("刷新全景", "mapRefresh")}</div>
 <small>副本不足、状态未知或 Pod 未就绪时提示关注。网络对象仅展示配置。</small>
 <div class="mapGrid" id="mapGrid"></div>`;
  $("#mapRefresh", box).onclick = () => open("Panorama");
  function draw() {
    const q = $("#mapSearch", box).value.trim().toLowerCase();
    const issuesOnly = $("#issuesOnly", box).checked;
    $("#mapGrid", box).innerHTML = sections
      .map(({ kind, rows, error }, idx) => {
        if (!rows)
          return `<article><h3>${kind}</h3><p>${esc(error || "读取失败")}</p></article>`;
        const matches = rows
          .map((r, index) => ({ r, index }))
          .filter(
            ({ r }) =>
              (!issuesOnly || r.attention) &&
              JSON.stringify([r.name, r.labels, r.containers])
                .toLowerCase()
                .includes(q),
          )
          .sort((a, b) => Number(b.r.attention) - Number(a.r.attention));
        return `<article><div class="between"><h3>${kind}</h3>${badge(matches.length + " / " + rows.length)}</div>
   ${matches.map(({ r, index }) => `<button class="mapObject" data-section="${idx}" data-item="${index}"><span>${esc(r.name)}</span>${badge(["Deployment", "StatefulSet"].includes(kind) && r.replicas === 0 ? "已缩至零" : r.status, r.attention ? "bad" : "")}<small>${esc(kind === "Pod" ? "累计重启 " + r.restarts : r.message || r.containers.map((c) => c.image).join(", "))}</small></button>`).join("") || "<small>" + (rows.length ? "没有匹配项" : "暂无可见对象") + "</small>"}</article>`;
      })
      .join("");
    for (const b of all(".mapObject", box))
      b.onclick = () => {
        if (current()) {
          const s = sections[b.dataset.section];
          open(s.kind, s.rows[b.dataset.item].name);
        }
      };
  }
  $("#mapSearch", box).oninput = draw;
  $("#issuesOnly", box).onchange = draw;
  draw();
}
