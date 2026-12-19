import {
  $,
  esc,
  api,
  all,
  btn,
  badge,
  clouds,
  cats,
  head,
  modal,
  hide,
  read,
  field,
  select,
  page,
  date,
  table,
} from "./base.js";
const states = {
  pending: "等待验证",
  checking: "验证中",
  verified: "待启用",
  enabled: "已启用",
  paused: "已暂停",
  failed: "验证失败",
};
const verbs = {
  limits: "配额与预算",
  rotate: "更换凭据",
  verify: "重新验证",
  enable: "启用真实执行",
  pause: "暂停",
  remove: "移除",
};
export async function accounts() {
  const { items, available } = await api("cloud/connections");
  page(
    head(
      "云账号",
      "每个连接只服务于指定的项目、环境和区域。",
      '<a class="button" href="#agents">VPC Worker</a>' +
        btn("刷新", "reloadAccounts") +
        (available ? btn("＋ 接入云账号", "connect", "primary") : ""),
    ) +
      `<section class="metrics">${Object.entries(clouds)
        .map(
          ([id, name]) =>
            `<article class="card metric"><span>${name}</span><b>${items.filter((a) => a.cloud === id && a.status === "enabled").length}</b><small>已启用 / 共 ${items.filter((a) => a.cloud === id).length} 个连接</small></article>`,
        )
        .join(
          "",
        )}<article class="card metric"><span>双人复核</span><b>${items.filter((a) => a.dual).length}</b><small>需要另一位成员应用</small></article></section>
<div class="note">${available ? "接入后只读取身份与网络。核对云账号 ID 后手动启用，再到创建页选择该连接。实际应用计划会产生云费用。" : "此实例已禁用云账号接入。"}</div>
<section class="card stack"><h2>账号与授权范围</h2>${table(
        ["连接", "范围", "验证状态", "发现资源", "操作"],
        items.map((a, i) => [
          `<b>${esc(a.name)}</b><br>${clouds[a.cloud]} · ${esc(a.account || "尚未验证")}`,
          esc(a.project + " / " + a.environment) + "<br>" + esc(a.region),
          badge(
            states[a.status],
            a.status === "enabled" ? "ok" : a.status === "failed" ? "bad" : "",
          ) +
            `<br><small>${esc(a.message)} ${a.checked ? date(a.checked) : ""}${a.dual ? " · 双人复核" : ""}</small>`,
          `${a.inventory.subnets?.length || 0} 子网<br>${a.inventory.zones?.length || 0} 可用区`,
          btn(verbs.limits, "limits" + i, "link") +
            (a.status === "enabled"
              ? ["pause"]
              : a.status === "verified"
                ? ["enable", "verify", "remove"]
                : ["pending", "checking"].includes(a.status)
                  ? ["pause"]
                  : ["verify", "rotate", "remove"]
            )
              .map((v) =>
                btn(verbs[v], v + i, v === "enable" ? "primary" : "link"),
              )
              .join(""),
        ]),
        "还没有连接。先添加一个测试项目使用的云账号。",
      )}</section>`,
  );
  $("#reloadAccounts").onclick = accounts;
  if ($("#connect")) $("#connect").onclick = () => register();
  items.forEach((a, i) =>
    Object.keys(verbs).forEach((action) => {
      const b = $("#" + action + i);
      if (b)
        b.onclick = async () => {
          if (action === "limits") return limits(a);
          if (action === "rotate") return register(a);
          if (
            action !== "verify" &&
            !confirm(
              verbs[action] +
                " · " +
                a.name +
                " / " +
                (a.account || a.region) +
                "？" +
                (action === "enable"
                  ? "该项目获得授权的成员将可以执行真实云操作。"
                  : ""),
            )
          )
            return;
          await api("cloud/connections/" + a.id + "/" + action, {});
          await accounts();
        };
    }),
  );
  const current = $("#reloadAccounts");
  if (items.some((a) => ["pending", "checking"].includes(a.status)))
    setTimeout(() => {
      if (current.isConnected && !$("#modal").open) accounts();
    }, 3500);
}
function register(existing) {
  modal(
    existing ? "更换凭据 · " + existing.name : "接入云账号",
    `<form class="stack" id="register"><div class="grid">
${select("cloud", "云平台", clouds)}${field("name", "连接名称（英文、数字、短横线）", "", "text", "required")}
${field("project", "项目", "default", "text", "required")}${field("environment", "环境", "dev", "text", "required")}
${field("region", "区域", "ap-southeast-1", "text", "required")}${field("dual", "要求计划与应用由不同成员完成", false, "checkbox")}</div>
<div class="stack" id="keys"></div><div class="note">仅在本机或 HTTPS 入口提交。请用独立、最小权限的云身份。凭据加密保存，界面不回显。请确保具备读取账号、子网、安全组和可用区的权限。</div><button class="primary">保存并只读验证</button></form>`,
  );
  const f = $("#register");
  if (existing) {
    for (const input of all(".grid input,.grid select", f)) {
      input.disabled = true;
      input.value = existing[input.name];
      if (input.type === "checkbox") input.checked = existing.dual;
    }
  }
  $("#modal").onclose = () => {
    f.reset();
    $("#modal").onclose = null;
  };
  const change = () => {
    const g = f.elements.cloud.value === "gcp";
    if (!existing)
      f.elements.region.value = g ? "asia-southeast1" : "ap-southeast-1";
    $("#keys").innerHTML = g
      ? (existing
          ? ""
          : field("gcp", "Google Cloud 项目 ID", "", "text", "required")) +
        '<label>服务账号 JSON<textarea name="secret" required spellcheck="false" autocomplete="off"></textarea></label>'
      : field(
          "access",
          "Access Key ID",
          "",
          "text",
          "required autocomplete=off",
        ) +
        field(
          "secret",
          "Access Key Secret",
          "",
          "password",
          "required autocomplete=new-password",
        ) +
        field(
          "token",
          "临时会话令牌（可选）",
          "",
          "password",
          "autocomplete=new-password",
        );
  };
  f.elements.cloud.onchange = change;
  change();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const b = $("button", f);
    b.disabled = true;
    try {
      await api(
        existing
          ? "cloud/connections/" + existing.id + "/credentials"
          : "cloud/connections",
        read(f),
        existing ? "PUT" : "POST",
      );
      f.reset();
      hide();
      await accounts();
    } finally {
      b.disabled = false;
    }
  };
}
export async function limits(a, onChange) {
  const url = "cloud/connections/" + a.id + "/limits";
  const p = await api(url);
  const money = (v) => (v / 100).toFixed(2);
  modal(
    "配额与预算 · " + a.name,
    `<form class="stack" id="limits">
 <div class="note">按主资源记录计数，随主机创建的安全组和磁盘不单独计数。数量留空表示不限，填 0 暂停新增。预算为 0 时不限制金额。</div>
 <div class="grid">${select("currency", "币种", ["USD", "CNY", "MYR"], p.currency)}${field("budget", "月度预算", money(p.budget), "number", "required min=0 step=0.01")}</div>
 <h3>已计价月额　${money(p.used)} ${esc(p.currency)}</h3>
 ${p.missing.length ? '<div class="note">尚未计价的类别　' + p.missing.map((k) => esc(cats[k])).join("、") + "</div>" : ""}
 ${table(
   ["类型", "已占用", "数量上限", "内部月单价"],
   Object.entries(cats).map(([k, v]) => [
     v,
     p.counts[k] || 0,
     field(
       "cap_" + k,
       v + "上限",
       p.caps[k] ?? "",
       "number",
       "min=0 max=1000000",
     ),
     field(
       "rate_" + k,
       v + "单价",
       p.rates[k] ? money(p.rates[k]) : "",
       "number",
       "min=0.01 step=0.01",
     ),
   ]),
 )}
 <small>金额按类别固定单价估算。启用预算后，缺少单价将阻止新增。应用或导入时占用额度，失败也保留。调整币种不会换算金额。</small>
 <button class="primary">保存并查看用量</button></form>`,
  );
  $("#limits").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target.elements;
    const data = {
      currency: f.currency.value,
      budget: Math.round(f.budget.value * 100),
      caps: {},
      rates: {},
    };
    for (const k of Object.keys(cats)) {
      if (f["cap_" + k].value !== "")
        data.caps[k] = Number(f["cap_" + k].value);
      if (f["rate_" + k].value !== "")
        data.rates[k] = Math.round(f["rate_" + k].value * 100);
    }
    const result = await api(url, data, "PUT");
    if (!e.target.isConnected || !$("#modal").open) return;
    onChange?.(result);
    await limits(a, onChange);
  };
}
