import { strip } from "./insights.js";
import { inbox } from "./incidents.js";
import { drill, link, query } from "./projects.js";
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
  modal,
  options,
  page,
  table,
} from "./base.js";
const states = {
  ok: "正常",
  alert: "发现异常",
  failed: "检查失败",
  running: "检查中",
  queued: "排队中",
  paused: "已暂停",
};
const periods = {
  0: "仅本次",
  15: "每 15 分钟",
  60: "每小时",
  360: "每 6 小时",
  1440: "每天",
};
const labels = { drift: "资源漂移", health: "中间件健康" };
let generation = 0;
export async function monitor(cat) {
  const mode = query().get("alerts");
  return load({
    mode: ["cloud", "open", "taken"].includes(mode) ? mode : "all",
    search: "",
    admin: cat?.admin,
  });
}
async function load(state) {
  const current = ++generation;
  const hash = location.hash;
  const focus = await drill();
  const [cloud, hosts] = await Promise.allSettled([
    api("cloud/monitor"),
    api("operations/machines"),
  ]);
  if (current !== generation) return;
  const missing = [];
  if (cloud.status === "rejected") missing.push("云资源巡检");
  if (hosts.status === "rejected") missing.push("机器事件");
  const items = (cloud.value ?? []).filter(focus.matches);
  const machines = (hosts.value ?? []).filter(focus.matches);
  const refresh = () =>
    location.hash === hash && $("#inbox") ? load(state) : undefined;
  if (location.hash !== hash || hash.split("?")[0] !== "#monitor") return;
  const alarms = [];
  const rows = [];
  for (const item of items) {
    const target = `<a href="${link("inventory/" + item.id, focus.values)}">${esc(item.name)}</a><br><small>${esc([item.project, item.environment, item.product, item.region].join(" · "))}</small>`;
    for (const issue of item.issues)
      alarms.push({
        item,
        text: issue,
        cells: [
          target,
          "任务",
          badge(issue, "bad"),
          "进入资源详情核对任务记录",
        ],
      });
    for (const k of Object.keys(labels)) {
      const p = item.probes[k];
      const available = item.kinds.includes(k);
      if (!available && !p) continue;
      const bad = ["failed", "alert"].includes(p?.last);
      const info = (p?.result || []).map(esc).join("<br>");
      const status = p
        ? badge(states[p.state], bad ? "bad" : p.state === "ok" ? "ok" : "")
        : badge("尚未检查");
      if (bad)
        alarms.push({
          item,
          text: [labels[k], states[p.last], ...(p.result || [])].join(" "),
          cells: [
            target,
            labels[k],
            badge(states[p.last], "bad"),
            info + "<br><small>" + date(p.checked) + "</small>",
          ],
        });
      const busy = ["queued", "running"].includes(p?.state);
      const actions = item.reserved?.includes(k)
        ? '<a href="#runs">编排进行中</a>'
        : item.writable
          ? `<div class="row">${available && !busy ? `<select aria-label="${esc(item.name)} 巡检频率">${options(periods, String(p?.minutes || 0))}</select><button data-probe="${item.id}/${k}">立即检查</button>` : available ? "" : "等待资源就绪"}${p?.minutes || p?.state === "queued" ? `<button data-stop="${item.id}/${k}">暂停</button>` : ""}</div>`
          : "只读";
      rows.push([
        target,
        labels[k],
        status + (info ? `<br><small>${info}</small>` : ""),
        p ? date(p.updated) : "—",
        p?.minutes
          ? periods[p.minutes] +
            (p.due
              ? `<br><small>${p.recheck ? "自动复查" : "下次"} ${date(p.due)}</small>`
              : "")
          : "—",
        actions +
          ` <button class="link" data-history="${item.id}/${k}">历史记录</button>`,
      ]);
    }
  }
  const probes = items.flatMap((i) => Object.values(i.probes));
  const recurring = probes.filter((p) => p.minutes && p.state !== "paused");
  const abnormal = probes.filter((p) => ["failed", "alert"].includes(p.last));
  page(
    head(
      "巡检与告警",
      "仅显示有查看权限的资源。检查不会自动修复或重启服务。",
      (state.admin ? btn("中心 Worker", "workerStatus") : "") +
        btn("刷新", "refreshChecks"),
    ) +
      focus.bar +
      (cloud.status === "fulfilled"
        ? strip([
            ["云资源", items.length, rows.length + " 项可见检查"],
            [
              "周期巡检",
              recurring.length,
              probes.filter((p) => p.recheck && p.due).length + " 项自动复查",
            ],
            [
              "排队 / 执行",
              probes.filter((p) => p.state === "queued").length +
                " / " +
                probes.filter((p) => p.state === "running").length,
              "当前巡检任务",
            ],
            ["上次异常", abnormal.length, "含检查失败", abnormal.length],
          ])
        : "") +
      `<section class="card stack" id="inbox"></section>
 <section class="card stack"><h2>巡检任务</h2><p class="muted">选择频率后立即检查将更新该项计划。仅本次会关闭原有周期。周期中间件检查发现异常后，平台会在 2 分钟后安排一次只读复查，随后恢复原周期。</p>${table(["资源", "检查项", "最新结果", "状态更新时间", "周期", "操作"], rows, cloud.status === "rejected" ? "云资源巡检暂不可用，请刷新重试。" : "暂无可巡检的资源。创建或导入真实云资源后可在此发起检查。")}</section>`,
  );
  inbox(machines, alarms, focus.values, missing, state, refresh);
  $("#refreshChecks").onclick = refresh;
  if (state.admin)
    $("#workerStatus").onclick = async () => {
      const r = await api("cloud/worker-status");
      modal(
        "中心 Worker · 主备状态",
        `<p>${badge(r.ready ? "主节点就绪" : "主节点未就绪", r.ready ? "ok" : "bad")}　${r.standby.length} 个备用进程</p>${table(["角色", "主机", "进程", "时间"], [...(r.active ? [[r.ready ? "主节点" : "持锁中", esc(r.active.host), r.active.pid, "接管 " + date(r.active.at)]] : []), ...r.standby.map((s) => ["备用", esc(s.host), s.pid, "心跳 " + date(s.at)])], "未发现执行节点")}<small>同一共享卷仅由一个进程执行任务。主进程退出并释放锁后，备用进程自动接管。失联但仍持锁时不会强制抢占。</small>`,
      );
    };
  for (const b of all("[data-history]"))
    b.onclick = async () => {
      const [id, kind] = b.dataset.history.split("/");
      modal(
        items.find((i) => i.id === id).name + " · " + labels[kind],
        '<small>最近 30 天 · 最多 500 条 · 从启用历史记录后开始统计</small><div id="probeHistory">读取中…</div>',
      );
      const box = $("#probeHistory");
      try {
        const records = await api(
          "cloud/monitor/" + b.dataset.history + "/history",
        );
        box.innerHTML = table(
          ["完成时间", "结果", "说明"],
          records.map((x) => [
            date(x.at),
            badge(states[x.state], x.state === "ok" ? "ok" : "bad"),
            x.result.map(esc).join("<br>"),
          ]),
          "暂无已完成的巡检",
        );
      } catch (e) {
        box.textContent = e.message;
      }
    };
  for (const b of all("[data-probe],[data-stop]"))
    b.onclick = async () => {
      b.disabled = true;
      try {
        await api(
          "cloud/monitor/" + (b.dataset.probe || b.dataset.stop),
          b.dataset.stop
            ? { stop: true }
            : { minutes: Number(b.previousElementSibling.value) },
        );
        notify(b.dataset.stop ? "已暂停后续检查" : "已提交巡检");
        await refresh();
      } finally {
        b.disabled = false;
      }
    };
}
