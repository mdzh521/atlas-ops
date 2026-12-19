import {
  $,
  api,
  badge,
  btn,
  date,
  esc,
  field,
  head,
  modal,
  page,
  read,
  select,
  table,
} from "./base.js";
export async function agents(cat) {
  if (!cat.admin) throw Error("仅管理员可登记 Worker");
  const list = await api("cloud/agents");
  const accounts = (await api("cloud/connections")).items.filter(
    (a) => a.status === "enabled",
  );
  const account = (id) =>
    accounts.find((a) => a.id === id)?.name || "连接未启用";
  page(
    head(
      "VPC Worker",
      "在私网内主动领取任务，通过 SSH 部署目录中的中间件。云凭据和 Terraform 状态保留在中心。",
      '<a class="button" href="#accounts">云账号</a>' +
        btn("刷新", "refreshAgents") +
        btn("登记 Worker", "registerAgent", "primary"),
    ) +
      `<section class="card stack"><div class="note">每个节点绑定一个云连接与 VPC。最近 90 秒内有心跳表示在线。停用不会中断已开始的远端命令。</div>${table(
        ["节点", "连接 / 区域", "VPC", "状态", "调度模式", "最后心跳", "操作"],
        list.map((a, i) => [
          esc(a.name) + "<br><small>" + esc(a.id) + "</small>",
          esc(account(a.connection)) + "<br>" + esc(a.region),
          esc(a.vpc),
          badge(
            a.online ? "在线" : a.enabled ? "离线" : "停用",
            a.online ? "ok" : "",
          ),
          a.protocol === 2
            ? a.online
              ? a.busy
                ? "忙碌"
                : "可领取"
              : "支持自动调度"
            : "仅指定节点",
          a.seen ? date(a.seen) : "尚未连接",
          btn(a.enabled ? "轮换令牌" : "重新启用", "rotateAgent" + i) +
            (a.enabled ? btn("停用", "offAgent" + i) : ""),
        ]),
      )}</section>`,
  );
  const reveal = async (id, token) => {
    await agents(cat);
    modal(
      "保存 Worker 凭据",
      `<p>令牌只显示一次。存入仅 Worker 可读的令牌文件，避免写进命令行和日志。</p><small>ATLAS_AGENT_ID</small><code>${esc(id)}</code><small>令牌</small><code>${esc(token)}</code>`,
    );
  };
  $("#refreshAgents").onclick = () => agents(cat);
  $("#registerAgent").onclick = () => {
    if (!accounts.length)
      return modal("登记 Worker", "请先在云账号页验证并启用连接。");
    modal(
      "登记 Worker",
      `<form id="agentForm" class="stack">${field("name", "节点名称", "", "text", "required")}${select("connection", "云连接", Object.fromEntries(accounts.map((a) => [a.id, a.name + " / " + a.region])))}${field("vpc", "VPC ID 或 GCP 网络短名", "", "text", "required")}<button class="primary">生成专属令牌</button></form>`,
    );
    $("#agentForm").onsubmit = async (e) => {
      e.preventDefault();
      const a = await api("cloud/agents", read(e.target));
      await reveal(a.id, a.token);
    };
  };
  list.forEach((a, i) => {
    $("#rotateAgent" + i).onclick = async () => {
      if (confirm("生成新令牌？原令牌将立即失效。"))
        await reveal(
          a.id,
          (await api("cloud/agents/" + a.id + "/rotate", {})).token,
        );
    };
    if (a.enabled)
      $("#offAgent" + i).onclick = async () => {
        if (confirm("停用 " + a.name + " 并撤销令牌？")) {
          await api("cloud/agents/" + a.id, null, "DELETE");
          await agents(cat);
        }
      };
  });
}

export function agentPanel(list, account, old) {
  if (old)
    return old.agent
      ? `<div class="note">中间件使用 VPC Worker · ${esc(old.agent_vpc)} · ${esc(old.agent)}</div>`
      : "";
  const rows = list.filter((a) => a.connection === account && a.enabled);
  const pools = Object.fromEntries(
    rows
      .filter((a) => a.protocol === 2)
      .map((a) => [
        "pool-" + a.vpc,
        "自动调度 · " +
          a.vpc +
          " · " +
          rows.filter((b) => b.vpc === a.vpc && b.online && b.protocol === 2)
            .length +
          " 在线",
      ]),
  );
  return `<section class="card stack">${select("deployAgent", "中间件部署方式", { "": "主机首次启动时安装", ...pools, ...Object.fromEntries(rows.map((a) => [a.id, "VPC Worker · " + a.name + " / " + a.vpc + (a.online ? " · 在线" : " · 离线")])) })}<small>自动调度仅在同一连接和 VPC 内选择节点，安装开始后不自动转移。使用私网 Worker 需要先选择对应云连接、配置中间件、允许 Worker 来源的 TCP 22 并预置信任的主机密钥。部署与云资源创建分别报告结果。</small></section>`;
}

export function deployment(r) {
  const d = r.deployment;
  if (!d) return "";
  const label = {
    queued: "等待 Worker 领取",
    reserved: "正在预检私网连接",
    running: "正在部署",
    healthy: "组件健康检查通过",
    expired: "任务已超时",
    failed: "部署失败",
  };
  const reasons = {
    failed: "安装或健康检查失败",
    unreachable: "请核对 SSH 信任、来源及连接状态",
    timeout: "远端操作超时",
    rejected: "目标或参数不符合节点策略",
    healthy: "",
  };
  return `<section class="card stack"><div class="between"><h3>中间件部署 · ${esc(r.spec.agent_vpc || r.host_vpc)}</h3>${badge(label[d.state], d.state === "healthy" ? "ok" : "")}</div><small>${d.members ? `同 VPC 自动调度 · 已尝试 ${d.attempts} / ${d.members} 个节点 · ` : ""}Worker ${esc(d.agent)} · ${date(d.updated)}</small>${esc(reasons[d.reason] ?? d.reason)}${["failed", "expired"].includes(d.state) ? btn("核对后重试部署", "retryDeployment") : ""}</section>`;
}
