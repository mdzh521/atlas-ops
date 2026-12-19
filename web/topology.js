import { $, all, badge, btn, date, esc, table } from "./base.js";

import { paths } from "./network-tools.js";
export function topology(box, a, r, states, load, adopt) {
  const g = r.topology,
    subs = g.subnets,
    root = r.items[0],
    google = a.cloud === "gcp";
  const status = (s) =>
    badge(states[s.state], s.state === "managed" ? "ok" : "") +
    (s.asset
      ? ` <a class="link" href="#inventory/${esc(s.asset)}">查看记录</a>`
      : "");
  const available = (s) => s.state === "available" && r.canImport;
  const cells = (rows) => rows.map((row) => row.map(esc));
  const edges = Object.entries(g.routes).flatMap(([id, list]) =>
    list.map((edge) => [id, ...edge]),
  );
  const warnings = edges.filter((e) => e[3] === "blackhole").length;
  box.innerHTML = `<div class="between"><h2>网络拓扑 · ${esc(a.name)}</h2>${btn("刷新登记状态", "match")}</div>
 <small>${esc(a.region)} · ${date(r.finished)} · ${google ? "全局网络与本区域子网、Cloud NAT" : "当前区域"} · 仅展示配置关联，实际连通性还受访问规则和路由优先级影响。</small>
 <div class="note between"><div><b>${esc(g.vpc)}</b> · ${esc(g.params.cidr_block || g.params.routing_mode)} ${status(root)}
 <div>${subs.length} 个子网 · ${edges.length} 条路由 · ${g.nats.length} 个 NAT ${a.cloud === "aws" ? " · " + g.endpoints.length + " 个端点" : ""}</div></div>${available(root) ? btn("核对 VPC", "adoptVpc") : ""}</div>
 ${paths(
   subs.slice(0, 24).map((s) => [
     s.external.split("/").pop(),
     s.table || "未识别",
     google
       ? "全局路由"
       : (g.routes[s.table] || [])
           .filter((r) => r[0] === "0.0.0.0/0")
           .map((r) => r[1])
           .join(", ") || "未见默认路由",
   ]),
 )}
 ${subs.length > 24 ? "<small>图中展示前 24 条，完整关联见下表。</small>" : ""}
 ${warnings ? badge(warnings + " 条黑洞路由", "bad") : ""}
 <div class="between"><h3>子网与路由关联</h3>${subs.some(available) ? btn("核对选中子网", "adoptSubs", "primary") : ""}</div>
 ${table(
   ["选择", "子网", "网段 / 位置", "关联路由", "登记状态"],
   subs.map((s, i) => [
     available(s)
       ? `<input type="checkbox" data-sub="${i}" aria-label="选择 ${esc(s.external)}">`
       : "—",
     esc(s.external.split("/").pop()),
     esc(s.params.cidr_block || s.params.ip_cidr_range) +
       "<br>" +
       esc(s.params.availability_zone || s.params.zone_id || a.region),
     s.table
       ? `<button data-path="${i}">${esc(s.table)}${s.implicit ? " · 主表" : ""}</button>`
       : "未识别",
     status(s),
   ]),
 )}
 <div class="between"><h3 id="routeTitle">全部路由</h3>${btn("显示全部", "resetRoutes")}</div><div id="routeList"></div>
 <h3>${google ? "Cloud Router / NAT" : "NAT 网关"}</h3>${table(["标识", google ? "来源范围" : "所在子网", google ? "类型" : "状态"], cells(g.nats))}
 ${a.cloud === "aws" ? `<h3>VPC 端点</h3>${table(["标识", "服务", "类型", "状态", "路由表 / 子网"], cells(g.endpoints.map(([id, name, type, state, links]) => [id, name, type, state, links.join(" · ")])))}` : ""}
 <h3>${google ? "防火墙规则" : "安全组"} · ${g.groups.length}</h3><div class="row">${g.groups.map((id) => badge(id)).join("") || "暂无记录"}</div>
 <small>仅 VPC 和子网支持从此页独立纳管。其余关联项供核对，导入 VPC 不会接管子资源。</small>`;
  $("#match").onclick = load;
  function routes(s) {
    $("#routeTitle").textContent = s
      ? s.external + " → " + s.table
      : "全部路由";
    $("#routeList").innerHTML = table(
      ["路由表", "目的地", "下一跳", "状态 / 条件"],
      cells(s ? edges.filter((e) => e[0] === s.table) : edges),
    );
  }
  routes();
  $("#resetRoutes").onclick = () => routes();
  all("[data-path]", box).forEach(
    (b) => (b.onclick = () => routes(subs[b.dataset.path])),
  );
  if ($("#adoptVpc"))
    $("#adoptVpc").onclick = () =>
      adopt(r.product, [{ ...root, params: g.params }]);
  const start = $("#adoptSubs");
  if (start) {
    const inputs = all("[data-sub]", box);
    const picks = () =>
      inputs.filter((b) => b.checked).map((b) => subs[b.dataset.sub]);
    start.disabled = true;
    for (const input of inputs)
      input.onchange = () => {
        const n = picks().length;
        start.disabled = !n;
        start.textContent = "核对选中子网 (" + n + "/20)";
        for (const b of inputs) b.disabled = !b.checked && n >= 20;
      };
    start.onclick = () => adopt(r.product + "_subnet", picks());
  }
}
