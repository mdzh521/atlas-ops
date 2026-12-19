import { api, esc, badge, all, table } from "./base.js";
export const names = {
  Overview: "集群总览",
  Panorama: "资源全景",
  Deployment: "无状态",
  StatefulSet: "有状态",
  DaemonSet: "守护进程",
  ReplicaSet: "副本集",
  HorizontalPodAutoscaler: "弹性伸缩",
  Pod: "容器组",
  CronJob: "定时任务",
  Job: "任务",
  Service: "服务",
  EndpointSlice:"端点切片",
  Ingress: "应用路由",
  NetworkPolicy: "网络策略",
  ConfigMap: "配置字典",
  PersistentVolumeClaim: "存储卷声明",
  Event: "事件",
  ResourceQuota: "资源配额",
  PodDisruptionBudget: "中断预算",
  Node: "节点",
  Namespace: "命名空间",
};
export async function overview(box, base, current, open, alias, ns, admin) {
  const kinds = [
    "Node",
    "Deployment",
    "StatefulSet",
    "DaemonSet",
    "Pod",
    "Service",
    "Ingress",
    "PersistentVolumeClaim",
    "Event",
  ];
  box.innerHTML =
    '<h2>集群总览</h2><p role="status">正在读取节点、工作负载和事件…</p>';
  const responses = await Promise.allSettled(
    kinds.map((k) =>
      api(
        k === "Node"
          ? "cluster/" + encodeURIComponent(alias) + "/_/Node"
          : base + k,
      ),
    ),
  );
  if (!current()) return;
  const data = Object.fromEntries(kinds.map((k, i) => [k, responses[i].value]));
  const unavailable = kinds.filter((k) => !data[k]);
  const nodes = data.Node,
    pods = data.Pod;
  const health = (r) =>
    !r.attention && !["Unknown", "NotReady"].includes(r.status);
  const metrics = [
    [
      "Node",
      "就绪节点",
      nodes
        ? nodes.filter((n) => n.status === "Ready").length +
          " / " +
          nodes.length
        : "—",
    ],
    ["Pod", "容器组", pods?.length],
    ["Pod", "累计重启", pods?.reduce((s, p) => s + p.restarts, 0)],
    [
      "Event",
      "警告事件",
      data.Event?.filter((e) => e.status === "Warning").length,
    ],
  ];
  const issues = kinds
    .slice(0, 5)
    .flatMap((k) =>
      (data[k] || []).filter((r) => !health(r)).map((r) => [k, r]),
    );
  const events = (data.Event || [])
    .slice()
    .sort((a, b) =>
      String(b.eventTime || b.created).localeCompare(
        String(a.eventTime || a.created),
      ),
    )
    .slice(0, 6);
  box.innerHTML = `<header class="between"><div><h2>${esc(alias)} <small> / ${esc(ns)}</small></h2><small>节点按集群统计，其余按当前命名空间和查看权限统计</small></div>${admin ? `<a class="button" href="#observe/k-${encodeURIComponent(alias)}">性能监控 ↗</a>` : ""}</header>
 ${unavailable.length ? `<div class="note">未能读取 ${unavailable.map((k) => names[k]).join("、")}，请检查连接和查看权限。</div>` : ""}
 <div class="kSummary">${metrics.map(([k, t, v]) => `<button data-kind="${k}"><small>${t}</small><strong>${v ?? "—"}</strong></button>`).join("")}</div>
 <div class="between"><h2>资源分布</h2><button data-kind="Panorama">查看资源全景 →</button></div>
 <div class="kResources">${kinds
   .slice(1, 8)
   .map((k) => {
     const rows = data[k],
       issues = rows?.filter((r) => !health(r)).length;
     return `<button data-kind="${k}"><span>${names[k]}<small>${k}</small></span><b>${rows?.length ?? "—"}</b>${issues ? badge(issues + " 异常", "bad") : ""}</button>`;
   })
   .join("")}</div>
 <div class="between"><h2>需要关注 · ${issues.length}</h2><small>节点和工作负载</small></div>
 ${table(
   ["类型", "对象", "状态", "原因或位置"],
   issues
     .slice(0, 12)
     .map(([k, r], i) => [
       names[k],
       `<button class="link" data-issue="${i}">${esc(r.name)}</button>`,
       badge(r.status, "bad"),
       esc(r.reason || r.node || r.message || "—"),
     ]),
   "已读取的对象中没有异常",
 )}
 <div class="between"><h2>最近事件</h2><button data-kind="Event">全部事件 →</button></div>
 ${table(
   ["最后发生", "类型", "关联对象", "消息"],
   events.map((r) => [
     esc(new Date(r.eventTime || r.created).toLocaleString("zh-CN")),
     badge(r.status, r.status === "Warning" ? "bad" : ""),
     esc(r.involved),
     esc(r.message),
   ]),
   data.Event ? "当前命名空间暂无事件" : "事件不可用",
 )}`;
  all("[data-kind]", box).forEach(
    (b) => (b.onclick = () => open(b.dataset.kind)),
  );
  all("[data-issue]", box).forEach(
    (b) =>
      (b.onclick = () => {
        const [k, r] = issues[b.dataset.issue];
        return open(k, r.name);
      }),
  );
}
