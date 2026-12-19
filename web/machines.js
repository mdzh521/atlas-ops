import { strip, usage } from "./insights.js";
import { claim } from "./incidents.js";
import {
  $,
  all,
  api,
  esc,
  date,
  badge,
  head,
  btn,
  table,
  page,
  select,
  field,
  read,
  modal,
  hide,
} from "./base.js";
import { drill, link } from "./projects.js";
const root = "operations/machines";
const states = {
  online: "在线",
  offline: "离线",
  pending: "待接入",
  disabled: "已停用",
};
const status = (m) =>
  badge(
    states[m.state],
    m.state === "online" ? "ok" : m.state === "offline" ? "bad" : "",
  ) + (m.maintenance > Date.now() / 1000 ? badge("维护中") : "");
const name = (m) =>
  `<a href="#machines/${m.id}">${esc(m.name)}</a><br><small>${esc([m.project, m.environment, m.cloud].join(" / "))}</small>`;
export function triage(data, matches, values) {
  if (data.machineError)
    return '<div class="note">机器服务暂不可用，主机事件统计缺失。</div>';
  const rows = data.machines.filter(matches),
    issues = rows
      .flatMap((m) => m.incidents.map((i) => ({ m, i })))
      .sort(
        (a, b) =>
          Number(!!a.i.ack) - Number(!!b.i.ack) || b.i.started - a.i.started,
      );
  return `<section class="card stack"><div class="between"><h2>机器健康　${rows.filter((m) => m.state === "online").length} / ${rows.length} 在线</h2><div class="row">${badge(rows.filter((m) => m.state === "offline").length + " 离线")}${badge(issues.length + " 未关闭", issues.length ? "bad" : "")}<a href="${link("monitor", values)}" id="openIncidents">查看告警 →</a><a href="${link("machines", values)}">机器管理 →</a></div></div>${
    issues.length
      ? table(
          ["机器", "诊断", "触发依据", "处理人", "发生时间"],
          issues
            .slice(0, 5)
            .map(({ m, i }) => [
              name(m),
              esc(i.title),
              esc(i.evidence),
              esc(i.ack || "待认领"),
              date(i.started),
            ]),
        )
      : ""
  }</section>`;
}
function policy(m, admin) {
  const s = m?.settings || { cpu: 90, memory: 90, disk: 85 };
  return (
    field("owner", "负责人", m?.owner, "text", "maxlength=64") +
    `<div class="row">${Object.entries({
      cpu: "CPU",
      memory: "内存",
      disk: "根分区",
    })
      .map(([k, v]) =>
        field(k, v + " 阈值 %", s[k], "number", "min=1 max=100 required"),
      )
      .join("")}</div>` +
    field(
      "logs",
      "允许采集配置文件指定的日志",
      s.logs,
      "checkbox",
      admin ? "" : "disabled",
    )
  );
}
function secret(r) {
  modal(
    "保存机器令牌",
    `<p>令牌仅显示一次。将它存入主机的 /etc/atlas-sensor/token，权限设为 0600。</p><pre id="machineToken">${esc(r.token)}</pre><p>在 /etc/atlas-sensor/config 配置 ATLAS_GATEWAY（HTTPS 地址），按需设置 ATLAS_LOG_FILE。在项目根目录运行</p><pre>sudo sh deploy/machine/install.sh</pre>`,
  );
  const node = $("#machineToken");
  $("#modal").addEventListener("close", () => (node.textContent = ""), {
    once: true,
  });
  $("#close").onclick = () => {
    node.textContent = "";
    hide();
    location.hash = "machines/" + r.id;
  };
}
async function enroll() {
  const assets = (await api("cloud/assets")).filter(
    (x) =>
      x.state === "managed" &&
      x.spec.product.endsWith(".server") &&
      Object.keys(x.facts || {}).length,
  );
  modal(
    "接入 Linux 机器",
    `<form class="stack" id="enroll">${select("asset", "关联云服务器", { "": "独立主机", ...Object.fromEntries(assets.map((x) => [x.id, [x.spec.project, x.spec.environment, x.spec.name, x.spec.region].join(" / ")])) })}<div id="localFields">${field("name", "机器名称", "", "text", "required maxlength=64 pattern=[a-zA-Z0-9._\\-]+")}${field("project", "项目", "", "text", "required maxlength=64")}${field("environment", "环境", "prod", "text", "required maxlength=32")}</div>${policy(null, true)}<button class="primary">接入并生成令牌</button></form>`,
  );
  $("#enroll select").onchange = (e) => {
    const linked = !!e.target.value;
    $("#localFields").hidden = linked;
    all("#localFields input").forEach((el) => (el.disabled = linked));
  };
  $("#enroll").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target;
    if (f.busy) return;
    f.busy = true;
    try {
      secret(await api(root, read(f)));
    } finally {
      f.busy = false;
    }
  };
}
function uptime(seconds) {
  return (
    Math.floor(seconds / 86400) +
    " 天 " +
    Math.floor((seconds % 86400) / 3600) +
    " 时 " +
    Math.floor((seconds % 3600) / 60) +
    " 分"
  );
}
export function charts(samples) {
  return `<div class="metrics">${["cpu", "memory", "disk"].map((k, i) => chart(samples, k, ["CPU", "内存", "根分区"][i])).join("")}</div>`;
}
function chart(samples, key, label) {
  const last = samples.at(-1),
    first = samples[0];
  if (!last) return "";
  const span = Math.max(1, last.at - first.at);
  const x = (f) => Math.round((298 * (f.at - first.at)) / span) + 1;
  return `<div class="card metric"><span>${label}</span><b>${last[key]}%</b><svg viewBox="0 0 300 70" role="img" aria-label="${label} 使用率"><path d="M0 35H300 M0 66H300" stroke="#dfe6ef"/><path d="${samples.map((f, i) => (!i || f.at - samples[i - 1].at > 180 ? "M" : "L") + x(f) + " " + (66 - f[key] * 0.62)).join(" ")}" fill="none" stroke="#2466d5" stroke-width="2"/><circle cx="${x(last)}" cy="${66 - last[key] * 0.62}" r="2" fill="#149888"/></svg><small>${date(first.at)} 起 · 峰值 ${Math.max(...samples.map((f) => f[key]))}%</small></div>`;
}
export async function machines(cat, key) {
  const hash = location.hash;
  if (key) {
    if (!/^[a-f0-9]{32}$/.test(key)) throw Error("机器标识错误");
    const path = root + "/" + key,
      m = await api(path),
      f = m.samples.at(-1);
    if (location.hash !== hash) return;
    page(
      head(
        m.name,
        [m.project, m.environment, m.cloud, m.owner || "未指定负责人"].join(
          " / ",
        ),
        `<a href="#machines">全部机器</a>${m.asset ? `<a href="#inventory/${m.asset}">云资源</a>` : ""}${m.canLogs ? `<a class="button" href="#logs/${key}">查询日志</a>` : ""}${btn("刷新", "refreshHost")}`,
      ) +
        `<div class="row">${status(m)}${m.seen ? "最后心跳 " + date(m.seen) : "等待首次上报"}${m.maintenance > Date.now() / 1000 ? "　维护至 " + date(m.maintenance) : ""}</div>${f ? `<small>${esc(f.hostname)} · ${esc(f.system)} · ${f.cores} 核 · ${f.ram_mb} MB · 根分区 ${f.root_gb.toFixed(1)} GB · 最近样本 ${date(f.at)}</small><br><small>运行 ${uptime(f.uptime)} · 24 小时 ${m.samples.length} 次采样 · 日志${!m.settings.logs ? "未启用" : f.log_error ? "读取失败" : "已启用"}</small>${charts(m.samples)}` : "<div class=note>过去 24 小时没有采样，请核对采集器和最近心跳。</div>"}
 <section class="card stack"><h2>事件与诊断</h2>${table(
   ["开始时间", "诊断与依据", "建议", "处理记录", "状态"],
   m.incidents.map((i) => [
     date(i.started),
     `<b>${esc(i.title)}</b><br>${esc(i.evidence)}`,
     esc(i.advice),
     esc([i.ack, i.note].join(" ")),
     i.ended
       ? "关闭于 " + date(i.ended)
       : i.ack
         ? badge("已认领")
         : m.canEdit
           ? `<button data-ack="${i.id}">认领</button>`
           : badge("待认领", "bad"),
   ]),
   "暂无事件",
 )}</section>
 <section class="card stack"><h2>采集与告警策略</h2><small>5 分钟内最近 3 次 CPU 或内存持续超限、根分区单次超限或心跳超过 180 秒均会产生事件。维护期间暂停判断。</small>${m.canEdit ? `<form class="stack" id="policy">${policy(m, cat.admin)}${field("maintenance_minutes", "从保存起维护分钟数（0 结束维护）", Math.max(0, Math.ceil((m.maintenance - Date.now() / 1000) / 60)), "number", "min=0 max=1440 required")}<button class="primary">保存策略</button></form>` : esc("CPU " + m.settings.cpu + "% · 内存 " + m.settings.memory + "% · 根分区 " + m.settings.disk + "%")}${cat.admin ? `<div class="row">${btn(m.enabled ? "轮换令牌" : "重新启用", "rotate")}${m.enabled ? btn("停用采集", "disable", "danger") : ""}</div>` : ""}</section>`,
    );
    const refresh = () => machines(cat, key);
    $("#refreshHost").onclick = refresh;
    if (m.canEdit)
      $("#policy").onsubmit = async (e) => {
        e.preventDefault();
        await api(
          path,
          { logs: m.settings.logs, ...read(e.target), revision: m.revision },
          "PUT",
        );
        await refresh();
      };
    for (const button of all("[data-ack]")) {
      const incident = m.incidents.find((i) => i.id === button.dataset.ack);
      button.onclick = () => claim(m, incident, refresh);
    }
    for (const action of ["rotate", "disable"])
      if ($("#" + action))
        $("#" + action).onclick = async () => {
          if (!confirm("旧令牌将立即失效，当前事件将关闭。确定继续？")) return;
          const r = await api(path + "/access/" + action, {});
          await refresh();
          if (r.token) secret(r);
        };
    return;
  }
  const focus = await drill(),
    rows = (await api(root)).filter(focus.matches);
  if (location.hash !== hash) return;
  page(
    head(
      "机器管理",
      "Linux 主机与云服务器 · 使用出站 HTTPS 采集",
      btn("刷新", "refreshHost") +
        (cat.admin
          ? btn("告警投递", "deliveries") +
            btn("接入机器", "addHost", "primary")
          : ""),
    ) +
      focus.bar +
      `<div id="fleetSummary"></div><div class="row">${field("search", "名称、主机名、系统或负责人", "", "search")}${select("sort", "排序", { name: "名称", cpu: "CPU 降序", memory: "内存降序", disk: "根分区降序", seen: "最新心跳" })}${select("state", "心跳", { "": "全部", ...states })}${field("issues", "仅未关闭事件", false, "checkbox")}</div><div id="fleet"></div>`,
  );
  function render() {
    const q = read($("#page")),
      filtered = rows.filter(
        (m) =>
          (!q.state || m.state === q.state) &&
          (!q.issues || m.incidents.length) &&
          [
            m.name,
            m.project,
            m.owner,
            m.frame?.hostname || "",
            m.frame?.system || "",
            m.environment,
            m.cloud,
          ].some((v) => v.toLowerCase().includes(q.search.toLowerCase())),
      );
    if (q.sort !== "name")
      filtered.sort((a, b) =>
        q.sort === "seen"
          ? b.seen - a.seen
          : (b.frame?.[q.sort] ?? -1) - (a.frame?.[q.sort] ?? -1),
      );
    const count = (state) => filtered.filter((m) => m.state === state).length;
    const events = filtered.flatMap((m) => m.incidents);
    const errors = filtered.filter(
      (m) => m.settings.logs && m.frame?.log_error,
    ).length;
    $("#fleetSummary").innerHTML = strip([
      ["匹配机器", filtered.length, "范围内共 " + rows.length + " 台"],
      [
        "在线 / 离线",
        count("online") + " / " + count("offline"),
        count("pending") + " 待接入 · " + count("disabled") + " 已停用",
        count("offline"),
      ],
      [
        "未关闭事件",
        events.length,
        events.filter((i) => !i.ack).length + " 待认领",
        events.length,
      ],
      [
        "日志已启用",
        filtered.filter((m) => m.settings.logs).length,
        errors + " 台最近读取失败",
        errors,
      ],
    ]);
    $("#fleet").innerHTML = table(
      [
        "机器 / 项目",
        "状态",
        "规格 / 负责人",
        "CPU",
        "内存",
        "根分区",
        "未关闭事件",
        "最后心跳",
        "日志",
      ],
      filtered.map((m) => [
        name(m) +
          (m.frame
            ? `<br><small>${esc(m.frame.hostname)} · ${esc(m.frame.system)}</small>`
            : ""),
        status(m) +
          (m.frame
            ? `<br><small>采样时已运行 ${uptime(m.frame.uptime)}</small>`
            : ""),
        (m.frame
          ? `${m.frame.cores} 核 · ${(m.frame.ram_mb / 1024).toFixed(1)} GiB<br>根分区 ${m.frame.root_gb.toFixed(1)} GiB<br>`
          : "") + esc(m.owner || "未分配"),
        ...["cpu", "memory", "disk"].map((k) =>
          m.frame ? usage(m.frame[k], m.settings[k]) : "—",
        ),
        badge(m.incidents.length, m.incidents.length ? "bad" : ""),
        m.seen ? date(m.seen) : "—",
        m.canLogs
          ? `<a href="#logs/${m.id}">${!m.settings.logs ? "未开启" : m.frame?.log_error ? "读取失败" : "查询"}</a>`
          : "—",
      ]),
      "当前范围暂无匹配机器",
    );
  }
  all("#page input,#page select").forEach((el) => (el.oninput = render));
  render();
  $("#refreshHost").onclick = () => machines(cat);
  if (cat.admin) {
    $("#addHost").onclick = enroll;
    $("#deliveries").onclick = deliveryLog;
  }
}

async function deliveryLog() {
  const hash = location.hash;
  const { config, counts, rows } = await api("operations/deliveries");
  if (location.hash !== hash) return;
  const status = {
    enabled: "已启用 HTTPS Webhook",
    invalid: "配置无效，请检查 HTTPS 地址与签名密钥",
    disabled: "未启用，请在部署配置中设置告警地址与签名密钥",
  };
  const phases = { opened: "触发", resolved: "恢复", closed: "管理关闭" };
  const states = { sent: "成功", pending: "等待", failed: "失败" };
  modal(
    "机器告警投递",
    `<div class="between">${badge(status[config], config === "enabled" ? "ok" : config === "invalid" ? "bad" : "")}${btn("刷新", "refreshDelivery")}</div>
 <small>全平台最近 30 天 · 成功 ${counts.sent || 0} · 等待 ${counts.pending || 0} · 失败 ${counts.failed || 0} · 展示最近 100 条</small>
 ${table(
   ["发生时间", "机器", "事件", "尝试次数", "结果", "投递状态"],
   rows.map((r) => [
     date(r.created),
     esc(r.name),
     esc(r.title) + " · " + phases[r.phase],
     r.attempts,
     esc(r.result || "—"),
     r.state === "pending" && (!r.current || config !== "enabled")
       ? badge("暂停")
       : badge(
           states[r.state],
           r.state === "failed" ? "bad" : r.state === "sent" ? "ok" : "",
         ),
   ]),
   "暂无投递记录",
 )}`,
  );
  $("#refreshDelivery").onclick = deliveryLog;
}
