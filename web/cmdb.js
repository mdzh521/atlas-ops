import { $, all, api, btn, clouds, esc, head, page, select } from "./base.js";
import { links } from "./references.js";
import { icon } from "./visual.js";
export function graph(assets, machines, clusters) {
  const nodes = new Map(),
    index = new Map();
  function add(id, name, s, kind, href, ref = "") {
    const cloud = s.cloud || s.product?.split(".")[0];
    nodes.set(id, {
      id,
      name,
      kind,
      href,
      ref,
      cloud,
      project: s.project,
      environment: s.environment,
      region: s.region,
      up: new Map(),
      down: new Map(),
    });
  }
  function edge(child, parent, why) {
    if (child === parent || !nodes.has(parent) || !nodes.has(child)) return;
    nodes.get(child).up.set(parent, why);
    nodes.get(parent).down.set(child, why);
  }
  const key = (s, type, v) =>
    JSON.stringify([
      s.connection || "",
      s.project,
      s.environment,
      s.product.split(".")[0],
      s.product.startsWith("gcp.") && type === "network" ? "" : s.region,
      type,
      v,
    ]);
  function track(s, type, v, id) {
    if (!v || typeof v !== "string") return;
    const k = key(s, type, v);
    if (!index.has(k)) index.set(k, id);
    else if (index.get(k) !== id) index.set(k, null);
  }
  for (const { id, spec: s, facts: f } of assets) {
    const type = s.product.split(".")[1];
    add(id, s.name, s, s.product, "#inventory/" + id, f.id || f.self_link);
    for (const v of [f.id, f.arn, f.self_link, f.cluster_id])
      track(s, type, v, id);
    for (const [i, x] of (f.related || []).entries()) {
      if (!x.id || !x.address) continue;
      const cid = id + ":" + i,
        kind = x.address.split(".")[0];
      add(cid, x.address, s, kind, "#inventory/" + id, x.id);
      edge(cid, id, "随主资源创建");
      if (
        [
          "aws_subnet",
          "alicloud_vswitch",
          "google_compute_subnetwork",
        ].includes(kind)
      )
        track(s, "network_subnet", x.id, cid);
      if (["aws_security_group", "alicloud_security_group"].includes(kind))
        track(s, "shared", x.id, cid);
    }
  }
  for (const { id, spec: s, facts: f } of assets) {
    for (const [field, type] of Object.entries(links)) {
      if (field === "cluster_name") continue;
      const v = f[field] || s.params?.[field];
      for (const ref of String(v || "").split(",")) {
        if (!ref.trim()) continue;
        const parent = index.get(key(s, type, ref.trim()));
        if (parent)
          edge(
            id,
            parent,
            (f[field] ? "云端回读" : "配置引用") + " · " + field,
          );
      }
    }
  }
  for (const m of machines) {
    add("m:" + m.id, m.name, m, "Linux 机器", "#machines/" + m.id, m.id);
    if (m.asset) edge("m:" + m.id, m.asset, "机器绑定");
  }
  for (const [name, c] of Object.entries(clusters)) {
    add(
      "k:" + name,
      name,
      c,
      "Kubernetes",
      "#cluster/" + encodeURIComponent(name),
    );
    if (c.asset) edge("k:" + name, c.asset, "集群绑定");
  }
  return nodes;
}
export async function cmdb(cat, key) {
  const hash = location.hash,
    paths = ["cloud/assets", "operations/machines", "cluster/contexts"];
  const results = await Promise.allSettled(paths.map((p) => api(p)));
  if (location.hash !== hash) return;
  const missing = ["云资源", "机器", "集群"].filter(
    (_, i) => results[i].status === "rejected",
  );
  const nodes = graph(
      results[0].value || [],
      results[1].value || [],
      results[2].value?.clusters || {},
    ),
    items = [...nodes.values()];
  let current =
    nodes.get(key) || items.find((n) => n.up.size + n.down.size) || items[0];
  page(
    head(
      "资源拓扑",
      "基于可见资源的 ID、配置引用与绑定关系。选择节点查看上下游。",
      btn("刷新", "reloadMap"),
    ) +
      (missing.length
        ? `<div class="note" role="alert">${missing.join("、")}读取失败，关系图不完整。</div>`
        : "") +
      `<section class="card stack"><div class="between"><div class="row">${select("mapProject", "项目", { "": "全部", ...Object.fromEntries(items.map((n) => [n.project, n.project])) })}<input type="search" id="mapQuery" placeholder="查找名称、类型或资源 ID" aria-label="搜索拓扑节点"></div><small id="mapTotals"></small></div>
 <div class="mapFrame"><div id="mapIndex"></div><div id="relations"></div></div></section>`,
  );
  const search = $("#mapQuery"),
    project = $("[name=mapProject]");
  const tile = (n, hint) =>
    `<button class="nodeTile" data-node="${esc(n.id)}" aria-pressed="${n === current}"><small>${esc(hint || n.kind)}</small><b>${esc(n.name)}</b><small>${esc(n.project + " · " + n.environment)}</small></button>`;
  function draw() {
    const list = items.filter(
      (n) =>
        (!project.value || project.value === n.project) &&
        [n.name, n.kind, n.ref, n.project, n.region, n.cloud]
          .join(" ")
          .toLowerCase()
          .includes(search.value.trim().toLowerCase()),
    );
    if (!list.includes(current)) current = list[0];
    $("#mapTotals").textContent =
      `匹配 ${list.length} / ${items.length} 个节点 · 共 ${items.reduce((s, x) => s + x.up.size, 0)} 条关系`;
    $("#mapIndex").innerHTML = list.map((n) => tile(n)).join("");
    const side = (title, adj) =>
      `<div class="mapSide"><h3>${title} · ${adj.size}</h3>${[...adj].map(([k, why]) => tile(nodes.get(k), why)).join("") || "<small>暂无可见关系</small>"}</div>`;
    const n = current;
    $("#relations").innerHTML = n
      ? `${side("依赖与归属", n.up)}<div class="mapFocus" data-up="${n.up.size}" data-down="${n.down.size}">${icon("ipam")}<small>${esc(n.kind)}</small><h2>${esc(n.name)}</h2><span>${esc([clouds[n.cloud] || n.cloud, n.region, n.environment].filter(Boolean).join(" / "))}</span><small>${esc(n.ref || "无云端标识")}</small><a class="button" href="${esc(n.href)}">查看详情 →</a></div>${side("关联与下游", n.down)}`
      : '<div class="empty">没有匹配的可见节点</div>';
    for (const b of all("[data-node]"))
      b.onclick = () => {
        current = nodes.get(b.dataset.node);
        if (!list.includes(current)) {
          search.value = "";
          project.value = current.project;
        }
        draw();
        $("#mapIndex [aria-pressed=true]")?.scrollIntoView?.({
          block: "nearest",
        });
      };
  }
  search.oninput = project.onchange = draw;
  $("#reloadMap").onclick = () => cmdb(cat, current?.id);
  draw();
}
