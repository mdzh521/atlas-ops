import { overview, names } from "./cluster-overview.js";
import { snapshots } from "./insights.js";
import { icon } from "./visual.js";
import { importCluster } from "./cluster-import.js";
import { panorama } from "./panorama.js";
import { deployWizard, related, logs } from "./workloads.js";
import {
  $,
  all,
  esc,
  api,
  hide,
  notify,
  field,
  select,
  options,
  badge,
  btn,
  table,
  head,
  read,
  page,
  modal,
  pretty,
} from "./base.js";
const scalable = ["Deployment", "StatefulSet"],
  rolling = [...scalable, "DaemonSet"];
const groups = {
  集群: ["Node", "Namespace"],
  工作负载: [
    ...rolling,
    "Pod",
    "Job",
    "CronJob",
    "ReplicaSet",
    "HorizontalPodAutoscaler",
  ],
  网络与服务: ["Service", "Ingress", "NetworkPolicy"],
  配置与存储: ["ConfigMap", "PersistentVolumeClaim"],
  运维: ["Event", "ResourceQuota", "PodDisruptionBudget"],
};
export async function cluster(cat, selected) {
  const hash = location.hash;
  if (selected) selected = decodeURIComponent(selected);
  const { clusters, editable } = await api("cluster/contexts");
  const keys = Object.keys(clusters);
  if (hash !== location.hash) return;
  const add = cat.admin ? btn("＋ 导入集群", "importCluster", "primary") : "";
  const bindAdd = () => {
    if (cat.admin)
      $("#importCluster").onclick = () =>
        importCluster((alias) => cluster(cat, alias));
  };
  if (!keys.length) {
    page(
      head("集群管理", "连接已有 Kubernetes 集群，按项目和环境管理访问权限。") +
        `<section class="card empty"><h2>暂无可访问的集群</h2><p>${cat.admin ? "上传或粘贴 kubeconfig，选择上下文并测试连接。导入不会创建或修改集群资源。" : "请联系管理员接入集群并授予对应的查看权限。"}</p>${add}</section>`,
    );
    bindAdd();
    return;
  }
  let kind = "Overview",
    generation = 0;
  page(
    head("集群管理", "选择集群与命名空间，查看资源、异常和事件", add) +
      `<section class="card kubePanel"><div class="between"><div class="row kubeScope"><span class="kubeSign">${icon("cluster")}</span><label>当前集群<select aria-label="集群" id="context">${options(keys, selected)}</select></label><label>命名空间<input aria-label="名称空间" id="ns" list="namespaces" value="default"></label><datalist id="namespaces"></datalist>${btn("刷新", "reload")}<span id="where"></span></div>
<div class="row">${cat.admin ? '<a class="button" id="clusterObserve">性能监控</a>' + btn("解除纳管", "removeCluster", "danger") : ""}</div></div>
<div id="namespaceTabs" class="namespaceTabs" aria-label="切换命名空间" hidden></div></section>
<div class="split clusterWorkspace"><div class="card tree"><input id="kindFind" type="search" aria-label="筛选资源类型" placeholder="查找资源类型">${btn("集群总览", "Overview")}${btn("资源全景", "Panorama")}${Object.entries(
        groups,
      )
        .map(
          ([label, kinds]) =>
            `<small>${label}</small>${kinds.map((k) => `<button id="${k}">${names[k]}<span>${k}</span></button>`).join("")}`,
        )
        .join(
          "",
        )}</div><section class="card stack" id="objects"></section></div>`,
  );
  bindAdd();
  $("#kindFind").oninput = (e) => {
    const q = e.target.value.toLowerCase().trim();
    all(".tree button").forEach(
      (b) => (b.hidden = !b.textContent.toLowerCase().includes(q)),
    );
    all(".tree small").forEach((s) => (s.hidden = !!q));
  };
  const choose = () => {
    kind = "Overview";
    const alias = $("#context").value;
    $("#ns").value = clusters[alias].namespace || "default";
    if (cat.admin)
      $("#clusterObserve").href = "#observe/k-" + encodeURIComponent(alias);
    if (cat.admin) $("#removeCluster").hidden = !clusters[alias].imported;
    return refresh();
  };
  if (cat.admin)
    $("#removeCluster").onclick = async () => {
      const alias = $("#context").value;
      if (
        !confirm(
          "解除 " +
            alias +
            " 的纳管并移除平台保存的凭据？集群资源与已有授权规则将保留。",
        )
      )
        return;
      await api(
        "cluster/imports/" + encodeURIComponent(alias),
        undefined,
        "DELETE",
      );
      if (location.hash === hash) await cluster(cat);
    };
  async function load(focus = "") {
    if (typeof focus !== "string") focus = "";
    const token = ++generation;
    const context = $("#context").value,
      ns = ["Node", "Namespace"].includes(kind) ? "_" : $("#ns").value.trim();
    if (!/^[a-z0-9][a-z0-9.-]*$/.test(ns) && ns !== "_")
      throw Error("名称空间无效");
    const cfg = clusters[context];
    if (!cfg) return;
    all("#namespaceTabs button").forEach((b) =>
      b.setAttribute("aria-pressed", String(b.textContent === ns)),
    );
    $("#where").textContent = [cfg.project, cfg.environment, cfg.cloud].join(
      " / ",
    );
    all(".tree button").forEach((b) =>
      b.classList.toggle("active", b.id === kind),
    );
    const base = "cluster/" + encodeURIComponent(context) + "/" + ns + "/",
      prefix = base + kind;
    const box = $("#objects");
    if (kind === "Overview") {
      if (ns === "_") throw Error("请选择命名空间");
      return overview(
        box,
        base,
        () => generation === token && box.isConnected,
        (type, name) => {
          kind = type;
          return load(name);
        },
        context,
        ns,
        cat.admin,
      );
    }
    if (kind === "Panorama") {
      if (ns === "_") throw Error("请选择名称空间");
      return panorama(
        box,
        base,
        () => generation === token && box.isConnected,
        (type, name) => {
          kind = type;
          load(name);
        },
      );
    }
    box.innerHTML = `<div class="between"><h2>${names[kind]} · ${kind} <small id="kindCount"></small></h2><div class="row">${btn("历史快照", "showSnapshots")}${kind === "Deployment" ? btn("部署向导", "wizard") : ""}${editable.includes(kind) ? btn("创建 YAML", "create", "primary") : ""}</div></div><div id="workloadStats" class="workloadStats" hidden></div><input type="search" id="query" placeholder="搜索名称、标签或镜像" aria-label="筛选对象"><div id="items">加载中…</div>`;
    const currentKind = kind;
    $("#showSnapshots", box).onclick = () =>
      snapshots(context, ns, currentKind);
    function yaml(obj) {
      modal(
        kind + " · " + (obj?.name || "新建"),
        `<div class="stack">${obj ? "" : field("name", "对象名")}<textarea id="yaml" aria-label="资源 YAML" spellcheck="false">${esc(obj?.yaml || "apiVersion: " + (rolling.includes(kind) ? "apps/v1" : { Job: "batch/v1", CronJob: "batch/v1", NetworkPolicy: "networking.k8s.io/v1", Ingress: "networking.k8s.io/v1", HorizontalPodAutoscaler: "autoscaling/v2", PodDisruptionBudget: "policy/v1" }[kind] || "v1") + "\nkind: " + kind + "\nmetadata:\n  namespace: " + ns + "\n  name: \n")}</textarea>
${editable.includes(kind) ? '<div class="row">' + btn("服务端预检", "dry") + btn("应用 YAML", "save", "primary") + "</div>" : ""}
${obj ? `<details><summary>运行状态</summary><pre>${pretty(obj.status)}</pre></details>` : ""}</div>`,
      );
      if (!editable.includes(kind)) return;
      async function submit(dry) {
        const name = obj?.name || $("#modal input").value.trim();
        if (!/^[a-z0-9][a-z0-9.-]*$/.test(name)) throw Error("对象名无效");
        if (
          !dry &&
          !confirm("确认向 " + context + "/" + ns + " 应用对象 " + name + "？")
        )
          return;
        const result = await api(prefix + "/" + name + "/edit", {
          manifest: $("#yaml").value,
          dry,
        });
        if (!dry) {
          hide();
          await load();
        }
        notify(result.text);
      }
      $("#dry").onclick = () => submit(true);
      $("#save").onclick = () => submit(false);
    }
    if ($("#wizard")) $("#wizard").onclick = () => deployWizard(ns, yaml);
    if ($("#create")) $("#create").onclick = () => yaml();
    let rows;
    try {
      rows = await api(prefix);
    } catch (e) {
      if (generation === token) $("#items", box).textContent = e.message;
      return;
    }
    if (generation !== token || !box.isConnected) return;
    const paused = (r) =>
      ["Deployment", "StatefulSet"].includes(kind) && r.replicas === 0;
    const concern = (r) =>
      r.attention || ["NotReady", "Unknown"].includes(r.status);
    let filter = "all";
    function groupOf(r) {
      return paused(r) ? "paused" : concern(r) ? "issue" : "ready";
    }
    const stats = $("#workloadStats", box);
    if (rolling.includes(kind) || kind === "Pod" || kind === "Node") {
      stats.hidden = false;
      const labels = [
        ["all", "全部"],
        ["ready", kind === "Pod" ? "正常或完成" : "就绪"],
        ["issue", "需要关注"],
      ];
      if (["Deployment", "StatefulSet"].includes(kind))
        labels.push(["paused", "已缩至零"]);
      stats.innerHTML = labels
        .map(
          ([key, label]) =>
            `<button data-filter="${key}" aria-pressed="${filter === key}"><small>${label}</small><b>${key === "all" ? rows.length : rows.filter((r) => groupOf(r) === key).length}</b></button>`,
        )
        .join("");
      all("button", stats).forEach(
        (b) =>
          (b.onclick = () => {
            filter = b.dataset.filter;
            focus = "";
            all("button", stats).forEach((x) =>
              x.setAttribute("aria-pressed", String(x === b)),
            );
            display();
          }),
      );
    }
    function display() {
      const filtered = focus
        ? rows.filter((r) => r.name === focus)
        : rows.filter(
            (r) =>
              (filter === "all" || groupOf(r) === filter) &&
              JSON.stringify(r)
                .toLowerCase()
                .includes($("#query").value.toLowerCase()),
          );
      $("#kindCount", box).textContent = filtered.length + " / " + rows.length;
      $("#items", box).innerHTML = table(
        ["对象 / 镜像", "状态", "说明", "操作"],
        filtered.map((r, i) => [
          `<b>${esc(r.name)}</b><br><small>${esc(r.containers.map((c) => c.image).join(", "))}</small>`,
          badge(
            paused(r) ? "已缩至零" : r.status,
            paused(r)
              ? "neutral"
              : concern(r)
                ? "bad"
                : !stats.hidden
                  ? "ok"
                  : "",
          ) + (kind === "Pod" ? "<br>重启 " + r.restarts : ""),
          [
            r.reason ? badge(r.reason, "bad") : "",
            esc(r.message),
            esc(r.owners.join(", ")),
            r.node ? "节点 " + esc(r.node) : "",
            r.version
              ? esc(
                  r.version +
                    " · " +
                    Object.entries(r.capacity)
                      .map(([k, v]) => k + " " + v)
                      .join(" / "),
                )
              : "",
            r.created
              ? `<small>创建于 ${esc(new Date(r.created).toLocaleString("zh-CN"))}</small>`
              : "",
          ]
            .filter(Boolean)
            .join("<br>"),
          btn("详情", "info" + i, "link") +
            (kind === "Pod" ? btn("日志", "logs" + i, "link") : "") +
            (rolling.includes(kind)
              ? btn("资源关联", "related" + i, "link") +
                btn("运维", "ops" + i, "link")
              : "") +
            (kind === "Namespace" ? btn("进入", "enter" + i, "link") : ""),
        ]),
        rows.length
          ? "没有符合筛选条件的对象"
          : (ns === "_" ? "当前集群" : ns + " 命名空间") +
              "暂无可见 " +
              kind +
              " 对象",
      );
      filtered.forEach((r, i) => {
        const path = prefix + "/" + encodeURIComponent(r.name);
        $("#info" + i).onclick = async () =>
          yaml({ ...(await api(path)), name: r.name });
        if (kind === "Namespace")
          $("#enter" + i).onclick = () => {
            $("#ns").value = r.name;
            kind = "Deployment";
            load();
          };
        if (kind === "Pod") $("#logs" + i).onclick = () => logs(base, r);
        if (rolling.includes(kind))
          $("#related" + i).onclick = () =>
            related(base, r, kind, (p) => logs(base, p));
        if (rolling.includes(kind))
          $("#ops" + i).onclick = () => {
            modal(
              "运维 · " + r.name,
              `<div class="stack"><div class="row">${btn("滚动重启", "restart")}${btn("回滚上一版本", "undo")}</div>${scalable.includes(kind) ? `<div class="row">${field("replicas", "副本数", r.replicas ?? 1, "number", "min=0 max=1000")}${btn("调整副本", "scale")}</div>` : ""}<div class="row">${select(
                "container",
                "容器",
                r.containers.map((c) => c.name),
              )}${field("image", "目标镜像", r.containers[0]?.image)}${btn("更新镜像", "rollout")}</div></div>`,
            );
            $("#modal select").onchange = (e) => {
              $("#modal [name=image]").value = r.containers.find(
                (c) => c.name === e.target.value,
              ).image;
            };
            for (const op of ["scale", "restart", "undo", "rollout"]) {
              const b = $("#" + op);
              if (!b) continue;
              b.onclick = async () => {
                if (
                  !confirm(
                    context +
                      " / " +
                      ns +
                      " / " +
                      r.name +
                      " 确认" +
                      b.textContent +
                      "？",
                  )
                )
                  return;
                const data = read($("#modal"));
                const result = await api(
                  path + "/" + op,
                  op === "scale"
                    ? { replicas: data.replicas }
                    : op === "rollout"
                      ? { image: data.image, container: data.container }
                      : {},
                );
                hide();
                notify(result.text);
                await load();
              };
            }
          };
      });
    }
    if (focus) {
      $("#query").value = focus;
      $("#query").insertAdjacentHTML(
        "beforebegin",
        '<div class="row">' +
          btn("← 返回全景", "backMap", "link") +
          btn("显示全部", "showAll", "link") +
          "</div>",
      );
      $("#backMap").onclick = () => {
        kind = "Panorama";
        load();
      };
      $("#showAll").onclick = () => load();
    }
    $("#query").oninput = () => {
      focus = "";
      display();
    };
    display();
  }
  all(".tree button").forEach(
    (b) =>
      (b.onclick = () => {
        kind = b.id;
        load();
      }),
  );
  async function refresh() {
    const k = $("#context").value;
    const tabs = $("#namespaceTabs"),
      listBox = $("#namespaces");
    listBox.replaceChildren();
    tabs.hidden = true;
    tabs.replaceChildren();
    api("cluster/" + encodeURIComponent(k) + "/_/Namespace")
      .then((list) => {
        if (!tabs.isConnected || $("#context")?.value !== k) return;
        const names = list.map((o) => o.name);
        listBox.innerHTML = options(names);
        tabs.innerHTML = names
          .map(
            (name) =>
              `<button aria-pressed="${name === $("#ns").value}">${esc(name)}</button>`,
          )
          .join("");
        tabs.hidden = names.length === 0;
        all("button", tabs).forEach(
          (b) =>
            (b.onclick = () => {
              $("#ns").value = b.textContent;
              if (["Node", "Namespace"].includes(kind)) kind = "Deployment";
              return load();
            }),
        );
      })
      .catch(() => {});
    await load();
  }
  $("#context").onchange = choose;
  $("#reload").onclick = refresh;
  $("#ns").onchange = () => {
    if (["Node", "Namespace"].includes(kind)) kind = "Overview";
    return load();
  };
  await choose();
}
