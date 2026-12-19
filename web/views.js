import {
  $,
  all,
  api,
  esc,
  btn,
  field,
  hide,
  modal,
  notify,
  clouds,
} from "./base.js";
import { collections, link } from "./projects.js";

const endpoint = "cloud/dashboard/views";
function valid(data, f) {
  const members = f.group
    ? collections(data).find((g) => g.id === f.group)?.projects
    : data.projects;
  if (!members || (f.project && !members.includes(f.project))) return false;
  if (!f.environment && !f.cloud) return true;
  return [
    ...data.items,
    ...data.machines,
    ...Object.values(data.clusters),
  ].some(
    (x) =>
      members.includes(x.project) &&
      (!f.project || x.project === f.project) &&
      (!f.environment || x.environment === f.environment) &&
      (!f.cloud || x.cloud === f.cloud),
  );
}

function description(data, f) {
  const group = collections(data).find((g) => g.id === f.group);
  return [
    group?.name,
    f.project || "全部项目",
    f.environment,
    clouds[f.cloud],
    f.period === "7d" ? "7 天" : "24 小时",
  ]
    .filter(Boolean)
    .join(" / ");
}

export function startView(data) {
  const pinned = data.views.find((v) => v.pinned);
  if (!location.hash && pinned && valid(data, pinned.filters)) {
    location.hash = link("home", pinned.filters);
    return true;
  }
  return false;
}

export function viewBar(data, values) {
  const current = link("home", values);
  const pinned = data.views.find((v) => v.pinned);
  const unavailable = pinned && !valid(data, pinned.filters);
  return `<div class="between savedBar"><div class="row"><b>我的视图</b>${
    data.views.length
      ? `<select id="myViews" aria-label="切换个人视图"><option value="">当前筛选</option>${data.views
          .map((v) => {
            const ok = valid(data, v.filters);
            return `<option value="${v.id}" ${ok ? "" : "disabled"} ${ok && link("home", v.filters) === current ? "selected" : ""}>${v.pinned ? "首页 · " : ""}${esc(v.name)}${ok ? "" : " · 范围不可用"}</option>`;
          })
          .join("")}</select>`
      : "<small>保存常用筛选，下次直接打开。</small>"
  }</div><div class="row">${btn("保存当前视图", "saveView")}${data.views.length ? btn("管理视图", "manageViews", "link") : ""}</div></div>${unavailable ? '<div class="note">默认视图的范围已不可用。请在「管理视图」中改选首页或更新范围。</div>' : ""}`;
}

export function bindViews(data, values, refresh) {
  const done = async (message) => {
    hide();
    await refresh();
    notify(message);
  };
  const edit = (v) => {
    const missing = v && !valid(data, v.filters);
    modal(
      v ? "编辑个人视图" : "保存个人视图",
      `<form id="viewForm" class="stack">${field("name", "视图名称", v?.name, "text", "required maxlength=48")}${v ? `<small>原范围 · ${missing ? "不可用" : esc(description(data, v.filters))}</small>${field("replace", "用当前筛选替换原范围", missing, "checkbox", missing ? "disabled" : "")}` : ""}<div class="note">当前筛选 · ${esc(description(data, values))}</div>${field("pinned", "设为登录首页", v?.pinned, "checkbox")}<small>仅自己可见。直接打开指定页面时优先使用链接中的条件。</small><button class="primary">保存</button></form>`,
    );
    const form = $("#viewForm");
    form.onsubmit = async (e) => {
      e.preventDefault();
      const filters = v && !form.elements.replace.checked ? v.filters : values;
      if (!valid(data, filters)) return notify("请先选择可用的项目范围");
      await api(
        endpoint + (v ? "/" + v.id : ""),
        {
          name: form.elements.name.value.trim(),
          filters,
          pinned: form.elements.pinned.checked,
          revision: v?.revision || 0,
        },
        v ? "PUT" : "POST",
      );
      await done("个人视图已保存");
    };
  };
  $("#saveView").onclick = () => edit();
  if (!data.views.length) return;
  $("#myViews").onchange = (e) => {
    const v = data.views.find((x) => x.id === e.target.value);
    if (v) location.hash = link("home", v.filters);
  };
  $("#manageViews").onclick = () => {
    modal(
      "管理个人视图",
      `<div class="stack">${data.views.map((v) => `<div class="between"><div><b>${esc(v.name)}${v.pinned ? " · 首页" : ""}</b><br><small>${valid(data, v.filters) ? esc(description(data, v.filters)) : "原范围不可用，可替换为当前筛选"}</small></div><div class="row"><button data-viewedit="${v.id}">编辑</button><button class="danger" data-viewremove="${v.id}">删除</button></div></div>`).join("")}</div>`,
    );
    for (const b of all("[data-viewedit]"))
      b.onclick = () =>
        edit(data.views.find((v) => v.id === b.dataset.viewedit));
    for (const b of all("[data-viewremove]"))
      b.onclick = async () => {
        const v = data.views.find((x) => x.id === b.dataset.viewremove);
        if (!confirm("删除个人视图「" + v.name + "」？项目和资源将保留。"))
          return;
        await api(
          endpoint + "/" + v.id + "?revision=" + v.revision,
          undefined,
          "DELETE",
        );
        await done("已删除个人视图");
      };
  };
}
