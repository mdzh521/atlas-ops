import { drill, query, scopedLink } from "./projects.js";
import { bindHost, hostPanel } from "./host-apps.js";
import { agentPanel, deployment } from "./agents.js";
import { foundationPanel, networkSummary } from "./foundation.js";
import {
  machinePanel,
  selectedApps,
  review,
  serverDetails,
} from "./security.js";
import { bindReferences, planResult } from "./references.js";
import {
  $,
  all,
  esc,
  pretty,
  api,
  notify,
  hide,
  options,
  field,
  select,
  badge,
  clouds,
  cats,
  btn,
  table,
  head,
  read,
  page,
  modal,
  date,
} from "./base.js";
const states = {
  stale: "需要重新计划",
  queued: "排队中",
  running: "执行中",
  failed: "失败",
  planned: "待应用",
  cancelled: "计划已撤销",
  managed: "已纳管",
  preview: "仅预览",
};
const status = (s) =>
  badge(states[s], s === "managed" ? "ok" : s === "failed" ? "bad" : "");
function assetsTable(rows, cat) {
  return table(
    ["资源名称", "云平台 / 产品", "项目 / 环境", "区域", "状态", "最近更新"],
    rows.map(({ id, spec: s, state, updated }) => {
      const p = cat.products[s.product];
      return [
        `<a class="link" href="${scopedLink("inventory/" + id)}">${esc(s.name)}</a>`,
        clouds[p.cloud] + " · " + esc(p.title),
        esc(s.project + " / " + s.environment),
        esc(s.region),
        status(state),
        date(updated),
      ];
    }),
    "尚无匹配的资源。可从「创建与纳管」登记第一项资源。",
  );
}
export function param(key, s, val) {
  const value = val ?? s.default;
  if (s.type === "choice") return select(key, s.label, s.choices, value);
  if (s.type === "int")
    return field(
      key,
      s.label,
      value,
      "number",
      `required min="${s.min}" max="${s.max}"`,
    );
  if (s.type === "bool") return field(key, s.label, value, "checkbox");
  return field(
    key,
    s.label,
    value,
    "text",
    (s.type === "optional" ? "" : "required") +
      (s.type === "cidr"
        ? ' placeholder="10.0.0.0/16"'
        : s.type === "list"
          ? ' placeholder="多个值用英文逗号分隔"'
          : ""),
  );
}
function middleware(apps, previous) {
  return `<section class="card stack"><h2>首次启动时部署中间件</h2><p class="muted">选择支持启动脚本的 Ubuntu / Debian 镜像，确保可访问软件源和容器仓库。默认仅本机访问，可通过下方安全组模板授权。密码保存在服务器 /etc/atlas。采集端每分钟刷新本机快照。选择 VPC Worker 后可回传至监控中心。日志可能含业务数据，可单独关闭。</p>
${Object.entries(apps)
  .map(([name, [image, versions, port, path, label, min, opt, max]]) => {
    const a = previous.find((x) => x.name === name) || {};
    return `<div class="appbox"><label class="check"><input type="checkbox" value="${name}" ${a.name ? "checked" : ""}><b>${name}</b><small>${image}</small></label>
<fieldset class="grid card" ${a.name ? "" : "disabled hidden"}>${select("version", "版本", versions, a.version)}${field("port", "主机端口", a.port ?? port, "number", "required min=1 max=65535")}${field("memory", "容器内存 MB", a.memory ?? 1024, "number", "required min=128 max=131072")}${field("cpus", "CPU 核数", a.cpus ?? 1, "number", "required min=0.1 step=0.1 max=64")}${field("option", label, a.option ?? opt, "number", `required min="${min}" max="${max}"`)}${field("metrics", "采集 CPU 和内存", a.metrics ?? !a.name, "checkbox")}${field("collect_logs", "采集容器日志尾部", a.collect_logs ?? !a.name, "checkbox")}</fieldset></div>`;
  })
  .join("")}</section>`;
}
export async function editor(cat, category, existing) {
  const direct = category === "foundation";
  if (direct) category = "network";
  const old = existing?.spec;
  const agents = await api("cloud/agents");
  const managed = !!Object.keys(existing?.facts || {}).length;
  const accounts = (await api("cloud/connections")).items.filter(
    (a) => a.status === "enabled" || a.id === old?.connection,
  );
  if (old?.connection && !accounts.some((a) => a.id === old.connection))
    throw Error(
      "当前账号无法使用已绑定的云连接，请联系管理员核对授权或连接状态",
    );
  let extras = () => ({});
  const init = cat.products[old?.product];
  page(
    head(
      old ? "调整资源配置" : "创建与纳管",
      "选择执行账号，配置产品与访问策略，核对方案后再提交。",
      old ? "" : '<a href="#discover" class="button">发现已有资源</a>',
    ) +
      `<form id="editor" class="stack">
<section class="card stack"><div class="between"><h2>部署目标</h2>${cat.admin ? '<a class="link" href="#accounts">管理云账号 →</a>' : ""}</div>
<div class="grid"><label>执行账号<select id="connection"></select></label><div class="note" id="accountHint"></div></div>
<h3>资源归属</h3>
<div class="grid" id="basis">${select("mode", "操作", { create: "创建新资源", import: "按 ID 纳管已有资源" }, old?.external ? "import" : "create")}${select("cloud", "云平台", clouds, init?.cloud || query().get("cloud"))}${select("category", "资源类型", cats, init?.category || category)}${select("product", "云产品", [])}${field("project", "项目", old?.project || query().get("project") || "default", "text", "required")}${field("environment", "环境", old?.environment || query().get("environment") || "dev", "text", "required")}${field("name", "资源名（小写字母开头，2～62 位）", old?.name, "text", "required pattern=[a-z][a-z0-9\\-]{0,60}[a-z0-9]")}${field("region", "区域", old?.region, "text", "required")}<div id="external"></div></div>
<div id="hint" class="note"></div></section>
<section class="card stack"><h2>产品参数</h2><div class="grid" id="params"></div></section>
<div id="foundation"></div><div id="apps"></div><div id="security"></div><div class="between orderbar"><div id="estimate"></div><div class="row">${btn("核对方案", "review")}${btn("查看 Terraform 配置", "preview")}<button class="primary" id="submit"></button><a class="button" href="#inventory">返回资源列表</a></div></div></form>`,
  );
  const f = $("#editor"),
    el = f.elements;
  const connection = $("#connection");
  const account = () => accounts.find((a) => a.id === connection.value);
  connection.innerHTML = options(
    {
      "":
        cat.live && !cat.admin
          ? "请选择已授权账号"
          : cat.live
            ? "默认云身份 · 真实执行"
            : "本地预览 · 无需云凭据",
      ...Object.fromEntries(
        accounts.map((a) => [
          a.id,
          clouds[a.cloud] +
            " · " +
            a.name +
            " / " +
            a.project +
            " / " +
            a.environment,
        ]),
      ),
    },
    old?.connection,
  );
  connection.required = cat.live && !cat.admin;
  connection.disabled =
    !!old && (!!old.connection || existing.state !== "preview" || cat.live);
  function updateAccount() {
    const a = account();
    $("#accountHint").textContent = a
      ? "真实执行 · " +
        a.account +
        " · " +
        a.region +
        (a.dual ? " · 双人复核" : "")
      : cat.live
        ? "使用 Worker 默认身份执行"
        : "当前只渲染配置。选择已启用的账号可生成真实云端计划。";
    if (a && !old) {
      el.cloud.value = a.cloud;
      el.region.value = a.region;
      el.project.value = a.project;
      el.environment.value = a.environment;
    }
    for (const n of ["project", "environment", "region"]) el[n].readOnly = !!a;
    el.cloud.disabled = !!a || !!old;
    if (
      old &&
      a &&
      (a.project !== old.project ||
        a.environment !== old.environment ||
        a.region !== old.region ||
        a.cloud !== init.cloud)
    ) {
      connection.value = "";
      updateAccount();
      return notify("请选择与预览记录范围一致的账号");
    }
    products();
  }
  connection.onchange = updateAccount;
  function totals() {
    if (!$("#estimate")) return;
    const apps = selectedApps();
    $("#estimate").textContent =
      (account() || cat.live ? "真实执行" : "本地预览") +
      (apps.length
        ? " · " +
          apps.length +
          " 个组件 · " +
          apps.reduce((sum, a) => sum + a.cpus, 0).toFixed(1) +
          " 核 / " +
          apps.reduce((sum, a) => sum + a.memory, 0) +
          " MB"
        : "");
  }
  f.addEventListener("input", totals);
  function products() {
    el.product.innerHTML = options(
      Object.fromEntries(
        Object.entries(cat.products)
          .filter(
            ([k, p]) =>
              p.cloud === el.cloud.value && p.category === el.category.value,
          )
          .map(([k, p]) => [k, p.title]),
      ),
      old?.product,
    );
    if (!old && !account())
      el.region.value = {
        aws: "ap-southeast-1",
        ali: "ap-southeast-1",
        gcp: "asia-southeast1",
      }[el.cloud.value];
    params();
  }
  function params() {
    const p = cat.products[el.product.value],
      imp = el.mode.value === "import";
    $("#external").innerHTML = imp
      ? field("external", "Provider 导入 ID", old?.external, "text", "required")
      : "";
    $("#hint").textContent =
      (p.cloud === "gcp"
        ? "GCP 项目 " + (account()?.gcp || cat.gcp || "未配置") + " · "
        : "") +
      (imp
        ? "填写与现有对象一致的配置和导入 ID。首次导入写入资产绑定的状态后端。"
        : p.category === "server"
          ? "可关联已有安全组，或根据中间件创建专属入站规则。"
          : el.product.value.endsWith(".network")
            ? "选择下方网络基座可联建子网、路由、安全策略、NAT 与私网端点。"
            : "仅创建 " + p.title + "，不会自动创建依赖项。");
    $("#params").innerHTML = Object.entries(p.fields)
      .map(([key, s]) => param(key, s, old?.params[key]))
      .join("");
    $("#foundation").innerHTML = "";
    $("#security").innerHTML = "";
    $("#apps").onchange = null;
    $("#apps").oninput = null;
    const inv = account()?.inventory;
    for (const [key, values] of Object.entries({
      subnet_id: inv?.subnets,
      vswitch_id: inv?.subnets,
      subnetwork: inv?.subnets,
      zone: inv?.zones,
      availability_zone: inv?.zones,
      vpc_security_group_ids: inv?.groups,
      security_groups: inv?.groups,
    })) {
      const input = $("#params input[name=" + key + "]");
      if (input && values?.length) {
        input.setAttribute("list", "discovered-" + key);
        input.insertAdjacentHTML(
          "afterend",
          '<datalist id="discovered-' +
            key +
            '">' +
            options(values) +
            "</datalist>",
        );
      }
    }
    bindReferences(f, p);
    $("#apps").innerHTML =
      p.category === "server" && !imp
        ? middleware(cat.apps, old?.apps || []) +
          agentPanel(agents, connection.value, old)
        : el.product.value.endsWith(".k8s") && !imp && cat.admin
          ? `<section class="card stack">${field("apm", "集群创建后安装 OpenTelemetry APM", old?.apm, "checkbox", old ? "disabled" : "")}<small>需要绑定可信集群上下文和可调度节点。应用需上报 OTLP。节点资源视图依赖 Metrics API。</small></section>`
          : "";
    all(".appbox").forEach((box) => {
      $("input", box).onchange = (e) => {
        const group = $("fieldset", box);
        group.disabled = group.hidden = !e.target.checked;
      };
    });
    extras =
      !imp && el.product.value.endsWith(".network")
        ? foundationPanel(
            f,
            p.cloud,
            old,
            inv,
            direct || !old,
            managed,
            existing?.locked_routes,
          )
        : p.category === "server" && !imp
          ? machinePanel(f, cat, p, old, managed)
          : () => ({});
    totals();
    $("#submit").textContent =
      !cat.live && !account()
        ? "保存本地预览"
        : imp && (!old || !Object.keys(existing.facts).length)
          ? "导入资源"
          : "生成变更计划";
  }
  updateAccount();
  el.cloud.onchange = el.category.onchange = products;
  el.product.onchange = el.mode.onchange = params;
  if (old)
    all("#basis input,#basis select").forEach((n) => (n.disabled = true));
  function spec() {
    const { mode, category, cloud, ...base } = read($("#basis"));
    const params = read($("#params"));
    const target = $("[name=deployAgent]")?.value || "";
    const pool = target.startsWith("pool-");
    const selected = agents.find(
      (a) =>
        a.connection === connection.value &&
        a.enabled &&
        (pool
          ? a.protocol === 2 && "pool-" + a.vpc === target
          : a.id === target),
    );
    const sg = $("#existingGroup input");
    if (sg && !sg.disabled) params[sg.name] = sg.value.trim();
    return {
      ...(old || base),
      ...(selected
        ? { agent: selected.id, agent_vpc: selected.vpc, agent_pool: pool }
        : {}),
      params,
      connection: connection.value,
      product: el.product.value,
      apps: selectedApps(),
      apm: old?.apm ?? !!$("#apps [name=apm]")?.checked,
      ...extras(),
    };
  }
  $("#review").onclick = async () => {
    if (f.reportValidity()) {
      const b = spec();
      await review(b, () => save(b), managed);
    }
  };
  $("#preview").onclick = async () => {
    if (f.reportValidity())
      modal(
        "Terraform · main.tf.json",
        `<pre>${pretty(await api("cloud/preview", spec()))}</pre>`,
      );
  };
  f.onsubmit = async (e) => {
    e.preventDefault();
    const b = spec();
    if (account() || cat.live || b.foundation)
      return review(b, () => save(b), managed);
    return save(b);
  };
  async function save(b) {
    $("#submit").disabled = true;
    try {
      let id;
      if (old) {
        id = existing.id;
        await api(
          "cloud/assets/" +
            id +
            "/" +
            (old.external && !Object.keys(existing.facts).length
              ? "import"
              : "plan"),
          {
            params: managed && old.foundation ? old.params : b.params,
            apps: b.apps,
            ...(b.foundation !== undefined ? { foundation: b.foundation } : {}),
            ...(b.machine !== undefined
              ? { machine: b.machine, security: b.security }
              : {}),
            ...(!old.connection && b.connection
              ? { connection: b.connection }
              : {}),
          },
        );
      } else id = (await api("cloud/assets", b)).id;
      if (location.hash.split("?")[0] === "#inventory/" + id)
        await inventory(cat, id);
      else location.hash = "inventory/" + id;
    } finally {
      if ($("#submit")) $("#submit").disabled = false;
    }
  }
}
export async function inventory(cat, key) {
  const requested = location.hash;
  if (!key) {
    const focus = await drill();
    const rows = (await api("cloud/assets")).filter((r) =>
      focus.matches(r.spec),
    );
    if (requested !== location.hash) return;
    page(
      head(
        "资源与任务",
        "按名称、项目、区域或资源 ID 搜索",
        '<a href="#discover" class="button">发现已有资源</a><a href="#new" class="button primary">＋ 创建与纳管</a>',
      ) +
        focus.bar +
        `<div class="card stack"><div class="row"><input type="search" aria-label="搜索资源" placeholder="搜索资源" id="search"><select aria-label="平台" id="filter">${options({ "": "所有云平台", ...clouds }, focus.values.cloud)}</select><select aria-label="类型" id="kind">${options({ "": "全部类型", ...cats })}</select><select aria-label="状态" id="state">${options({ "": "所有状态", ...states }, query().get("state"))}</select>${btn("刷新", "refresh")}</div><div id="results"></div></div>`,
    );
    $("#filter").disabled = !!focus.values.cloud;
    const update = () =>
      ($("#results").innerHTML = assetsTable(
        rows.filter((r) => {
          const p = cat.products[r.spec.product];
          return (
            (!$("#filter").value || $("#filter").value === p.cloud) &&
            (!$("#kind").value || $("#kind").value === p.category) &&
            (!$("#state").value || $("#state").value === r.state) &&
            JSON.stringify(r)
              .toLowerCase()
              .includes($("#search").value.toLowerCase())
          );
        }),
        cat,
      ));
    all("#page input,#page select").forEach((e) => (e.oninput = update));
    $("#refresh").onclick = () => inventory(cat);
    return update();
  }
  const r = await api("cloud/assets/" + key);
  const connection = r.spec.connection
    ? (await api("cloud/connections")).items.find(
        (a) => a.id === r.spec.connection,
      )
    : null;
  if (requested !== location.hash) return;
  const p = cat.products[r.spec.product],
    busy = ["queued", "running"].includes(r.state),
    importing = r.spec.external && !Object.keys(r.facts).length;
  page(
    head(
      r.spec.name,
      clouds[p.cloud] + " / " + p.title + " / " + r.spec.region,
      `<a href="#cmdb/${r.id}" class="button">资源拓扑</a><a href="${scopedLink("inventory")}" class="button">返回资源列表</a>`.concat(
        query().size
          ? `<a class="button" href="${scopedLink("home")}">返回仪表盘</a>`
          : "",
      ),
    ) +
      `<div class="note">${esc(connection ? connection.name + " · " + connection.account + (connection.dual ? " · 双人复核" : "") : r.spec.connection ? "已绑定云账号" : cat.live ? "默认云身份" : "本地预览")} · ${esc(r.spec.project)} / ${esc(r.spec.environment)}${r.plan ? " · 计划有效至 " + date(r.updated + 3600) : ""}</div><section class="card stack"><div class="between">${status(r.state)}<div class="row">${btn("刷新页面", "reload")}${!busy ? btn("调整参数", "modify") + btn(importing ? "重新纳管" : "重新计划", "plan") + ((cat.live || r.spec.connection) && Object.keys(r.facts).length ? btn("同步状态", "sync") : "") + ((cat.live || r.spec.connection) && r.plan ? btn("申请审批", "askChange", "primary") + (connection?.dual ? "" : btn("应用此计划", "apply")) : "") : ""}</div></div>${Object.keys(r.facts).length ? `<details><summary>云端状态字段</summary><pre>${pretty(r.facts)}</pre></details>` : ""}<details><summary>期望配置</summary><pre>${pretty(r.spec)}</pre></details></section>
<small>Terraform 状态 · ${esc(r.backend === "local" ? "本地卷" : r.backend || "尚未执行")}</small>
${hostPanel(r)}
${deployment(r)}
${r.deployment ? `<a class="button" href="${scopedLink("observe/" + r.id)}">查看主机指标与日志</a>` : ""}
${r.spec.apm ? `<section class="card stack"><h3>OpenTelemetry APM</h3><span>${esc({ waiting: "等待绑定集群", installing: "安装中", submitted: "已提交，请检查采集端", blocked: "绑定或权限不匹配", failed: "提交失败，可在监控中心重试" }[r.addon] || "等待云端创建")}</span><small>ATLAS_CLUSTERS 绑定字段 asset · ${esc(r.id)}</small><a href="#observe">监控中心</a></section>` : ""}
${networkSummary(r.spec.foundation, p.cloud, r.facts)}
${p.category === "server" ? serverDetails(r) : ""}
<section class="card stack"><h2>执行记录</h2>${table(
        ["操作", "发起人", "时间", "结果", "详情"],
        r.jobs.map((j) => [
          esc(j.operation),
          esc(j.actor),
          date(j.created),
          status(j.state),
          planResult(j),
        ]),
      )}</section>`,
  );
  bindHost(cat, r, middleware, () => inventory(cat, key));
  $("#reload").onclick = () => inventory(cat, key);
  if ($("#retryDeployment"))
    $("#retryDeployment").onclick = async () => {
      if (confirm("已核对主机上的执行结果并确认重试？")) {
        await api("cloud/assets/" + key + "/middleware/retry", {});
        await inventory(cat, key);
      }
    };
  if (["queued", "reserved", "running"].includes(r.deployment?.state) && !busy)
    setTimeout(() => {
      if (location.hash === requested && $("#reload") && !$("#modal").open)
        inventory(cat, key);
    }, 10000);
  if (busy) {
    setTimeout(() => {
      if (location.hash === requested && $("#reload")) inventory(cat, key);
    }, 1800);
    return;
  }
  $("#modify").onclick = () => editor(cat, null, r);
  if (r.spec.foundation && Object.keys(r.facts).length)
    $("#modify").textContent = "追加路由";
  async function run(op, body = {}) {
    await api("cloud/assets/" + key + "/" + op, body);
    await inventory(cat, key);
  }
  $("#plan").onclick = () => run(importing ? "import" : "plan");
  if ($("#sync")) $("#sync").onclick = () => run("refresh");
  if ($("#askChange"))
    $("#askChange").onclick = () => {
      modal(
        "申请变更审批",
        `<form class="stack" id="askForm"><small>${esc(r.spec.name)} · ${esc(r.plan.slice(0, 12))} · 有效至 ${date(r.updated + 3600)}</small>${field("reason", "变更原因、影响范围与回退方案", "", "text", "required maxlength=500")}<button class="primary">提交审批</button></form>`,
      );
      $("#askForm").onsubmit = async (e) => {
        e.preventDefault();
        await api("cloud/changes", {
          asset: key,
          plan: r.plan,
          reason: e.target.elements.reason.value,
        });
        hide();
        location.hash = "changes";
      };
    };
  if ($("#apply"))
    $("#apply").onclick = () => {
      if (
        confirm(
          [
            r.spec.name + " · " + r.spec.region,
            (connection?.name || "默认身份") +
              " / " +
              (connection?.account || "") +
              " · " +
              r.spec.project +
              " / " +
              r.spec.environment,
            "计划 " +
              r.plan.slice(0, 12) +
              " · 有效至 " +
              date(r.updated + 3600),
            "应用该计划将修改真实云资源并可能产生费用，确认继续？",
          ].join("\n"),
        )
      )
        run("apply", { plan: r.plan });
    };
}
