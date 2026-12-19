import { checks, plans, bindPlans } from "./run-schedules.js";
import { workflow, templateList } from "./workflow.js";
import {
  $,
  api,
  badge,
  btn,
  date,
  esc,
  field,
  head,
  hide,
  modal,
  page,
  table,
  select,
  read,
  notify,
} from "./base.js";
const states = {
  pending: "待审批",
  expired: "计划失效",
  approved: "已批准",
  reject: "已驳回",
  withdraw: "已撤回",
  queued: "已入队",
  running: "执行中",
  managed: "已纳管",
  failed: "失败",
  alert: "发现异常",
  waiting: "等待",
  checking: "检查中",
  ok: "通过",
  stopping: "停止中",
  stopped: "已停止",
  skipped: "已跳过",
};
const stage = (s) =>
  badge(
    states[s] || s,
    ["failed", "alert", "reject"].includes(s)
      ? "bad"
      : ["ok", "managed"].includes(s)
        ? "ok"
        : "",
  );
export async function changes() {
  const hash = location.hash,
    rows = await api("cloud/changes");
  if (hash !== location.hash) return;
  page(
    head(
      "变更审批",
      "在资源详情生成计划后提交申请。批准后立即进入真实云执行队列。",
      btn("刷新", "reloadChanges"),
    ) +
      `<section class="card stack"><h2>变更记录 · ${rows.length}</h2>${table(
        [
          "资源 / 环境",
          "申请人 / 时间",
          "变更说明",
          "审批与执行",
          "审批人 / 意见",
          "操作",
        ],
        rows.map((r, i) => [
          `<a href="#inventory/${r.asset}">${esc(r.name)}</a><br><small>${esc(r.project + " / " + r.environment + " · " + r.product)}</small>`,
          esc(r.author) + "<br>" + date(r.created),
          esc(r.reason),
          stage(r.state) + (r.execution ? stage(r.execution) : ""),
          esc(r.reviewer || "—") + "<br>" + esc(r.comment),
          r.state === "pending" && (r.mine || r.canApprove)
            ? btn(r.mine ? "撤回" : "复核", "reviewChange" + i)
            : "—",
        ]),
        "暂无变更申请",
      )}</section>`,
  );
  $("#reloadChanges").onclick = changes;
  rows.forEach((r, i) => {
    const b = $("#reviewChange" + i);
    if (!b) return;
    b.onclick = async () => {
      const asset = await api("cloud/assets/" + r.asset);
      if (hash !== location.hash) return;
      if (asset.plan !== r.plan || asset.updated !== r.planned)
        return notify("计划已更新，请刷新");
      const job = asset.jobs.find((j) => j.state === "planned");
      modal(
        "核对变更",
        `<form id="decision" class="stack"><b>${esc(r.name + " · " + r.project + " / " + r.environment + " · " + asset.spec.region)}</b><small>${esc(r.plan)} · 有效至 ${date(r.planned + 3600)}</small><div class="note">${esc(r.reason)}</div><pre>${esc(JSON.stringify(JSON.parse(job?.result || "{}").changes || [], null, 2))}</pre>
 ${field("comment", "处理意见", "", "text", "required maxlength=500")}<div class="row">${r.mine ? '<button value="withdraw">撤回申请</button>' : '<button value="reject">驳回</button><button value="apply" class="primary">批准并应用</button>'}</div></form>`,
      );
      $("#decision").onsubmit = async (e) => {
        e.preventDefault();
        const action = e.submitter?.value,
          comment = read(e.target).comment;
        if (!action) return;
        if (action === "apply") {
          if (!confirm("批准后将修改真实云资源，可能产生费用。确认执行？"))
            return;
          await api("cloud/assets/" + r.asset + "/apply", {
            order: r.id,
            plan: r.plan,
            comment,
          });
        } else await api("cloud/changes/" + r.id, { action, comment });
        hide();
        if (hash === location.hash) await changes();
      };
    };
  });
}
export async function runs() {
  const hash = location.hash;
  const [history, targets, templates, schedules] = await Promise.all([
    api("cloud/runs?limit=51"),
    api("cloud/monitor"),
    api("cloud/run-templates"),
    api("cloud/run-schedules"),
  ]);
  if (hash !== location.hash) return;
  const available = targets.flatMap((x) =>
    x.runKinds.map((kind) => ({
      ...x,
      kind,
      assetId: x.id,
      id: kind === "drift" ? x.id : x.id + "/health",
    })),
  );
  page(
    head(
      "运维编排",
      "混合编排云资源漂移与中间件健康检查。发现异常可跳转，执行失败始终停止。",
      btn("个人模板", "templates") + btn("刷新", "reloadRuns"),
    ) +
      `<section class="card stack"><h2>巡检流程设计</h2><small>仅列出可用检查项。可拖动排序，最多 30 步。单项巡检的执行人和周期保持不变。</small>
 ${available.length ? `<form id="runForm" class="stack"><div class="row">${field("name", "任务名称", "", "text", "required maxlength=64")}${select("asset", "检查项与目标", Object.fromEntries(available.map((x) => [x.id, [checks[x.kind], x.project, x.environment, x.name, x.region].join(" / ")])))}${btn("添加步骤", "appendStep")}</div><div id="sequence"></div><div class="row">${btn("保存模板", "saveFlow")}${btn("设置定时计划", "scheduleFlow")}<button class="primary" id="submitRun">执行巡检</button></div></form>` : '<div class="empty">暂无可编排的资源</div>'}</section>
 ${plans(schedules, stage)}<section class="card stack"><div class="between"><h2>执行历史</h2>${btn("刷新历史", "reloadHistory")}</div><div id="runList"></div>${btn("加载更早记录", "olderRuns")}</section>`,
  );
  $("#reloadRuns").onclick = runs;
  bindPlans(schedules, () => location.hash === hash && runs());
  const list = $("#runList"),
    older = $("#olderRuns"),
    reload = $("#reloadHistory");
  function paint(entries) {
    list.innerHTML = table(
      ["名称", "发起人", "时间", "状态", "步骤", "操作"],
      entries.map((r, i) => [
        esc(r.name) +
          "<br><small>" +
          (r.schedule ? "定时触发" : "手动执行") +
          "</small>",
        esc(r.actor),
        date(r.created),
        stage(r.state),
        r.steps
          .map(
            (s, j) =>
              `${j + 1}. ${checks[s.kind]} · <a href="#inventory/${s.asset}">${esc(s.name)}</a> ${stage(s.state)} ${s.dest != null ? "异常 → " + (s.dest + 1) : ""} ${s.result ? esc(JSON.parse(s.result).join(" · ")) : ""}`,
          )
          .join("<br>"),
        r.canStop && r.state === "running"
          ? btn("停止后续步骤", "stopRun" + i)
          : "—",
      ]),
    );
    entries.forEach((r, i) => {
      const b = $("#stopRun" + i);
      if (b)
        b.onclick = async () => {
          await api("cloud/runs/" + r.id + "/stop", {});
          await runs();
        };
    });
  }
  let displayed = [];
  function show(items, append = false) {
    older.hidden = items.length <= 50;
    displayed = [...(append ? displayed : []), ...items.slice(0, 50)];
    paint(displayed);
  }
  async function loadHistory(append) {
    older.disabled = reload.disabled = true;
    try {
      const cursor = append ? "&before=" + displayed.at(-1).id : "";
      const items = await api("cloud/runs?limit=51" + cursor);
      if (list.isConnected) show(items, append);
    } finally {
      older.disabled = reload.disabled = false;
    }
  }
  reload.onclick = () => loadHistory(false);
  older.onclick = () => loadHistory(true);
  show(history);
  const form = $("#runForm");
  if (!form) $("#templates").onclick = () => templateList(templates);
  else
    workflow(
      form,
      available,
      templates,
      () => hash === location.hash && runs(),
    );
}
