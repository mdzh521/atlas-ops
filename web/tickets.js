import {
  $,
  all,
  api,
  badge,
  btn,
  date,
  esc,
  field,
  head,
  hide,
  modal,
  notify,
  page,
  read,
  table,
} from "./base.js";
import { claim } from "./incidents.js";
const stages = {
  all: "全部",
  new: "待认领",
  urgent: "超时未认领",
  active: "处理中",
  review: "待复盘",
  closed: "已结单",
};
const actions = {
  opened: "自动建单",
  ack: "认领",
  comment: "跟进",
  escalate: "超时提醒",
  resolved: "监测恢复",
  closed: "采集管理关闭",
  close: "复盘结单",
};
let serial = 0;
export async function updateBell() {
  const id = ++serial,
    bell = $("#ticketBell");
  if (!bell) return;
  try {
    const totals = await Promise.all([
      api("operations/notices"),
      api("cloud/messages?summary=true"),
    ]);
    const count = totals[0].count + totals[1].count;
    if (id !== serial) return;
    $("b", bell).textContent = count > 99 ? "99+" : count || "";
    bell.title = "消息中心 · " + count + " 条未读";
  } catch {
    if (id !== serial) return;
    $("b", bell).textContent = "?";
    bell.title = "消息统计暂不可用";
  }
  bell.setAttribute("aria-label", bell.title);
}
export async function tickets(cat, key) {
  const hash = location.hash;
  let mode = "all",
    text = "",
    offset = 0,
    revision = 0;
  async function refresh() {
    const request = ++revision;
    const { rows, notice } = await api("operations/tickets");
    if (hash !== location.hash || request !== revision) return;
    updateBell();
    page(
      head(
        "事故工单",
        "机器异常自动建单。未认领满 15 分钟提醒，异常结束后由值班人员复盘结单。",
        btn("刷新", "refreshTickets"),
      ) +
        `<section class="card stack"><div class="between"><div class="row"><b>站内通知</b>${badge(notice.count + " 条未读", notice.count ? "bad" : "")}${notice.count ? btn("全部标为已读", "seenTickets") : ""}</div><input type="search" id="ticketSearch" placeholder="工单号、项目、机器、处理人" aria-label="搜索工单"></div>
   <div class="workloadStats">${Object.entries(stages)
     .map(
       ([k, v]) =>
         `<button data-stage="${k}"><small>${v}</small><b></b></button>`,
     )
     .join("")}</div>
   <div id="ticketRows"></div><div class="between"><small id="ticketCount"></small><div class="row">${btn("上一页", "prevTickets")}${btn("下一页", "nextTickets")}</div></div></section>`,
    );
    $("#refreshTickets").onclick = refresh;
    if ($("#seenTickets"))
      $("#seenTickets").onclick = async () => {
        await api("operations/notices", { through: notice.through });
        await refresh();
      };
    const input = $("#ticketSearch");
    input.value = text;
    input.oninput = () => {
      text = input.value;
      offset = 0;
      draw();
    };
    function draw() {
      const matches = rows.filter((t) =>
        [t.id, t.project, t.name, t.environment, t.ack, t.title]
          .join(" ")
          .toLowerCase()
          .includes(text.trim().toLowerCase()),
      );
      const filter = (k) =>
        k === "all" ? matches : matches.filter((t) => t.state === k);
      for (const b of all("[data-stage]")) {
        const k = b.dataset.stage;
        $("b", b).textContent = filter(k).length;
        b.setAttribute("aria-pressed", String(k === mode));
        b.onclick = () => {
          mode = k;
          offset = 0;
          draw();
        };
      }
      const selected = filter(mode);
      if (offset >= selected.length) offset = 0;
      const slice = selected.slice(offset, offset + 30);
      $("#ticketRows").innerHTML = table(
        ["工单 / 开始时间", "机器 / 项目", "异常", "进度", "处理人", "操作"],
        slice.map((t, i) => [
          `<b>${t.id.slice(0, 10)}</b> ${t.version > notice.seen ? badge("未读", "bad") : ""}<br><small>${date(t.started)}</small>`,
          `<a href="#machines/${t.machine}">${esc(t.name)}</a><br><small>${esc(t.project + " / " + t.environment)}</small>`,
          esc(t.title),
          badge(
            stages[t.state],
            t.state === "urgent" ? "bad" : t.state === "closed" ? "ok" : "",
          ),
          esc(t.ack || "—"),
          `<div class="row">${btn("处理记录", "timeline" + i)}${!t.ack && !t.ended && t.canEdit ? btn("认领", "take" + i, "primary") : ""}${t.canLogs ? `<a href="#logs/${t.machine}">日志</a>` : ""}</div>`,
        ]),
        "没有匹配的工单",
      );
      slice.forEach((t, i) => {
        $("#timeline" + i).onclick = () => detail(t);
        if ($("#take" + i))
          $("#take" + i).onclick = () =>
            claim({ name: t.name, id: t.machine }, t, refresh);
      });
      $("#ticketCount").textContent =
        `共 ${selected.length} 条 · 第 ${offset / 30 + 1} 页`;
      $("#prevTickets").disabled = !offset;
      $("#nextTickets").disabled = offset + 30 >= selected.length;
      $("#prevTickets").onclick = () => {
        offset -= 30;
        draw();
      };
      $("#nextTickets").onclick = () => {
        offset += 30;
        draw();
      };
    }
    async function detail(t) {
      const events = await api("operations/tickets/" + t.id);
      if (hash !== location.hash || request !== revision) return;
      if ((events.at(-1)?.seq || 0) !== t.version)
        return notify("工单已更新，请刷新列表");
      modal(
        "工单 " + t.id.slice(0, 10) + " · " + esc(t.name),
        `<div class="stack"><b>${esc(t.title)} · ${stages[t.state]}</b><small>${esc(t.evidence)}</small><div class="note">${esc(t.advice)}</div>
     ${table(
       ["时间", "进度", "操作人", "记录"],
       events.map((e) => [
         date(e.at),
         actions[e.action],
         esc(e.actor || "平台"),
         esc(e.note || "—"),
       ]),
       "历史事件暂无时间线",
     )}
     ${t.canEdit && !t.closed ? `<form class="stack" id="ticketForm">${field("note", "处理记录或复盘结论", "", "text", "required maxlength=500")}<div class="row"><button>添加记录</button>${t.ended ? '<button class="primary" value="close">复盘结单</button>' : ""}</div></form>` : ""}</div>`,
      );
      if ($("#ticketForm"))
        $("#ticketForm").onsubmit = async (e) => {
          e.preventDefault();
          const form = e.target;
          if (form.dataset.busy) return;
          form.dataset.busy = "1";
          try {
            await api("operations/tickets/" + t.id, {
              ...read(form),
              action: e.submitter?.value === "close" ? "close" : "comment",
              version: t.version,
            });
            if (form.isConnected && $("#modal").open) {
              hide();
              await refresh();
            }
          } finally {
            delete form.dataset.busy;
          }
        };
    }
    draw();
    if (key) {
      const t = rows.find((r) => r.id === key);
      key = "";
      if (t) await detail(t);
      else notify("工单不存在或无权查看");
    }
  }
  await refresh();
}
