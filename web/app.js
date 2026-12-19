import { cmdb } from "./cmdb.js";
import { messages, license } from "./center.js";
import { billing } from "./billing.js";
import { changes, runs } from "./governance.js";
import { costs } from "./costs.js";
import { tickets } from "./tickets.js";
import { machines } from "./machines.js";
import { logs } from "./logs.js";
import { observe } from "./observe.js";
import { monitor } from "./monitor.js";
import { ipam } from "./ipam.js";
import { discover } from "./discover.js";
import { agents } from "./agents.js";
import { accounts } from "./accounts.js";
import { $, esc, api, notify, hide, options, field } from "./base.js";
import { overview } from "./dashboard.js";
import { projects } from "./projects.js";
import { editor, inventory } from "./cloud.js";
import { access, audit } from "./iam.js";
import { cluster } from "./cluster.js";
import { logo, landscape, icon } from "./visual.js";
import { shell } from "./shell.js";
window.onunhandledrejection = (e) => {
  e.preventDefault();
  notify(e.reason.message);
};
async function login() {
  const providers = await api("iam/providers");
  $("#root").innerHTML =
    `<div class="login"><section class="welcome">${logo}<div class="welcomeText"><span>多云运维管理平台</span><h1>多云资源，统一运维</h1><p>集中管理云资源、主机和 Kubernetes 集群，<br>追踪每一次变更与告警。</p></div>${landscape("sign")}</section><div class="entry"><form class="stack card"><div><h1>登录运维中心</h1><p class="muted">请选择身份源并输入账号信息</p></div><label>身份源<select name="provider">${options(providers.includes("ldap") ? { local: "本地账号", ldap: "LDAP" } : { local: "本地账号" })}</select></label>${field("name", "用户名", "", "text", 'required autocomplete=username placeholder="请输入用户名"')}${field("password", "密码", "", "password", 'required autocomplete=current-password placeholder="请输入密码"')}<button class="primary">登录 ${icon("arrow")}</button><div role="alert" id="loginError" hidden></div>${providers
      .filter((p) => ["oidc", "aad"].includes(p))
      .map(
        (p) =>
          `<a class="button" href="/api/iam/sso/${p}">使用 ${p === "aad" ? "Microsoft Entra ID" : "OIDC SSO"} 登录</a>`,
      )
      .join("")}</form></div></div>`;
  $("form").onsubmit = async (e) => {
    e.preventDefault();
    const button = $("button", e.target),
      error = $("#loginError");
    if (button.disabled) return;
    error.hidden = true;
    button.disabled = true;
    button.textContent = "正在登录…";
    try {
      await api("iam/login", Object.fromEntries(new FormData(e.target)));
      await start();
    } catch (err) {
      error.hidden = false;
      error.textContent = err.message;
    } finally {
      button.disabled = false;
      button.innerHTML = "登录 " + icon("arrow");
    }
  };
}
async function start() {
  let user;
  try {
    user = await api("iam/me");
  } catch {
    return login();
  }
  const catalog = await api("cloud/catalog");
  catalog.admin = user.admin;
  catalog.canAllocate = user.rules.some(
    (r) => !r.deny && (r.actions.includes("*") || r.actions.includes("ipam")),
  );
  const activate = shell(user, catalog);
  $("#logout").onclick = async () => {
    await api("iam/logout", {});
    location.href = "/";
    location.reload();
  };
  async function route() {
    hide();
    document.documentElement.scrollTop = 0;
    let [id, param] = location.hash.slice(1).split("?")[0].split("/");
    id = id || "home";
    activate(id);
    $("#page").innerHTML = '<p class="muted">正在加载…</p>';
    try {
      if (id === "accounts" && !catalog.admin)
        throw Error("仅管理员可管理云连接");
      await (
        {
          machines,
          tickets,
          costs,
          billing,
          cmdb,
          messages,
          license,
          changes,
          runs,
          logs,
          projects,
          observe,
          monitor,
          ipam,
          discover,
          agents,
          accounts,
          home: overview,
          new: editor,
          inventory,
          cluster,
          access,
          audit,
        }[id] || overview
      )(catalog, param);
    } catch (e) {
      $("#page").innerHTML =
        `<div class="note between" role="alert"><span>${esc(e.message)}</span><button id="retryPage">重新加载页面</button></div>`;
      $("#retryPage").onclick = route;
    }
  }
  window.onhashchange = route;
  await route();
}
start();
