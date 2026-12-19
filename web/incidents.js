import {
  $,
  all,
  api,
  badge,
  date,
  esc,
  field,
  hide,
  modal,
  notify,
  read,
  table,
} from "./base.js";
import { link } from "./projects.js";

export function claim(machine, incident, refresh) {
  modal(
    "认领事件",
    `<form id="ack" class="stack"><b>${esc(machine.name)} · ${esc(incident.title)}</b><small>${esc(incident.evidence)}</small>${field("note", "处理意见", "", "text", "required maxlength=300")}<button class="primary">确认认领</button></form>`,
  );
  const form = $("#ack"),
    button = $("button", form);
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (button.disabled) return;
    const data = read(form);
    if (!data.note) return notify("请填写处理意见");
    button.disabled = true;
    try {
      await api(
        "operations/machines/" + machine.id + "/ack/" + incident.id,
        data,
      );
    } catch (error) {
      button.disabled = false;
      if (form.isConnected) notify(error.message);
      return;
    }
    if (!form.isConnected || !$("#modal").open) return;
    hide();
    await refresh();
  };
}
const modes = {
  all: "全部告警",
  open: "机器待认领",
  taken: "机器已认领",
  cloud: "云资源异常",
};
export function inbox(machines, cloud, values, missing, state, refresh) {
  const records = machines
    .flatMap((m) =>
      m.incidents.map((i) => ({
        mode: i.ack ? "taken" : "open",
        m,
        i,
        text: [
          m.name,
          m.owner,
          m.project,
          m.environment,
          m.cloud,
          i.title,
          i.evidence,
          i.ack,
          i.note,
        ].join(" "),
        cells: [
          `<a href="#machines/${m.id}">${esc(m.name)}</a><br><small>${esc([m.project, m.environment, m.cloud].join(" · "))}</small>`,
          "机器",
          badge(i.title, "bad"),
          `${esc(i.evidence)}<br><small>发生于 ${date(i.started)}</small><details><summary>诊断建议</summary>${esc(i.advice)}</details>`,
          i.ack
            ? badge("已认领") +
              " " +
              esc(i.ack) +
              "<br><small>" +
              esc(i.note) +
              "</small>"
            : m.canEdit
              ? `<button data-claim="${i.id}">认领</button>`
              : badge("待认领"),
          `<a href="#tickets/${i.id}">工单</a>　<a href="#machines/${m.id}">详情</a>${m.canLogs ? `　<a href="#logs/${m.id}">日志</a>` : ""}`,
        ],
      })),
    )
    .sort(
      (a, b) =>
        Number(!!a.i.ack) - Number(!!b.i.ack) || b.i.started - a.i.started,
    );
  records.push(
    ...cloud.map(({ item, cells, text }) => ({
      mode: "cloud",
      text: [
        item.name,
        item.project,
        item.environment,
        item.product,
        item.region,
        text,
      ].join(" "),
      cells: [
        ...cells,
        "跟踪资源状态",
        `<a href="${link("inventory/" + item.id, values)}">详情</a>${item.sampled && item.canLogs ? `　<a href="#logs/app-${item.id}">日志</a>` : ""}`,
      ],
    })),
  );
  const box = $("#inbox");
  box.innerHTML = `<div class="between"><h2>待处理告警 · ${missing.length === 2 ? "—" : records.length}${missing.length ? "（数据不完整）" : ""}</h2><input id="incidentSearch" type="search" aria-label="搜索告警" placeholder="资源、项目、异常或处理人" maxlength="100"></div>
 ${missing.length ? `<div class="note" role="alert">${missing.join("、")}暂不可用，列表与统计仅包含成功读取的数据，请刷新重试。</div>` : ""}
 <div class="workloadStats">${Object.entries(modes)
   .map(
     ([key, label]) =>
       `<button data-mode="${key}"><small>${label}</small><b></b></button>`,
   )
   .join("")}</div>
 <small id="incidentCount" role="status"></small><div id="incidentList"></div>`;
  const input = $("#incidentSearch", box);
  input.value = state.search;
  input.oninput = render;
  function render() {
    state.search = input.value;
    const matches = records.filter((r) =>
      r.text.toLowerCase().includes(input.value.trim().toLowerCase()),
    );
    const byMode = (key) =>
      key === "all" ? matches : matches.filter((r) => r.mode === key);
    for (const b of all("[data-mode]", box)) {
      const key = b.dataset.mode;
      const unavailable =
        key === "all"
          ? missing.length === 2
          : missing.includes(key === "cloud" ? "云资源巡检" : "机器事件");
      $("b", b).textContent = unavailable ? "—" : byMode(key).length;
      b.setAttribute("aria-pressed", String(key === state.mode));
      b.onclick = () => {
        state.mode = key;
        render();
      };
    }
    const rows = byMode(state.mode);
    $("#incidentCount", box).textContent =
      `当前显示 ${rows.length} 条 · 认领仅记录处理人，机器恢复后自动关闭事件`;
    $("#incidentList", box).innerHTML = table(
      ["对象", "来源", "异常", "依据", "处理情况", "查看"],
      rows.map((r) => r.cells),
      missing.length
        ? "已读取的数据中没有匹配项，部分来源不可用"
        : records.length
          ? "没有符合条件的告警"
          : "当前没有已报告的异常",
    );
    const lookup = new Map(rows.filter((r) => r.i).map((r) => [r.i.id, r]));
    for (const b of all("[data-claim]", box)) {
      const { m, i } = lookup.get(b.dataset.claim);
      b.onclick = () => claim(m, i, refresh);
    }
  }
  render();
}
