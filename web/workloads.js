import {
  $,
  esc,
  modal,
  field,
  read,
  btn,
  api,
  table,
  badge,
  notify,
} from "./base.js";
export function deployWizard(namespace, preview) {
  modal(
    "创建 Deployment",
    `<form id="workload" class="stack">
<div class="note">名称空间 ${esc(namespace)} · 下一步可编辑生成的清单并执行服务端预检。</div>
<div class="grid">${field("name", "工作负载名称", "", "text", "required maxlength=63")}
${field("image", "容器镜像（含版本）", "", "text", "required")}
${field("replicas", "副本数", 2, "number", "required min=0 max=1000")}
${field("port", "容器端口", 8080, "number", "required min=1 max=65535")}
${field("cpu", "CPU 请求（m）", 100, "number", "required min=1")}
${field("memory", "内存请求（Mi）", 128, "number", "required min=1")}
${field("cpuLimit", "CPU 上限（m）", 500, "number", "required min=1")}
${field("memoryLimit", "内存上限（Mi）", 512, "number", "required min=1")}
${field("path", "就绪探针 HTTP 路径，留空关闭")}
${field("account", "ServiceAccount", "default", "text", "required")}</div>
<button class="primary">预览清单</button></form>`,
  );
  $("#workload").onsubmit = (e) => {
    e.preventDefault();
    const a = read(e.target);
    if (
      !/^[a-z][a-z0-9-]*[a-z0-9]$/.test(a.name) ||
      a.cpu > a.cpuLimit ||
      a.memory > a.memoryLimit
    )
      return notify("请检查名称和资源上下限");
    const labels = { "app.kubernetes.io/name": a.name };
    const container = {
      name: a.name,
      image: a.image,
      ports: [{ containerPort: a.port }],
      resources: {
        requests: { cpu: a.cpu + "m", memory: a.memory + "Mi" },
        limits: { cpu: a.cpuLimit + "m", memory: a.memoryLimit + "Mi" },
      },
    };
    if (a.path)
      container.readinessProbe = {
        httpGet: { path: a.path, port: a.port },
        periodSeconds: 10,
      };
    const obj = {
      apiVersion: "apps/v1",
      kind: "Deployment",
      metadata: { name: a.name, namespace, labels },
      spec: {
        replicas: a.replicas,
        selector: { matchLabels: labels },
        template: {
          metadata: { labels },
          spec: {
            serviceAccountName: a.account,
            automountServiceAccountToken: false,
            containers: [container],
          },
        },
      },
    };
    preview({ name: a.name, yaml: JSON.stringify(obj, null, 2) });
  };
}

function matches(selector, labels) {
  const entries = Object.entries(selector.matchLabels || selector).filter(
    ([k]) => k !== "matchExpressions",
  );
  const expressions = selector.matchExpressions || [];
  return (
    entries.length + expressions.length > 0 &&
    entries.every(([k, v]) => labels[k] === v) &&
    expressions.every((e) => {
      const has = Object.hasOwn(labels, e.key),
        inside = e.values?.includes(labels[e.key]);
      return e.operator === "In"
        ? inside
        : e.operator === "NotIn"
          ? !inside
          : e.operator === "Exists"
            ? has
            : e.operator === "DoesNotExist"
              ? !has
              : false;
    })
  );
}
export async function related(base, workload, kind, showLogs) {
  const [pods, services, events] = await Promise.allSettled(
    ["Pod", "Service", "Event"].map((k) => api(base + k)),
  );
  const items = (pods.value || []).filter((p) =>
    matches(workload.selector, p.labels),
  );
  const links = (services.value || []).filter((s) =>
    items.some((p) => matches(s.selector, p.labels)),
  );
  const references = new Set([
    kind + "/" + workload.name,
    ...items.map((p) => "Pod/" + p.name),
  ]);
  const list = (events.value || []).filter((e) => references.has(e.involved));
  modal(
    "资源关联 · " + workload.name,
    `<p class="muted">根据当前名称空间中可见的标签选择器匹配容器组及服务。</p>
<section class="card stack"><h3>Service → ${esc(kind)} → Pod</h3>
<div class="row">${links.map((s) => badge(s.name)).join("") || (services.reason ? esc(services.reason.message) : "没有匹配的服务")} → ${badge(workload.name, "ok")} → ${items.length} 个容器组</div>
${table(
  ["Pod", "状态", "重启", "IP", "操作"],
  items.map((p, i) => [
    esc(p.name),
    esc(p.status),
    p.restarts,
    esc(p.message),
    btn("日志", "relatedPod" + i, "link"),
  ]),
  pods.reason?.message || "无匹配的 Pod",
)}</section>
<section class="card stack"><h3>相关事件</h3>${table(
      ["对象", "原因", "消息"],
      list.map((e) => [esc(e.involved), esc(e.status), esc(e.message)]),
      events.reason?.message || "暂无事件",
    )}</section>`,
  );
  items.forEach((p, i) => ($("#relatedPod" + i).onclick = () => showLogs(p)));
}
export async function logs(base, pod) {
  modal(
    "容器日志 · " + pod.name,
    `<div class="row"><label>容器<select name="container">${pod.containers.map((c) => `<option>${esc(c.name)}</option>`).join("")}</select></label>${field("lines", "尾部行数", 200, "number", "min=1 max=2000")}${field("previous", "上次运行", false, "checkbox")}${field("follow", "每 5 秒刷新", false, "checkbox")}${btn("获取日志", "tail")}${btn("采集并保存", "captureLog")}</div><small>保存时重新采集所选容器日志，加密保留 24 小时。可在日志中心按命名空间回看。</small><pre id="output"></pre>`,
  );
  const output = $("#output");
  let timer;
  async function fetchLogs() {
    clearTimeout(timer);
    const q = read($("#modal")),
      follow = q.follow;
    delete q.follow;
    try {
      const result = await api(
        base +
          "Pod/" +
          encodeURIComponent(pod.name) +
          "/logs?" +
          new URLSearchParams(q),
      );
      output.textContent = result.text;
      output.scrollTop = output.scrollHeight;
    } catch (e) {
      output.textContent = e.message;
      return;
    }
    if (follow)
      timer = setTimeout(() => {
        if (
          $("#modal").open &&
          output.isConnected &&
          $("[name=follow]").checked
        )
          fetchLogs();
      }, 5000);
  }
  $("#captureLog").onclick = async (e) => {
    const { container, lines, previous } = read($("#modal"));
    if (!confirm("重新读取并保存日志？将过滤常见敏感行，仍可能含业务数据。"))
      return;
    const button = e.currentTarget;
    button.disabled = true;
    try {
      await api(base + "Pod/" + encodeURIComponent(pod.name) + "/capture", {
        container,
        lines,
        previous,
      });
      notify("已保存到日志中心");
    } finally {
      button.disabled = false;
    }
  };
  $("#tail").onclick = fetchLogs;
  $("[name=follow]").onchange = fetchLogs;
  await fetchLogs();
}
