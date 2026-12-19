import {
  $,
  api,
  badge,
  btn,
  date,
  esc,
  field,
  hide,
  modal,
  notify,
  read,
  select,
  table,
} from "./base.js";
export const checks = { drift: "资源漂移", health: "中间件健康" };
const periods = {
  15: "每 15 分钟",
  60: "每小时",
  360: "每 6 小时",
  1440: "每 24 小时",
};
const outcomes = {
  waiting: "尚未触发",
  blocked: "权限或配置失效，已暂停",
  skipped: "目标忙或暂不可用，本轮跳过",
};
const intervalName = (minutes) => periods[minutes] || "—";
export function planDialog(flow, targets, refresh, existing) {
  modal(
    existing ? "调整执行时间" : "设置定时巡检",
    `<form id="planRun" class="stack">
 <b>${esc(flow.name)} · ${targets.length} 步</b>
 <div>${targets.map((t, i) => `<div>${i + 1}. ${checks[t.kind]} · ${esc([t.project, t.environment, t.name].filter(Boolean).join(" / "))}${flow.routes[i] != null ? "　异常 → " + (flow.routes[i] + 1) : ""}</div>`).join("")}</div>
 ${select("minutes", "执行频率", periods, String(existing?.minutes || 60))}${field("first", "下次执行时间（可选）", "", "datetime-local")}
 <small>本地时区 ${esc(Intl.DateTimeFormat().resolvedOptions().timeZone)}。时间留空时，下次执行安排在保存后的一个周期。错过多轮只尝试一次。目标忙时跳过本轮。</small>
 <div class="note">仅保存流程快照，不立即执行。中心 Worker 负责漂移检查，私网 Worker 负责中间件健康检查。</div>
 <button class="primary">保存定时计划</button></form>`,
  );
  const form = $("#planRun");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const v = read(form),
      b = $("button", form);
    if (b.disabled) return;
    const first = v.first ? new Date(v.first).getTime() / 1000 : 0;
    if (v.first && (!Number.isFinite(first) || first <= Date.now() / 1000))
      return notify("下次执行时间需晚于当前时间");
    b.disabled = true;
    try {
      const result = await api(
        "cloud/run-schedules" + (existing ? "/" + existing.id : ""),
        {
          ...(existing ? { revision: existing.revision } : { flow }),
          minutes: Number(v.minutes),
          first,
        },
        existing ? "PUT" : "POST",
      );
      if (form.isConnected && $("#modal").open) {
        hide();
        notify("下次巡检 · " + date(result.due));
        await refresh();
      }
    } finally {
      b.disabled = false;
    }
  };
}
export function plans(rows, stage) {
  return `<section class="card stack" id="scheduled"><div class="between"><h2>定时计划 · ${rows.length}</h2><small>暂停或删除不会停止已提交的执行</small></div>${table(
    ["计划 / 创建人", "步骤", "频率", "下次执行", "最近触发", "操作"],
    rows.map((r, i) => [
      `<b>${esc(r.flow.name)}</b><br>${esc(r.actor)}`,
      `<details><summary>${r.names.length} 步</summary>${r.names.map((n, j) => `<p>${j + 1}. ${esc(n)} · ${checks[r.flow.kinds[j]]}${r.flow.routes[j] != null ? " · 异常 → " + (r.flow.routes[j] + 1) : ""}</p>`).join("")}</details>`,
      intervalName(r.minutes),
      r.enabled ? date(r.due) : badge("已暂停"),
      (r.execution
        ? stage(r.execution)
        : badge(
            outcomes[r.outcome] || "—",
            ["skipped", "blocked"].includes(r.outcome) ? "bad" : "",
          )) + (r.last ? "<br>" + date(r.last) : ""),
      `<div class="row">${r.mine && r.enabled ? btn("调整时间", "editPlan" + i) : ""}${r.enabled ? btn("暂停", "pausePlan" + i) : r.mine ? btn("恢复", "resumePlan" + i) : ""}${btn("删除", "removePlan" + i, "danger")}</div>`,
    ]),
    "暂无定时计划。添加步骤后可以设置执行频率。",
  )}</section>`;
}
export function bindPlans(rows, refresh) {
  rows.forEach((r, i) => {
    if ($("#editPlan" + i))
      $("#editPlan" + i).onclick = () =>
        planDialog(
          r.flow,
          r.names.map((name, j) => ({ name, kind: r.flow.kinds[j] })),
          refresh,
          r,
        );
    for (const action of ["pause", "resume", "remove"]) {
      const b = $("#" + action + "Plan" + i);
      if (!b) continue;
      b.onclick = async () => {
        if (
          action === "remove" &&
          !confirm(
            "确认删除定时计划「" +
              r.flow.name +
              "」？已提交任务和历史记录将保留。",
          )
        )
          return;
        if (
          action === "resume" &&
          !confirm(
            "恢复后从当前时间起按新周期触发，不补跑暂停期间的任务。确认继续？",
          )
        )
          return;
        b.disabled = true;
        try {
          await api("cloud/run-schedules/" + r.id, {
            action,
            revision: r.revision,
          });
          await refresh();
        } finally {
          b.disabled = false;
        }
      };
    }
  });
}
