import {
  $,
  all,
  esc,
  btn,
  select,
  field,
  read,
  options,
  table,
  notify,
} from "./base.js";
import { chooseLease } from "./ipam.js";
import { networkTools, planGraph } from "./network-tools.js";
const roles = {
  public: "公有",
  private: "业务私网",
  isolated: "无默认路由",
  egress: "NAT 出口",
};
const nats = {
  none: "不创建 NAT",
  shared: "共享 NAT",
  zonal: "每个业务可用区一个 NAT",
};
const endpoints = {
  aws: {
    s3: "S3 网关",
    dynamodb: "DynamoDB 网关",
    ssm: "Systems Manager",
    ssmmessages: "SSM Messages",
    ec2messages: "EC2 Messages",
    "ecr.api": "ECR API",
    "ecr.dkr": "ECR Docker",
    logs: "CloudWatch Logs",
    secretsmanager: "Secrets Manager",
    sts: "STS",
    kms: "KMS",
  },
  ali: { oss: "OSS 网关" },
  gcp: { google: "Private Google Access" },
};

export function networkSummary(f, cloud, facts = {}) {
  if (!f) return "";
  const first = f.subnets.find(
    (x) => x.role === "public" || x.role === "egress",
  );
  const lookup = new Map((facts.related || []).map((x) => [x.address, x.id]));
  const subType = {
    aws: "aws_subnet",
    ali: "alicloud_vswitch",
    gcp: "google_compute_subnetwork",
  }[cloud];
  return `<section class="card stack"><h3>网络基座 · ${esc(nats[f.nat])}</h3>${planGraph(f, cloud)}${table(
    ["子网", "用途", "IPv4 网段", "可用区", "互联网出口"],
    f.subnets.map((x) => {
      const id = lookup.get(subType + ".net_" + x.name);
      const out =
        x.role === "public"
          ? "IGW"
          : x.role === "egress"
            ? "NAT 所在交换机"
            : x.role === "isolated"
              ? "无"
              : cloud === "gcp"
                ? f.nat === "none"
                  ? "默认路由，无 NAT"
                  : "Cloud NAT"
                : f.nat === "zonal"
                  ? "NAT · " + x.zone
                  : f.nat === "shared"
                    ? "NAT · " + (first?.name || "缺少出口")
                    : "无";
      return [
        esc(x.name) + (id ? "<br>" + esc(id) : ""),
        roles[x.role] + (x.public_ip ? " · 自动公网 IP" : ""),
        esc(x.cidr),
        esc(x.zone || "区域级"),
        esc(out),
      ];
    }),
  )}
 <div>${cloud === "gcp" ? "VPC 防火墙" : "共享安全组"} · ${f.ports.length ? "内网 TCP " + esc(f.ports.join(", ")) : "不放通入站"}</div>
 ${f.restrict_default ? "<div>新 VPC 原生 default 组清空全部规则</div>" : ""}
 ${f.flow_bucket ? "<div>全部流日志 → " + esc(f.flow_bucket) + "</div>" : ""}
 ${f.services_cidr ? "<div>私有服务访问 · " + esc(f.services_cidr) + "</div>" : ""}
 <div>私网访问 · ${esc(f.endpoints.map((k) => endpoints[cloud][k]).join("、") || "未选")} ${esc(f.bucket || "")}</div>
 ${
   lookup.size
     ? table(
         ["关联对象", "云端 ID"],
         [...lookup].map(([k, v]) => [esc(k), esc(v)]),
       )
     : ""
 }</section>`;
}

export function foundationPanel(
  form,
  cloud,
  old,
  inventory,
  direct,
  locked,
  routeLocks,
) {
  const f = old?.foundation,
    aws = cloud === "aws",
    gcp = cloud === "gcp";
  const region = () => form.elements.region.value;
  const cidr = $("#params [name=cidr_block]");
  const mode = $("#foundation");
  const choices = gcp
    ? { private: roles.private }
    : aws
      ? {
          public: roles.public,
          private: roles.private,
          isolated: roles.isolated,
        }
      : {
          egress: roles.egress,
          private: roles.private,
          isolated: roles.isolated,
        };
  const selected = f?.endpoints || (aws ? ["s3"] : gcp ? ["google"] : []);
  mode.innerHTML = `<section class="card stack"><div class="between"><h2>网络交付范围</h2>${select("netMode", "创建方式", { full: "网络基座 · 一次配置", single: "仅创建 VPC" }, f || (!old && direct) ? "full" : "single")}</div>
 <div id="topology" class="stack">
 <p class="muted">${aws ? "公有子网关联互联网网关。业务私网通过 NAT 出站，无默认路由子网仅保留内部路由及已选网关端点。" : gcp ? "区域级子网沿用 VPC 默认互联网路由。无外部 IP 的实例可通过 Cloud NAT 出站。" : "业务交换机关联独立路由表和 SNAT。共享 NAT 使用一个专用出口交换机。"} 提交应用后只可追加路由。</p>
 ${old ? (f?.reservation ? '<div class="note">已绑定地址池预留，调整配置需保留地址范围。</div>' : "") : `<div class="row">${select("lease", "地址池预留", { "": "不绑定预留" })}${btn("读取可用预留", "loadLease")}<a class="link" href="#ipam">管理地址池</a></div><small id="leaseNote">按当前项目和环境读取。选择预留将按模板重新划分子网。</small>`}
 <div class="row">${btn(gcp ? "双子网共享出口" : "双区共享出口", "sharedPreset")}${aws ? btn("双区独立出口", "zonePreset") : ""}${btn("仅私网 · 无 NAT", "isolatedPreset")}</div>
 <small>未手工修改子网时，变更 VPC 网段或区域将自动重排。选择模板会覆盖现有子网。可用区建议值请与账号实际可用区核对。</small>
 <div class="grid">${select("natMode", "互联网出口", aws ? nats : { none: nats.none, shared: nats.shared }, f?.nat || "shared")}${cloud === "ali" ? field("mbps", "EIP 带宽 Mbps", f?.bandwidth || 10, "number", "min=1 max=200 required") : ""}${field("sharedPorts", gcp ? "VPC 内允许的 TCP 端口" : "共享安全组 · VPC 内允许的 TCP 端口", f?.ports.join(",") || "", "text", 'placeholder="留空拒绝入站，多个端口以逗号分隔"')}</div>
 <div class="between"><h3>子网与自动路由</h3>${btn("＋ 添加子网", "moreSub")}</div>
 <datalist id="zoneChoices">${options(inventory?.zones || [])}</datalist>
 <div id="subnetRows" class="stack"></div>
 <h3>云服务私网访问</h3>
 <div class="grid" id="netEndpoints">${Object.entries(endpoints[cloud])
   .map(([k, v]) => field(k, v, selected.includes(k), "checkbox"))
   .join("")}</div>
 ${gcp ? "" : field("bucket", aws ? "限制 S3 桶名（留空沿用端点默认策略）" : "OSS 授权桶名（启用 OSS 时必填）", f?.bucket)}
 ${aws ? field("restrictDefault", "清空新 VPC 自带 default 组的出入站规则，业务使用独立共享组", f?.restrict_default, "checkbox") + field("flowBucket", "VPC 流日志 · 已有 S3 目标桶名（留空关闭）", f?.flow_bucket) : gcp ? field("servicesCidr", "私有服务访问预留网段，供 Cloud SQL 等使用（留空关闭）", f?.services_cidr, "text", 'placeholder="例如 10.40.0.0/16"') : ""}
 <div class="note" id="netNote"></div></div><div class="stack" id="networkTools"></div></section>`;
  const tools = networkTools(cloud, f, locked, routeLocks);
  const topology = $("#topology"),
    rows = $("#subnetRows"),
    toggle = $("[name=netMode]"),
    nat = $("[name=natMode]");
  if (gcp) $("#sharedPreset").textContent = "双子网 · 共享出口";
  let edited = !!f;
  rows.oninput = () => {
    edited = true;
  };
  rows.onchange = () => {
    edited = true;
  };
  const recalculate = () => {
    if (!edited && mode.isConnected && rows.isConnected && !topology.hidden)
      preset(nat.value);
  };
  if (cidr) cidr.onchange = recalculate;
  form.elements.region.onchange = recalculate;
  nat.onchange = () => {
    if (!edited && cloud === "ali") preset(nat.value);
    count();
  };
  function count() {
    const priv = all(".netrow", rows)
      .map(read)
      .filter((x) => x.role === "private");
    const units =
      nat.value === "none"
        ? 0
        : nat.value === "shared"
          ? 1
          : new Set(priv.map((x) => x.zone)).size;
    const interfaces = all("#netEndpoints input:checked").filter(
      (x) => aws && !["s3", "dynamodb"].includes(x.name),
    );
    tools.update(
      all(".netrow", rows).map(read),
      units,
      interfaces.length,
      new Set(priv.map((s) => s.zone)).size,
    );
    $("#netNote").textContent =
      rows.children.length +
      " 条子网 · " +
      units +
      " 个 NAT" +
      (gcp
        ? " · 使用网络级防火墙，启用 NAT 时同时启用私有 Google 访问。"
        : " · " + units + " 个 EIP · 1 个共享安全组。") +
      (aws
        ? "接口端点 " +
          interfaces.length +
          " 个，每区选择首个业务私网。网关端点关联全部基座子网路由表。"
        : "") +
      " NAT、流量、公网 IP 和接口端点可能产生费用。";
  }
  function add(s) {
    const div = document.createElement("div");
    div.className = "netrow";
    div.innerHTML =
      field("name", "子网短名", s.name, "text", "required") +
      field("cidr", "IPv4 CIDR", s.cidr, "text", "required") +
      (gcp
        ? ""
        : field(
            "zone",
            "可用区",
            s.zone,
            "text",
            "list=zoneChoices required",
          )) +
      select("role", "用途", choices, s.role) +
      (aws ? field("public_ip", "自动公网 IP", s.public_ip, "checkbox") : "") +
      '<button type="button" class="link danger">移除</button>';
    const role = $("select", div);
    function change() {
      if (aws) {
        const ip = $("[name=public_ip]", div);
        ip.disabled = role.value !== "public";
        if (ip.disabled) ip.checked = false;
      }
      count();
    }
    role.onchange = change;
    $("button", div).onclick = () => {
      edited = true;
      div.remove();
      count();
    };
    rows.append(div);
    change();
  }
  let reserved = "";
  if (!old)
    chooseLease(form, (value) => {
      reserved = value;
      if (cidr) {
        cidr.readOnly = !!value;
        if (value) cidr.value = value;
      }
      if (value) preset(nat.value);
    });
  function preset(type) {
    const value = reserved || cidr?.value || "10.20.0.0/16";
    const [address, prefix] = value.split("/");
    const octets = address.split(".").map(Number);
    const bits = Number(prefix);
    if (
      octets.length !== 4 ||
      octets.some((n) => !Number.isInteger(n) || n < 0 || n > 255) ||
      !Number.isInteger(bits) ||
      bits < 16 ||
      bits > 26
    )
      return notify("自动划分需要 /16 到 /26 的 VPC 网段，可自行编辑子网");
    const base = octets.reduce((a, v) => a * 256 + v, 0);
    if (base % 2 ** (32 - bits)) return notify("请先对齐 VPC 网段");
    if (cidr && toggle.value === "full") cidr.value = value;
    const mask = Math.max(bits + 2, 24);
    const zones = inventory?.zones || [];
    const zone = (i) =>
      gcp ? "" : zones[i] || region() + (aws ? "" : "-") + (i ? "b" : "a");
    edited = false;
    rows.innerHTML = "";
    nat.value = type;
    function next(name, role, i) {
      const id = base + rows.children.length * 2 ** (32 - mask);
      add({
        name,
        role,
        zone: zone(i),
        cidr:
          [24, 16, 8, 0].map((n) => (id >>> n) & 255).join(".") + "/" + mask,
      });
    }
    if (type !== "none" && !gcp) {
      next("edge-a", aws ? "public" : "egress", 0);
      if (aws) next("edge-b", "public", 1);
    }
    next("app-a", "private", 0);
    next("app-b", "private", 1);
  }
  $("#sharedPreset").onclick = () => preset("shared");
  if (aws) $("#zonePreset").onclick = () => preset("zonal");
  $("#isolatedPreset").onclick = () => preset("none");
  $("#moreSub").onclick = () => {
    edited = true;
    add({ role: "private" });
  };
  topology.oninput = count;
  $("#prices").oninput = count;
  if (f) f.subnets.forEach(add);
  else if (toggle.value === "full") preset("shared");
  function change() {
    topology.hidden = toggle.value !== "full";
    if (cidr && reserved) cidr.readOnly = !topology.hidden;
    if (cidr && reserved && !topology.hidden) cidr.value = reserved;
    $("#networkTools").hidden = topology.hidden;
    all("#networkTools input,#networkTools select").forEach(
      (n) => (n.disabled = topology.hidden),
    );
    if (!topology.hidden && !rows.children.length) preset("shared");
    all("input,select", topology).forEach((n) => {
      if (n.name !== "public_ip") n.disabled = topology.hidden;
    });
    const auto = $("#params [name=auto_create_subnetworks]");
    if (auto) {
      if (!topology.hidden) auto.checked = false;
      auto.disabled = !topology.hidden;
    }
    if (!topology.hidden && cidr && !cidr.value) cidr.value = "10.20.0.0/16";
  }
  toggle.onchange = change;
  change();
  count();
  if (old && !f && locked) toggle.disabled = true;
  if (locked && f) {
    topology.inert = true;
    toggle.disabled = true;
    $("#params").inert = true;
  }
  return () => ({
    foundation: topology.hidden
      ? null
      : {
          ...tools.values(),
          reservation: f?.reservation || $("[name=lease]")?.value || "",
          subnets: all(".netrow", rows).map(read),
          nat: nat.value,
          ports: $("[name=sharedPorts]")
            .value.split(",")
            .map((x) => x.trim())
            .filter(Boolean)
            .map(Number),
          endpoints: all("#netEndpoints input:checked").map((n) => n.name),
          bucket: $("[name=bucket]")?.value.trim() || "",
          restrict_default: !!$("[name=restrictDefault]")?.checked,
          flow_bucket: $("[name=flowBucket]")?.value.trim() || "",
          services_cidr: $("[name=servicesCidr]")?.value.trim() || "",
          bandwidth: Number($("[name=mbps]")?.value || 10),
        },
  });
}
