import { $, all, btn, esc, field, read, select, table } from "./base.js";

export function paths(lines) {
  return `<div class="paths" aria-label="子网路径图">${lines.map((line) => `<div>${line.map((x) => `<span>${esc(x)}</span>`).join('<b aria-hidden="true">→</b>')}</div>`).join("")}</div>`;
}

export function networkTools(cloud, f, locked, routeLocks) {
  const aws = cloud === "aws",
    gcp = cloud === "gcp";
  const box = $("#networkTools");
  const targets = aws
    ? { peer: "申请 VPC 对等连接", transit: "已附加的中转网关" }
    : gcp
      ? { ip: "下一跳 IP" }
      : { instance: "ECS 实例" };
  box.innerHTML = `<datalist id="localSubs"></datalist><div id="basePolicy" class="stack">
 ${field("strict_ipam", "严格 IPAM · 与同项目同环境登记网段重叠时阻止提交", f?.strict_ipam, "checkbox")}
 ${
   aws
     ? `<details ${f?.acl_rules?.length ? "open" : ""}><summary>子网网络 ACL</summary>
 <div class="stack"><small>自定义 ACL 只绑定下列子网。未匹配流量拒绝，必须单独配置回程。全部协议使用端口 0 到 0。</small>
 ${field("aclSubs", "子网短名，以逗号分隔", f?.acl_subnets?.join(","))}
 <div id="aclList" class="stack"></div>${btn("添加 ACL 规则", "addAcl")}</div></details>`
     : ""
 }
 </div>
 <details ${locked || f?.routes?.length ? "open" : ""}><summary>自定义路由${aws ? "与 VPC 对等连接" : ""}</summary>
 <div class="stack"><small>${aws ? "新建同账号同区域的对等请求，仅配置本端路由。对端需接受并配置回程。使用中转网关前需完成 VPC 附加。" : gcp ? "全网生效，下一跳需要子网内已开启转发的实例 IP。" : "请在基座建成并部署转发 ECS 后追加实例路由。"} 应用后只可追加路由。</small>
 <div class="stack" id="routeRows"></div>${btn("添加路由", "addRoute")}</div></details>
 <details><summary>月度成本试算</summary><small>按区域报价填写同币种月单价，流量按 GB 填写。仅本页试算，留空项目不计费，不含税费和折扣。</small>
 <div class="grid" id="prices">${[["natPrice", "每个 NAT / 月"], ...(!gcp ? [["ipPrice", "每个 EIP / 月"]] : []), ...(aws ? [["endpointPrice", "每个接口端点每区 / 月"]] : []), ["traffic", "预计流量 GB"], ["gbPrice", "综合单价 / GB"], ["other", "其他费用 / 月"]].map(([key, label]) => field(key, label, "", "number", "min=0 step=any")).join("")}</div>
 <strong id="costTotal"></strong></details>`;
  $("#basePolicy").inert = !!locked;
  function row(parent, html, fixed) {
    const el = document.createElement("div");
    el.className = "card grid";
    el.innerHTML = html + (fixed ? "" : '<button type="button">移除</button>');
    el.inert = !!fixed;
    if (!fixed) $("button", el).onclick = () => el.remove();
    $(parent).append(el);
  }
  function route(r = {}, fixed = false) {
    row(
      "#routeRows",
      (gcp
        ? field(
            "priority",
            "优先级",
            r.priority ?? 1000,
            "number",
            "required min=0 max=65535",
          )
        : field(
            "subnet",
            "子网短名",
            r.subnet,
            "text",
            "list=localSubs required",
          )) +
        field("destination", "目的 CIDR", r.destination, "text", "required") +
        select("target", "下一跳类型", targets, r.target) +
        field(
          "next_hop",
          aws ? "对端 VPC / TGW ID" : gcp ? "内网 IP" : "实例 ID",
          r.next_hop,
          "text",
          "required",
        ),
      fixed,
    );
  }
  function rule(r = {}) {
    row(
      "#aclList",
      field(
        "number",
        "规则号",
        r.number ?? 100,
        "number",
        "required min=1 max=32766",
      ) +
        select("direction", "方向", { in: "入站", out: "出站" }, r.direction) +
        select("action", "操作", { deny: "拒绝", allow: "允许" }, r.action) +
        field("cidr", "来源 / 目的 CIDR", r.cidr, "text", "required") +
        select(
          "protocol",
          "协议",
          { tcp: "TCP", udp: "UDP", all: "全部" },
          r.protocol,
        ) +
        ["start", "end"]
          .map((k) =>
            field(
              k,
              k === "start" ? "起始端口" : "结束端口",
              r[k] ?? 443,
              "number",
              "required min=0 max=65535",
            ),
          )
          .join(""),
      locked,
    );
  }
  $("#addRoute").onclick = () => route();
  if (aws) $("#addAcl").onclick = () => rule();
  f?.routes?.forEach((r, i) =>
    route(r, locked && i < (routeLocks ?? f.routes.length)),
  );
  f?.acl_rules?.forEach(rule);
  return {
    update(subs, nats, interfaces, zones) {
      $("#localSubs").innerHTML = subs
        .map((s) => `<option value="${esc(s.name)}"></option>`)
        .join("");
      const v = read($("#prices"));
      const count = interfaces * zones;
      const total =
        nats * (v.natPrice + (v.ipPrice || 0)) +
        count * (v.endpointPrice || 0) +
        v.traffic * v.gbPrice +
        v.other;
      const missing = [
        [nats, "natPrice", "NAT"],
        [nats && !gcp, "ipPrice", "EIP"],
        [count, "endpointPrice", "接口端点"],
        [v.traffic, "gbPrice", "流量"],
        [v.gbPrice, "traffic", "流量用量"],
      ]
        .filter(
          ([required, k]) =>
            required && $("#prices [name=" + k + "]").value === "",
        )
        .map((r) => r[2]);
      $("#costTotal").textContent =
        `${nats} 个 NAT${gcp ? "" : " · " + nats + " 个 EIP"}${aws ? " · " + count + " 个接口端点可用区" : ""} · ${all("#prices input").some((x) => x.value !== "") ? "月度小计 " + total.toFixed(2) + (missing.length ? " · 未计入 " + missing.join("、") : "") : "待填写单价"}`;
    },
    values() {
      return {
        routes: all("#routeRows > div").map(read),
        strict_ipam: $("[name=strict_ipam]").checked,
        acl_rules: all("#aclList > div").map(read),
        acl_subnets: ($("[name=aclSubs]")?.value || "")
          .split(",")
          .map((x) => x.trim())
          .filter(Boolean),
      };
    },
  };
}

export function planGraph(f, cloud) {
  const routes = f.routes || [],
    acl = f.acl_rules || [];
  return (
    paths(
      f.subnets.map((s) => {
        const targets = routes
          .filter((r) => !r.subnet || r.subnet === s.name)
          .map((r) => r.destination + " → " + r.next_hop);
        const via =
          s.role === "public"
            ? "IGW"
            : s.role === "egress"
              ? "NAT 出口"
              : s.role === "isolated"
                ? "无默认路由"
                : f.nat === "zonal"
                  ? "NAT " + s.zone
                  : f.nat === "shared"
                    ? "共享 NAT"
                    : cloud === "gcp"
                      ? "默认路由"
                      : "无默认路由";
        return [
          s.name + " · " + s.cidr,
          cloud === "gcp" ? "VPC 路由" : "路由表 " + s.name,
          [via, ...targets].join(" · "),
        ];
      }),
    ) +
    (routes.length
      ? table(
          ["范围", "目的地", "类型", "下一跳", "优先级"],
          routes.map((r) =>
            [
              r.subnet || "全网",
              r.destination,
              r.target,
              r.next_hop,
              cloud === "gcp" ? r.priority : "—",
            ].map(esc),
          ),
        )
      : "") +
    (acl.length
      ? "<b>网络 ACL · " +
        esc(f.acl_subnets.join(", ")) +
        "</b>" +
        table(
          ["规则", "方向", "操作", "CIDR", "协议", "端口"],
          acl.map((r) =>
            [
              r.number,
              r.direction,
              r.action,
              r.cidr,
              r.protocol,
              r.start + "–" + r.end,
            ].map(esc),
          ),
        )
      : "")
  );
}
