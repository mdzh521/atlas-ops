import {
  $,
  all,
  api,
  badge,
  btn,
  esc,
  hide,
  modal,
  read,
  select,
  table,
} from "./base.js";

export function hostPanel(r) {
  if (
    !r.spec.connection ||
    r.spec.apps.length ||
    !r.spec.product.endsWith(".server")
  )
    return "";
  const req = r.middleware_request,
    current = r.installed?.body.apps;
  const upgrade =
    current?.length === 1 &&
    current[0].name === "Nginx" &&
    r.deployment?.state === "healthy";
  if (r.state !== "managed" && !req) return "";
  const pending = req && !req.approved;
  return `<section class="card stack"><div class="between"><h3>主机中间件</h3>${pending ? badge("等待审批") : current ? badge("上次成功版本") : ""}</div>
 ${r.host_vpc ? `<small>${esc(r.host_vpc)} · ${esc(r.facts.private_ip)} · 仅本机监听，独立于 Terraform 计划</small>` : "<small>未确认主机所属网络。请先同步主机和子网状态。</small>"}
 ${current ? `<b>已部署 · ${current.map((a) => esc(a.name + " " + a.version)).join("、")}</b>` : ""}
 ${
   req
     ? `<small>申请人 ${esc(req.actor)} · 目标 ${esc(req.target.instance)} · ${esc(req.target.address)} · ${req.body.agent_pool ? "同 VPC 自动调度" : esc(req.body.agent)}</small>` +
       table(
         ["申请组件", "版本", "本机端口", "CPU / 内存", "组件参数", "采集端"],
         req.body.apps.map((a) => [
           esc(a.name),
           esc(a.version),
           a.port,
           esc(a.cpus + " 核 / " + a.memory + " MB"),
           a.option,
           [a.metrics ? "指标" : "", a.collect_logs ? "日志" : ""]
             .filter(Boolean)
             .join(" / ") || "未开启",
         ]),
       )
     : ""
 }
 ${r.host_vpc && r.state === "managed" ? `<div class="row">${!req || pending || upgrade ? btn(upgrade ? "切换 Nginx 版本" : pending ? "重新申请" : "安装中间件", "installHost") : ""}${pending ? btn("批准部署", "approveHost", "primary") : ""}</div>` : ""}</section>`;
}

export function bindHost(cat, r, components, reload) {
  const path = "cloud/assets/" + r.id + "/middleware/";
  if ($("#approveHost"))
    $("#approveHost").onclick = async () => {
      if (
        confirm(
          "确认目标主机、版本和私网 SSH 配置后执行部署？版本切换会短暂中断服务。",
        )
      ) {
        await api(path + "approve/" + r.middleware_request.id, {});
        await reload();
      }
    };
  if (!$("#installHost")) return;
  $("#installHost").onclick = async () => {
    const nodes = (await api("cloud/agents")).filter(
      (a) =>
        a.enabled &&
        a.connection === r.spec.connection &&
        a.vpc === r.host_vpc &&
        a.protocol === 2,
    );
    if (!nodes.length)
      return modal(
        "需要私网节点",
        "请先在该连接和 VPC 部署支持预检的 Worker，并等待首次心跳。",
      );
    const installed = r.installed?.body.apps[0];
    const chooser = installed
      ? select(
          "version",
          "目标版本",
          cat.apps.Nginx[1].filter((v) => v !== installed.version),
        )
      : components(cat.apps, r.middleware_request?.body.apps || [])
          .replace("首次启动时部署中间件", "选择安装组件")
          .replace(/<p class="muted">.*?<\/p>/, "");
    modal(
      installed ? "切换 Nginx 版本" : "申请安装中间件",
      `<form class="stack" id="hostInstall"><div class="note">${esc(r.spec.name)} · ${esc(r.host_vpc)} · ${esc(r.facts.private_ip)}。仅允许本机访问。请先核对 SSH 来源和主机密钥，审批后执行。${installed ? "切换版本会短暂停机，失败时尝试恢复旧容器。" : ""}</div>
 ${select("node", "私网节点", { pool: "同 VPC 自动调度", ...Object.fromEntries(nodes.map((a) => [a.id, a.name + (a.online ? " · 在线" : " · 离线")])) })}
 ${chooser}<button class="primary">提交申请</button></form>`,
    );
    const form = $("#hostInstall");
    for (const box of all(".appbox", form))
      $("input", box).onchange = (e) => {
        const fields = $("fieldset", box);
        fields.hidden = fields.disabled = !e.target.checked;
      };
    form.onsubmit = async (e) => {
      e.preventDefault();
      const node = form.elements.node.value;
      const apps = installed
        ? [{ ...installed, version: form.elements.version.value }]
        : all(".appbox", form)
            .filter((b) => $("input", b).checked)
            .map((b) => ({
              name: $("input", b).value,
              ...read($("fieldset", b)),
            }));
      if (!apps.length) throw Error("请选择组件");
      await api(path + "propose", {
        agent: node === "pool" ? nodes[0].id : node,
        agent_pool: node === "pool",
        apps,
      });
      hide();
      await reload();
    };
  };
}
