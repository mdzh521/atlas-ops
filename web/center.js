import {
  $,
  all,
  api,
  badge,
  btn,
  date,
  esc,
  head,
  notify,
  page,
  table,
} from "./base.js";
import { updateBell } from "./tickets.js";
const types = {
  ticket: "机器工单",
  change: "变更审批",
  run: "运维编排",
  schedule: "定时计划",
  task: "云任务",
  drift: "资源漂移",
  health: "中间件健康",
};
const names = {
  opened: "自动建单",
  ack: "已认领",
  comment: "跟进",
  escalate: "超时未认领",
  resolved: "监测恢复",
  closed: "采集关闭",
  close: "复盘结单",
  pending: "提交申请",
  approved: "批准执行",
  reject: "驳回",
  withdraw: "撤回",
  failed: "执行失败",
  alert: "发现异常",
  stopped: "停止",
  blocked: "计划权限或配置失效，已暂停",
  skipped: "定时巡检冲突，已跳过",
  ok: "巡检通过",
};
function href(r) {
  if (r.kind === "ticket") return "#tickets/" + r.target;
  if (r.kind === "change") return "#changes";
  if (r.kind === "run" || r.kind === "schedule") return "#runs";
  return "#inventory/" + r.target;
}
export async function messages() {
  const hash = location.hash;
  const results = await Promise.allSettled([
    api("operations/messages"),
    api("cloud/messages"),
  ]);
  if (hash !== location.hash) return;
  const rows = results
    .flatMap((r) => r.value?.rows || [])
    .sort((a, b) => b.at - a.at);
  const gap = ["机器", "云端"].filter((_, i) => !results[i].value);
  const unread = results.reduce((s, r) => s + (r.value?.count || 0), 0);
  page(
    head(
      "消息中心",
      "每个来源展示最近 200 条，云端消息保留最近 30 天。全部已读会覆盖本次快照内的历史通知。",
      btn("刷新", "reloadMessages") +
        (unread ? btn("全部标为已读", "readAll") : ""),
    ) +
      (gap.length
        ? `<div class="note" role="alert">${gap.join("、")}通知不可用，已保留其他来源。</div>`
        : "") +
      `<section class="card stack"><div class="between"><h2>可见未读 · ${unread}</h2><label class="check"><input type="checkbox" id="onlyNew">仅未读</label></div><div class="row" id="kinds"></div><div id="feed"></div></section>`,
  );
  let mode = "all";
  function draw() {
    const list = rows.filter((r) => !$("#onlyNew").checked || r.unread);
    const filtered = (k) => list.filter((r) => k === "all" || r.kind === k);
    $("#kinds").innerHTML = Object.entries({ all: "全部", ...types })
      .map(
        ([k, t]) =>
          `<button class="${mode === k ? "primary" : ""}" data-kind="${k}">${t} ${filtered(k).length}</button>`,
      )
      .join("");
    for (const b of all("#kinds button"))
      b.onclick = () => {
        mode = b.dataset.kind;
        draw();
      };
    $("#feed").innerHTML = table(
      ["时间", "类别", "对象", "动态", "状态"],
      filtered(mode).map((r) => [
        date(r.at),
        types[r.kind],
        `<a href="${href(r)}">${esc(r.name)}</a>`,
        badge(
          names[r.state],
          ["failed", "alert", "escalate", "blocked", "skipped"].includes(
            r.state,
          )
            ? "bad"
            : "",
        ),
        r.unread ? badge("未读", "bad") : "已读",
      ]),
      "当前没有匹配的消息",
    );
  }
  $("#onlyNew").onchange = draw;
  $("#reloadMessages").onclick = messages;
  if ($("#readAll"))
    $("#readAll").onclick = async () => {
      const saved = await Promise.allSettled(
        results.map((r, i) =>
          r.value?.count
            ? api(["operations/notices", "cloud/messages"][i], {
                through: r.value.through,
              })
            : null,
        ),
      );
      if (hash === location.hash) await messages();
      if (saved.some((r) => r.status === "rejected"))
        notify("部分消息未标记，请刷新重试");
    };
  draw();
  updateBell();
}
export async function license() {
  const hash = location.hash,
    r = await api("iam/license");
  if (hash !== location.hash) return;
  const states = {
    off: "未启用",
    missing: "待安装",
    invalid: "签名无效",
    over: "超出席位",
    expired: "已到期",
    active: "有效",
  };
  page(
    head(
      "商业授权",
      "按实例离线验签。席位按启用账号计数，包含管理员和外部身份账号。",
      btn("刷新", "reloadLicense"),
    ) +
      `<section class="card stack"><div class="between"><h2>${esc(r.customer || "Atlas Ops")}　${badge(states[r.state], r.state === "active" ? "ok" : r.state === "off" ? "" : "bad")}</h2><small>签发序号 ${r.serial}</small></div>
 <div>实例标识　<code id="instance">${esc(r.instance)}</code></div>
 <div class="grid"><div class="card metric"><span>已用席位 / 授权席位</span><b>${r.used} / ${r.seats ?? "—"}</b></div><div class="card metric"><span>到期时间（本地）</span><b>${r.expires ? date(r.expires) : "—"}</b></div></div>
 ${r.state === "off" ? '<div class="note">当前实例未设置签发公钥，席位不受限制。部署时可在 IAM 配置 ATLAS_LICENSE_PUBLIC_KEY。</div>' : '<form class="stack" id="installLicense"><label>签名许可证<textarea name="token" rows="4" required maxlength="4096" autocomplete="off"></textarea></label><small>新许可证将替换现有授权。请勿上传私钥。过期或席位不足时限制新增与重新启用账号，保留现有账号访问。</small><div><button class="primary">验证并安装</button></div></form>'}</section>`,
  );
  $("#reloadLicense").onclick = license;
  if ($("#installLicense"))
    $("#installLicense").onsubmit = async (e) => {
      e.preventDefault();
      await api(
        "iam/license",
        { token: e.target.elements.token.value.trim() },
        "PUT",
      );
      if (location.hash === hash) await license();
    };
}
