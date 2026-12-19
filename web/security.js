import { networkSummary } from "./foundation.js";
import {
  $,
  all,
  esc,
  field,
  select,
  read,
  btn,
  badge,
  table,
  modal,
  api,
  hide,
  notify,
} from "./base.js";
export function machinePanel(f, cat, p, old, managed) {
  const fw = old?.security,
    m = old?.machine;
  const sg = $("[name=vpc_security_group_ids], [name=security_groups]", f);
  $("#security").innerHTML =
    `<section class="card stack"><div class="between"><h2>主机增强配置</h2>${badge("可选")}</div><div class="grid" id="machine">
${field("private_ip", "固定内网 IP（留空自动分配）", m?.private_ip)}${field(
      "tags",
      "资源标签 · owner=ops,cost=dev",
      Object.entries(m?.tags || {})
        .map(([k, v]) => k + "=" + v)
        .join(","),
    )}
${field("data_disk_gb", "附加数据盘 GiB · 0 表示不创建", m?.data_disk_gb || 0, "number", "required min=0 max=16384")}
${select("disk_class", "数据盘类型", p.cloud === "aws" ? { ssd: "gp3", standard: "gp2" } : p.cloud === "ali" ? { ssd: "cloud_essd", standard: "cloud_efficiency" } : { ssd: "pd-ssd", standard: "pd-balanced" }, m?.disk_class)}
${field("protected", "启用云端删除保护", m?.protected, "checkbox")}</div></section>
<section class="card stack"><div class="between"><h2>安全组与入站规则</h2>${badge(p.cloud === "gcp" ? "VPC 防火墙" : "实例安全组")}</div>
<div class="grid" id="networkMode">
${select("defense", "防护方式", { existing: p.cloud === "gcp" ? "沿用 VPC 现有策略" : "引用已有安全组", new: p.cloud === "gcp" ? "创建专属防火墙规则" : "同步新建安全组" }, fw || (!old && p.cloud !== "gcp") ? "new" : "existing")}
<div id="existingGroup"></div><div id="groupName">${field("name", "名称（留空自动生成）", fw?.name)}</div></div>
<div id="inbound" class="stack">
<p class="muted">根据所选子网自动确定网络。未授权的组件只监听本机。每个来源生成一条规则，默认允许出站。</p>
<div class="row">${field("defaultSource", "应用网段，例如 10.20.0.0/16")}${btn("套用至所有已选组件", "autoRules")}</div>
<div id="profiles"></div>
<div class="between"><h3>自定义规则</h3><div class="row">${btn("＋ SSH 管理", "ssh")}${btn("＋ 自定义", "addRule")}</div></div>
<div id="custom" class="stack"></div>
<small>公网 Web 需明确授权。当前 Nginx 提供 HTTP，选择 443 或 8443 也不会自动配置 TLS 证书。</small>
${field("public_web", "允许 Nginx 使用公网来源（限 80、443、8080、8443）", fw?.public_web, "checkbox")}
</div><div id="legacy" class="note">平台不修改已有策略。中间件仅监听 127.0.0.1，选择同步新建可为指定客户端开放服务。</div></section>`;
  if (sg) $("#existingGroup").append(sg.closest("label"));
  const mode = $("#networkMode select");
  mode.disabled = managed;
  if (managed) {
    $("#groupName input").readOnly = true;
    $("#apps").inert = true;
    $("#apps").insertAdjacentHTML(
      "afterbegin",
      '<p class="note">已初始化的组件无法通过启动脚本升级。可在下方调整已开放组件的来源。</p>',
    );
    if (m?.data_disk_gb) {
      $("#machine [name=data_disk_gb]").min = m.data_disk_gb;
      $("#machine [name=disk_class]").disabled = true;
    }
  }
  const saved = { ...fw?.sources };
  function profiles() {
    for (const src of all("#profiles input"))
      saved[src.dataset.app] = src.value.split(",");
    const selected = selectedApps();
    $("#profiles").innerHTML = selected.length
      ? selected
          .map(
            (
              a,
            ) => `<div class="profile"><div><b>${esc(a.name)}</b>　${badge("TCP " + a.port)}<br><small>${esc(cat.profiles[a.name])}</small></div>
<label>授权来源 · 留空仅本机<input data-app="${a.name}" value="${esc(saved[a.name]?.join(","))}" placeholder="多个来源以英文逗号分隔"></label></div>`,
          )
          .join("")
      : '<p class="muted">勾选上方中间件后，这里将显示对应模板。</p>';
  }
  function change() {
    const create = mode.value === "new";
    $("#groupName").hidden = $("#inbound").hidden = !create;
    $("#existingGroup").hidden = $("#legacy").hidden = create;
    if (sg) sg.disabled = create;
    all("#inbound input,#inbound select").forEach(
      (n) => (n.disabled = !create),
    );
    profiles();
  }
  mode.onchange = change;
  $("#apps").onchange = profiles;
  $("#apps").oninput = (e) => {
    if (e.target.name === "port") profiles();
  };
  $("#autoRules").onclick = () => {
    const src = $("[name=defaultSource]").value.trim();
    if (!src) return notify("请先填写应用网段");
    if (!all("#profiles input").length) return notify("请先选择中间件");
    all("#profiles input").forEach((e) => (e.value = src));
    f.dispatchEvent(new window.Event("input"));
  };
  function add(r = {}) {
    const div = document.createElement("div");
    div.className = "rule";
    div.innerHTML =
      select("protocol", "协议", ["tcp", "udp"], r.protocol) +
      field("port", "起始端口", r.port, "number", "required min=1 max=65535") +
      field("end", "结束端口", r.end || "", "number", "min=1 max=65535") +
      field("source", "来源 CIDR", r.source, "text", "required") +
      field(
        "description",
        "备注（英文）",
        r.description || "custom",
        "text",
        "required",
      ) +
      '<button type="button" class="link danger">移除</button>';
    $("button", div).onclick = () => {
      div.remove();
      f.dispatchEvent(new window.Event("input"));
    };
    $("#custom").append(div);
  }
  $("#addRule").onclick = () => add();
  $("#ssh").onclick = () => add({ port: 22, description: "SSH" });
  fw?.custom.forEach(add);
  change();
  return () => {
    const a = read($("#machine"));
    if (managed && m?.data_disk_gb) a.disk_class = m.disk_class;
    const tags = Object.create(null);
    for (const value of a.tags.split(",").filter(Boolean)) {
      const pair = value.trim().split("=");
      if (pair.length !== 2 || Object.hasOwn(tags, pair[0]))
        throw Error("标签请使用不重复的 key=value");
      tags[pair[0]] = pair[1];
    }
    a.tags = tags;
    const machine =
      managed &&
      !m &&
      !a.private_ip &&
      !a.protected &&
      !a.data_disk_gb &&
      !Object.keys(tags).length
        ? null
        : a;
    const sources = {};
    for (const src of all("#profiles input"))
      if (src.value.trim())
        sources[src.dataset.app] = src.value.split(",").map((s) => s.trim());
    return {
      machine,
      security:
        mode.value === "new"
          ? {
              name: $("#groupName input").value.trim(),
              sources,
              custom: all(".rule").map((div) => {
                const r = read(div);
                if (!$("[name=end]", div).value) r.end = null;
                return r;
              }),
              public_web: $("[name=public_web]").checked,
            }
          : null,
    };
  };
}
export function selectedApps() {
  return all(".appbox")
    .filter((b) => $("input", b).checked)
    .map((b) => ({ name: $("input", b).value, ...read($("fieldset", b)) }));
}
export function serverDetails({ spec: s, facts }) {
  const vm = s.params,
    sec = s.security,
    m = s.machine;
  const modes = sec
    ? "专属入站规则"
    : s.product === "gcp.server"
      ? "沿用 VPC 策略"
      : "引用已有安全组";
  const rows = (s.apps || []).map((a) => [
    esc(a.name) + " · " + esc(a.version),
    esc(a.cpus) + " 核 / " + esc(a.memory) + " MB",
    "TCP " + esc(a.port),
    esc(sec?.sources[a.name]?.join(", ") || "仅本机"),
  ]);
  for (const rule of sec?.custom || [])
    rows.push([
      esc(rule.description),
      "自定义",
      esc(
        rule.protocol.toUpperCase() +
          " " +
          rule.port +
          (rule.end ? "–" + rule.end : ""),
      ),
      esc(rule.source),
    ]);
  return `<section class="card stack"><div class="between"><h2>主机与访问配置</h2>${badge(modes)}</div>
 <div class="grid"><div>实例规格　<b>${esc(vm.instance_type || vm.machine_type || "默认")}</b></div><div>子网　${esc(vm.subnet_id || vm.vswitch_id || vm.subnetwork)}</div>
 <div>内网 IP　${esc(facts.private_ip || m?.private_ip || "自动分配")}</div><div>附加盘　${m?.data_disk_gb ? esc(m.data_disk_gb) + " GiB" : "未配置"}</div></div>
 ${rows.length ? table(["组件或用途", "资源限制", "主机端口", "期望访问来源"], rows) : ""}
 ${s.apps?.length && !s.agent ? "<small>此处展示期望配置。来宾机健康状态尚未回传，请在主机查看 /etc/atlas/initialized 和容器健康状态。</small>" : ""}
 ${
   facts.related?.length
     ? table(
         ["云端关联对象", "最近回读的资源 ID"],
         facts.related.map((r) => [esc(r.address), esc(r.id)]),
       )
     : ""
 }
 </section>`;
}
export async function review(spec, submit, managed = false) {
  const r = await api("cloud/review", spec);
  modal(
    managed ? "核对变更方案" : spec.external ? "核对纳管方案" : "核对创建方案",
    `<div class="between"><h2>${esc(spec.name)}</h2>${badge(r.live ? "真实云端 · " + (r.account || "默认身份") : "本地预览", r.live ? "bad" : "")}</div>
<p>${esc([spec.project, spec.environment, spec.product, spec.region].join(" / "))}</p>
${spec.product.endsWith(".server") ? `<div class="note">${esc(spec.params.instance_type || spec.params.machine_type || "默认规格")} · ${esc(spec.params.ami || spec.params.image_id || spec.params.image || "默认镜像")} · ${esc(spec.params.subnet_id || spec.params.vswitch_id || spec.params.subnetwork)} · ${spec.machine?.protected ? "删除保护已开启" : "请核对删除保护"} · ${spec.params.associate_public_ip_address || spec.params.public || spec.params.internet_max_bandwidth_out ? "申请公网访问" : "未申请公网 IP"}</div>` : ""}
${
  r.ipam?.length
    ? table(
        ["IPAM 登记检查", "地址总数", "项目环境内重叠", "建议空闲段"],
        r.ipam.map((x) => [
          esc(x.cidr),
          x.addresses,
          x.conflict ? "重叠" : "未发现",
          esc(x.suggestion || "—"),
        ]),
      )
    : ""
}
${networkSummary(spec.foundation, spec.product.split(".")[0])}
<section class="card stack"><h3>${r.resources.length} 个受管对象</h3>${r.resources.map((v) => `<code>${esc(v)}</code>`).join("")}</section>
${
  r.group
    ? `<section class="card stack"><h3>${esc(r.group)} · 入站策略</h3>${table(
        ["用途", "协议", "端口", "来源"],
        r.rules.map((v) => [
          esc(v.description),
          esc(v.protocol),
          v.port === v.end ? v.port : v.port + "–" + v.end,
          esc(v.source),
        ]),
        "无显式入站规则",
      )}</section>`
    : ""
}
${
  spec.apps.length
    ? `<section class="card stack"><h3>启动组件 · ${spec.agent ? (spec.agent_pool ? "同 VPC 自动调度 " : "VPC Worker ") + esc(spec.agent_vpc) : "首次启动"}</h3>${table(
        ["名称", "版本", "主机端口", "监听范围", "采集端"],
        spec.apps.map((a) => [
          esc(a.name),
          esc(a.version),
          a.port,
          spec.security?.sources[a.name] ? "网络接口" : "仅本机",
          [a.metrics ? "指标" : "", a.collect_logs ? "日志" : ""]
            .filter(Boolean)
            .join(" / ") || "未开启",
        ]),
      )}</section>`
    : ""
}
<div class="note">${r.warnings.map(esc).join("<br>")}${r.dual ? "<p>本连接要求另一名授权成员应用计划。</p>" : ""}</div>
${btn(!r.live ? "保存本地预览" : spec.external && !managed ? "提交纳管" : "提交云端计划", "confirmPlan", "primary")}`,
  );
  $("#confirmPlan").onclick = async (e) => {
    e.target.disabled = true;
    try {
      await submit();
      hide();
    } finally {
      e.target.disabled = false;
    }
  };
}
