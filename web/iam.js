import {
  $,
  all,
  esc,
  api,
  hide,
  field,
  select,
  badge,
  btn,
  table,
  head,
  read,
  page,
  modal,
  date,
} from "./base.js";
const dims = {
  connection: "云账号",
  project: "项目",
  environment: "环境",
  cloud: "云（aws / ali / gcp / local）",
  category: "类型（network / server / k8s / lb / database / cluster）",
  cluster: "集群别名",
  namespace: "名称空间",
  resource: "对象（云资源名或 Kind/name）",
};
const verbs = {
  deploy: "VPC Worker 部署中间件",
  firewall: "联建安全组与网络基座",
  view: "查看",
  ipam_view: "查看地址池",
  ipam: "管理地址池及分配",
  discover: "发现整类云资源",
  plan: "计划",
  apply: "应用",
  import: "纳管",
  refresh: "同步",
  monitor: "巡检",
  operate: "机器维护与事件认领",
  logs: "日志",
  scale: "伸缩",
  restart: "重启",
  rollout: "发布与回滚",
  edit: "YAML 变更",
};
export async function access() {
  const [{ users, rules, actions }, { items }] = await Promise.all([
    api("iam/access"),
    api("cloud/connections"),
  ]);
  const accounts = {
    "*": "所有范围（含未来账号）",
    local: "未绑定云账号（含集群操作）",
    ...Object.fromEntries(
      items.map((a) => [
        a.id,
        a.name + " · " + a.project + " / " + a.environment,
      ]),
    ),
  };
  page(
    head(
      "用户与授权",
      "成员继承用户组权限，匹配的拒绝规则优先。",
      btn("添加账号", "add") + btn("新增授权", "grant", "primary"),
    ) +
      `<section class="card stack"><h2>用户与用户组</h2>${table(
        ["账号", "所属组", "状态", "操作"],
        users.map((u, i) => [
          esc(u.name),
          esc(u.teams.join(" · ")),
          u.disabled ? badge("禁用", "bad") : badge("正常", "ok"),
          btn("编辑", "user" + i, "link"),
        ]),
      )}</section>
<section class="card stack"><h2>角色绑定</h2>${table(
        ["主体", "角色", "效果", "权限", "生效范围", "操作"],
        rules.map((r) => [
          esc(r.subject),
          esc(r.role),
          r.deny ? badge("拒绝", "bad") : badge("允许", "ok"),
          esc(r.actions.map((v) => verbs[v] || v).join("、")),
          Object.keys(dims)
            .filter((k) => (r[k] ?? "*") !== "*")
            .map((k) =>
              esc(
                k === "connection"
                  ? "云账号 · " + (accounts[r[k]] || r[k])
                  : k + " = " + r[k],
              ),
            )
            .join("<br>") || "所有范围",
          btn("撤销", "remove" + r.id, "link danger"),
        ]),
      )}</section>`,
  );
  function edit(u) {
    modal(
      u ? "编辑账号" : "添加账号",
      `<form class="stack" id="account">${field("name", "本地用户名，或 ldap:用户名 / oidc:sub / aad:sub", u?.name, "text", u ? "readonly" : "required")}${field("password", "本地密码至少 12 位，保留原密码或外部账号请留空", "", "password", "autocomplete=new-password")}${field("teams", "所属组，英文逗号分隔", u?.teams.join(","))}${field("disabled", "禁用账号", u?.disabled, "checkbox")}<button class="primary">保存账号</button></form>`,
    );
    $("#account").onsubmit = async (e) => {
      e.preventDefault();
      const b = read(e.target);
      b.password = e.target.elements.password.value;
      b.teams = b.teams
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      await api("iam/users", b, "PUT");
      hide();
      if (b.name === "admin") location.reload();
      else await access();
    };
  }
  $("#add").onclick = () => edit();
  users.forEach((u, i) => ($("#user" + i).onclick = () => edit(u)));
  rules.forEach(
    (r) =>
      ($("#remove" + r.id).onclick = async () => {
        if (confirm("确认撤销这条绑定？")) {
          await api("iam/grants/" + r.id, null, "DELETE");
          await access();
        }
      }),
  );
  $("#grant").onclick = () => {
    const subjects = [
      ...new Set(
        users.flatMap((u) => [u.name, ...u.teams.map((t) => "@" + t)]),
      ),
    ].filter((v) => v !== "admin");
    modal(
      "新增角色绑定",
      `<form id="binding" class="stack"><div class="grid">${select("subject", "成员或 @用户组", subjects)}${field("role", "角色名称", "", "text", "required")}</div>
<div class="note">每个维度同时匹配才生效。* 表示不限。地址池使用 network 类型、local 连接、云平台 * 和池名作为资源名。集群内操作使用 cluster 类型，集群级对象的名称空间为 _。请仅向可信运维人员授予 YAML 变更权限。</div>
<div class="grid">${Object.entries(dims)
        .map(([k, v]) =>
          k === "connection"
            ? select(k, v, accounts, "local")
            : field(k, v, "*", "text", "required"),
        )
        .join("")}${field("deny", "显式拒绝", false, "checkbox")}</div>
<div class="row" id="verbs">${actions.map((k) => `<label class="check"><input type="checkbox" value="${k}">${esc(verbs[k])}</label>`).join("")}</div><button class="primary">保存授权</button></form>`,
    );
    $("#binding").onsubmit = async (e) => {
      e.preventDefault();
      await api("iam/grants", {
        ...read(e.target),
        actions: all("#verbs input:checked").map((n) => n.value),
      });
      hide();
      await access();
    };
  };
}
export async function audit() {
  const rows = await api("iam/audit");
  page(
    head(
      "审计记录",
      "最近 500 条身份、授权和资源操作记录",
      btn("刷新", "refresh"),
    ) +
      `<section class="card stack"><input type="search" id="query" placeholder="查找账号、操作或目标" aria-label="筛选记录"><div id="records"></div></section>`,
  );
  const update = () =>
    ($("#records").innerHTML = table(
      ["时间", "账号", "操作", "目标"],
      rows
        .filter((r) => JSON.stringify(r).includes($("#query").value))
        .map((r) => [date(r.ts), esc(r.actor), esc(r.event), esc(r.target)]),
    ));
  $("#query").oninput = update;
  $("#refresh").onclick = audit;
  update();
}
