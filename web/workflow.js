import { $, api, btn, esc, hide, modal, notify, read, select } from "./base.js";

import { checks, planDialog } from "./run-schedules.js";
export function workflow(form, available, templates, refresh) {
  const steps = [],
    routes = new Map();
  let drag = null;
  const name = form.elements.name;
  const data = () => ({
    name: read(form).name,
    assets: steps.map((x) => x.assetId),
    kinds: steps.map((x) => x.kind),
    routes: Object.fromEntries(
      steps.flatMap((x, i) =>
        routes.has(x.id)
          ? [[i, steps.findIndex((y) => y.id === routes.get(x.id))]]
          : [],
      ),
    ),
  });
  function move(from, to) {
    if (from === to || from < 0 || to < 0 || to >= steps.length) return;
    const next = steps.slice();
    next.splice(to, 0, ...next.splice(from, 1));
    const index = (id) => next.findIndex((x) => x.id === id);
    if ([...routes].some(([a, b]) => index(a) >= index(b)))
      return notify("此排序会产生逆向分支，请先调整异常路径");
    steps.splice(0, steps.length, ...next);
    draw();
  }
  function draw() {
    const box = $("#sequence");
    box.innerHTML = steps.length
      ? `<div class="flowEnd">开始巡检</div>${steps
          .map(
            (s, i) => `<article class="flowNode" id="node${i}" draggable="true">
  <div class="between"><div><small>步骤 ${i + 1}　·　${esc([s.project, s.environment, s.region].join(" / "))}</small><h3>${checks[s.kind]} · ${esc(s.name)}</h3></div>
  <div class="row">${i ? btn("上移", "up" + i) : ""}${i + 1 < steps.length ? btn("下移", "down" + i) : ""}${btn("移除", "drop" + i)}</div></div>
  <div class="between"><small>通过 → ${i + 1 === steps.length ? "结束" : "步骤 " + (i + 2)}　失败 → 停止</small>${select("route" + i, "发现异常", { "": "停止", ...Object.fromEntries(steps.slice(i + 1).map((x, j) => [x.id, "转至 " + (i + j + 2) + " · " + checks[x.kind] + " · " + x.name])) }, routes.get(s.id) || "")}</div></article>`,
          )
          .join("")}<div class="flowEnd">结束并汇总结果</div>`
      : '<div class="empty">选择资源并添加第一个检查步骤</div>';
    steps.forEach((s, i) => {
      if (i) $("#up" + i).onclick = () => move(i, i - 1);
      if (i + 1 < steps.length) $("#down" + i).onclick = () => move(i, i + 1);
      $("#drop" + i).onclick = () => {
        routes.delete(s.id);
        for (const [k, v] of routes) if (v === s.id) routes.delete(k);
        steps.splice(i, 1);
        draw();
      };
      form.elements["route" + i].onchange = (e) =>
        e.target.value ? routes.set(s.id, e.target.value) : routes.delete(s.id);
      const node = $("#node" + i);
      node.ondragstart = (e) => {
        drag = i;
        e.dataTransfer.setData("text/plain", String(i));
      };
      node.ondragover = (e) => e.preventDefault();
      node.ondrop = (e) => {
        e.preventDefault();
        if (drag !== null) move(drag, i);
        drag = null;
      };
      node.ondragend = () => (drag = null);
    });
    $("#scheduleFlow").disabled =
      $("#submitRun").disabled =
      $("#saveFlow").disabled =
        !steps.length;
  }
  $("#appendStep").onclick = () => {
    const x = available.find((x) => x.id === form.elements.asset.value);
    if (!x || steps.length >= 30 || steps.includes(x))
      return notify("请勿重复添加，每次最多 30 项");
    steps.push(x);
    draw();
  };
  $("#scheduleFlow").onclick = () => {
    if (steps.length && name.reportValidity())
      planDialog(data(), steps, refresh);
  };
  $("#saveFlow").onclick = async () => {
    if (!name.reportValidity()) return;
    const body = data(),
      saved = await api("cloud/run-templates", body);
    templates.unshift({ ...saved, ...body });
    notify("已保存个人模板");
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    if (!steps.length || $("#submitRun").disabled) return;
    $("#submitRun").disabled = true;
    try {
      await api("cloud/runs", data());
      await refresh();
    } finally {
      if (form.isConnected) $("#submitRun").disabled = false;
    }
  };
  $("#templates").onclick = () =>
    templateList(templates, (t) => {
      const targets = t.assets.map((k, i) =>
        available.find(
          (x) => x.assetId === k && x.kind === (t.kinds?.[i] || "drift"),
        ),
      );
      if (targets.some((x) => !x))
        return notify("部分目标当前不可巡检，未替换已有步骤");
      if (steps.length && !confirm("用模板替换当前步骤？")) return;
      name.value = t.name;
      steps.splice(0, steps.length, ...targets);
      routes.clear();
      for (const [i, j] of Object.entries(t.routes))
        routes.set(steps[i].id, steps[j].id);
      hide();
      draw();
    });
  draw();
}
export function templateList(templates, load) {
  modal(
    "个人编排模板",
    templates
      .map(
        (t, i) =>
          `<div class="between"><b>${esc(t.name)} · ${t.assets.length} 步</b><div class="row">${load ? btn("载入", "loadFlow" + i) : ""}${btn("删除", "deleteFlow" + i, "danger")}</div></div>`,
      )
      .join("") || "还没有保存的模板",
  );
  templates.forEach((t, i) => {
    if (load) $("#loadFlow" + i).onclick = () => load(t);
    $("#deleteFlow" + i).onclick = async () => {
      if (!confirm("删除个人模板？已执行任务记录会保留。")) return;
      await api("cloud/run-templates/" + t.id, null, "DELETE");
      templates.splice(i, 1);
      templateList(templates, load);
    };
  });
}
