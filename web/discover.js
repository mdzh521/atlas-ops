import {
  $,
  all,
  api,
  badge,
  btn,
  clouds,
  date,
  esc,
  field,
  head,
  hide,
  modal,
  notify,
  options,
  page,
  read,
  select,
  table,
} from "./base.js";
import { topology } from "./topology.js";
import { param } from "./cloud.js";

const states = {
  available: "待核对",
  managed: "已纳管",
  registered: "已登记",
  conflict: "已占用",
};
const jobs = {
  queued: "排队中",
  running: "读取中",
  failed: "失败",
  ready: "已完成",
};

export async function discover(cat, id) {
  const [connections, history] = await Promise.all([
    api("cloud/connections"),
    api("cloud/scans"),
  ]);
  const accounts = connections.items.filter(
    (a) => a.status === "enabled" && connections.available,
  );
  const title = head(
    "发现已有资源",
    "按连接和产品只读查询。结果仅本人可见，保留一小时。",
    '<a class="button" href="#inventory">资源与任务</a>',
  );
  if (!accounts.length)
    return page(
      title +
        '<div class="card empty">暂无已启用且已授权的云账号。' +
        (cat.admin
          ? '<a href="#accounts" class="link">接入云账号</a>'
          : "请联系管理员授权。") +
        "</div>",
    );
  const byId = (k) => accounts.find((a) => a.id === k);
  const selected = history.find((h) => h.id === id);
  page(
    title +
      `<div class="card stack"><div class="grid">${select("source", "执行账号", Object.fromEntries(accounts.map((a) => [a.id, clouds[a.cloud] + " · " + a.name + " / " + a.region])), selected?.account)}${select("product", "云产品", [])}</div>
 <div class="between"><span id="range"></span>${btn("开始只读发现", "scan", "primary")}</div><small>列表受云端权限与接口分页限制。未列出的产品可以通过创建与纳管按 ID 导入。</small></div><div id="snapshot" class="card stack"></div>
 <section class="card stack"><h2>近期发现</h2>${table(
   ["时间", "连接", "产品", "状态"],
   history.map((h) => [
     `<a class="link" href="#discover/${esc(h.id)}">${date(h.created)}</a>`,
     esc(byId(h.account)?.name),
     esc(h.vpc ? "拓扑 · " + h.vpc : cat.products[h.product].title),
     badge(jobs[h.state]),
   ]),
 )}</section>`,
  );
  const source = $("[name=source]"),
    product = $("[name=product]"),
    box = $("#snapshot");
  function update() {
    const a = byId(source.value);
    product.innerHTML = options(
      Object.fromEntries(
        cat.discoverable
          .filter((k) => cat.products[k].cloud === a.cloud)
          .map((k) => [k, cat.products[k].title]),
      ),
      selected?.product,
    );
    $("#range").textContent = [a.project, a.environment, a.account].join(" / ");
  }
  source.onchange = update;
  update();
  $("#scan").onclick = async (e) => {
    e.target.disabled = true;
    try {
      const job = await api(
        "cloud/scans/" + source.value + "/" + product.value,
        {},
      );
      location.hash = "discover/" + job.id;
    } finally {
      e.target.disabled = false;
    }
  };
  if (!id) {
    box.textContent = "选择云账号和产品发起发现，或从下方打开历史结果。";
    return;
  }
  const load = async () => {
    if (!box.isConnected) return;
    let r;
    try {
      r = await api("cloud/scans/" + id);
    } catch (e) {
      box.textContent = e.message;
      return;
    }
    if (!box.isConnected) return;
    if (r.state === "queued" || r.state === "running") {
      box.textContent = jobs[r.state] + "，可离开页面后从近期发现查看。";
      setTimeout(load, 2500);
      return;
    }
    if (r.state === "failed") {
      box.textContent = r.error;
      return;
    }
    const a = byId(r.account),
      p = cat.products[r.product];
    if (!a) {
      box.textContent = "连接不可用";
      return;
    }
    if (r.topology)
      return topology(box, a, r, states, load, (key, rows) =>
        prepare(
          a,
          cat.products[key],
          key,
          rows.map((s) => s.external),
          load,
          Object.fromEntries(rows.map((s) => [s.external, s.params])),
        ),
      );
    const chosen = new Set();
    box.innerHTML = `<div class="between"><h2>${esc(a.name)} · ${esc(p.title)}</h2>${btn("刷新登记状态", "match")}</div>
   <small>${esc(a.region)} · ${date(r.finished)} · 共 ${r.items.length} 项。重新发现可更新云端数据。</small>
   <div class="row"><input id="find" type="search" placeholder="按资源 ID 搜索" aria-label="搜索资源 ID"><select id="stateFilter" aria-label="登记状态">${options({ "": "全部状态", ...states })}</select>${r.canImport ? btn("核对所选", "prepare", "primary") : "仅查看，未授予整类纳管权限"}</div>
   <div id="matches"></div><div class="between">${btn("上一页", "prior")}<span id="count"></span>${btn("下一页", "next")}</div>`;
    $("#match").onclick = load;
    let index = 0;
    function draw() {
      const list = r.items.filter(
        (v) =>
          v.external
            .toLowerCase()
            .includes($("#find").value.trim().toLowerCase()) &&
          (!$("#stateFilter").value || v.state === $("#stateFilter").value),
      );
      const rows = list.slice(index, index + 50);
      $("#matches").innerHTML = table(
        ["选择", "资源 ID", "登记状态", "操作"],
        rows.map((v, i) => [
          v.state === "available" && r.canImport
            ? `<input type="checkbox" data-pick="${i}" aria-label="选择 ${esc(v.external)}" ${chosen.has(v.external) ? "checked" : ""}>`
            : "—",
          esc(v.external),
          badge(states[v.state], v.state === "managed" ? "ok" : ""),
          (r.product.endsWith(".network")
            ? `<button data-topology="${i}">查看拓扑</button> `
            : "") +
            (v.asset
              ? `<a class="link" href="#inventory/${esc(v.asset)}">查看记录</a>`
              : "—"),
        ]),
        "未找到匹配项",
      );
      all("[data-topology]", box).forEach(
        (b) =>
          (b.onclick = async () => {
            b.disabled = true;
            try {
              const job = await api("cloud/scans/" + a.id + "/" + r.product, {
                vpc: rows[b.dataset.topology].external,
              });
              location.hash = "discover/" + job.id;
            } finally {
              b.disabled = false;
            }
          }),
      );
      $("#count").textContent =
        list.length +
        " 项 · 第 " +
        (1 + index / 50) +
        " 页 · 已选 " +
        chosen.size;
      $("#prior").disabled = !index;
      $("#next").disabled = index + 50 >= list.length;
      if ($("#prepare")) $("#prepare").disabled = !chosen.size;
      for (const input of all("[data-pick]", box))
        input.onchange = () => {
          const key = rows[input.dataset.pick].external;
          if (!input.checked) chosen.delete(key);
          else if (chosen.size < 20) chosen.add(key);
          else notify("每次最多核对 20 项");
          draw();
        };
    }
    $("#prior").onclick = () => {
      index -= 50;
      draw();
    };
    $("#next").onclick = () => {
      index += 50;
      draw();
    };
    $("#find").oninput = $("#stateFilter").onchange = () => {
      index = 0;
      draw();
    };
    if ($("#prepare"))
      $("#prepare").onclick = () => prepare(a, p, r.product, [...chosen], load);
    draw();
  };
  await load();
}

function prepare(a, p, product, ids, reload, defaults = {}) {
  const specs = [];
  let idx = 0;
  function edit() {
    const external = ids[idx],
      prev = specs[idx];
    const suggested = external
      .split("/")
      .pop()
      .toLowerCase()
      .replace(/[^a-z0-9-]/g, "-")
      .slice(0, 62)
      .replace(/-+$/, "");
    modal(
      "核对导入参数 · " + (idx + 1) + " / " + ids.length,
      `<form id="adopt" class="stack"><b>${esc(a.name + " / " + a.region + " / " + p.title)}</b><code>${esc(external)}</code>
  <div class="note">${defaults[external] ? "已按拓扑快照预填可读取的字段。" : "发现仅返回 ID。"}请逐项核对实际云端配置，包括默认值。首次导入只读取对象并登记状态，后续变更另外生成计划。</div>
  ${field("name", "平台资源名", prev?.name || suggested, "text", "required")}
  <div class="grid" id="details">${Object.entries(p.fields)
    .map(([k, s]) => param(k, s, prev?.params[k] ?? defaults[external]?.[k]))
    .join("")}</div>
  <div class="row">${idx ? btn("上一项", "previous") : ""}<button class="primary">${idx === ids.length - 1 ? "生成核对清单" : "核对下一项"}</button></div></form>`,
    );
    if ($("#previous"))
      $("#previous").onclick = () => {
        idx--;
        edit();
      };
    $("#adopt").onsubmit = async (e) => {
      e.preventDefault();
      const spec = {
        product,
        external,
        connection: a.id,
        project: a.project,
        environment: a.environment,
        region: a.region,
        name: e.target.elements.name.value.trim(),
        params: read($("#details")),
      };
      if (specs.some((s, i) => i !== idx && s.name === spec.name))
        throw Error("所选记录的名称不能重复");
      const submit = $("button.primary", e.target);
      submit.disabled = true;
      try {
        await api("cloud/review", spec);
        if (!e.target.isConnected || !$("#modal").open) return;
        specs[idx] = spec;
        if (idx + 1 < ids.length) {
          idx++;
          edit();
        } else summary();
      } finally {
        submit.disabled = false;
      }
    };
  }
  function summary() {
    modal(
      "确认纳管 · " + a.name,
      `<p>${esc([a.project, a.environment, a.region, p.title].join(" / "))}</p>${table(
        ["资源名", "云端 ID", "结果"],
        specs.map((s, i) => [
          esc(s.name),
          esc(s.external),
          `<span id="result${i}">等待提交</span>`,
        ]),
      )}
  <div class="note">每项独立入队并占用配额。关闭窗口会停止提交剩余项目。已提交的任务可在资源与任务查看最终结果。</div>
  <div class="row">${btn("返回修改", "revise")}${btn("提交 " + ids.length + " 项纳管", "send", "primary")}</div>`,
    );
    $("#revise").onclick = edit;
    $("#send").onclick = async (e) => {
      e.target.disabled = true;
      $("#revise").disabled = true;
      for (const [i, s] of specs.entries()) {
        if (!e.target.isConnected || !$("#modal").open) break;
        const cell = $("#result" + i);
        try {
          const job = await api("cloud/assets", s);
          cell.innerHTML = `<a class="link" href="#inventory/${esc(job.id)}">已入队</a>`;
        } catch (error) {
          cell.textContent = error.message;
        }
      }
      if (e.target.isConnected) {
        e.target.textContent = "完成并返回";
        e.target.disabled = false;
        e.target.onclick = hide;
      }
      await reload();
    };
  }
  edit();
}
