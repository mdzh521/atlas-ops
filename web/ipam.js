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
  options,
  page,
  read,
  select,
  table,
} from "./base.js";

const size = (n) => n.toLocaleString("zh-CN");
const base = "cloud/pools";
export async function ipam(cat) {
  const pools = await api(base);
  const canCreate = cat.admin || cat.canAllocate;
  page(
    head(
      "地址池 · IPAM",
      "按项目和环境统一规划三云 IPv4 地址。容量包含已登记网络、子网和有效预留，重叠部分只计算一次。",
      '<a class="button" href="#new/foundation">搭建网络基座</a>' +
        btn("刷新", "reloadPools") +
        (canCreate ? btn("新建地址池", "newPool", "primary") : ""),
    ) +
      `<section class="card stack"><div class="between"><h2>地址池用量</h2><input type="search" id="poolFilter" placeholder="搜索项目、环境、池名或网段" aria-label="搜索地址池"></div><div id="poolData" class="stack"></div></section>`,
  );
  $("#reloadPools").onclick = () => ipam(cat);
  async function save(path, body, method) {
    await api(path, body, method);
    hide();
    if (location.hash === "#ipam") await ipam(cat);
  }
  function edit(title, fields, path) {
    modal(
      title,
      `<form class="stack" id="ipamForm">${fields}<button class="primary">确认提交</button></form>`,
    );
    $("#ipamForm").onsubmit = async (e) => {
      e.preventDefault();
      const button = $("button", e.target);
      button.disabled = true;
      try {
        const data = read(e.target);
        if (data.prefix) data.prefix = Number(data.prefix);
        await save(path, data);
      } finally {
        button.disabled = false;
      }
    };
  }
  if (canCreate)
    $("#newPool").onclick = () =>
      edit(
        "新建地址池",
        `<div class="grid">${field("project", "项目", "default", "text", "required")}${field("environment", "环境", "dev", "text", "required")}${field("name", "池名", "", "text", "required")}${field("cidr", "私有 IPv4 网段", "", "text", 'placeholder="10.64.0.0/12" required')}</div><small>同一项目环境内的地址池不可重叠。已有资产会计入用量。</small>`,
        base,
      );
  function draw() {
    const query = $("#poolFilter").value.trim().toLowerCase();
    const list = pools.filter((p) =>
      [
        p.name,
        p.project,
        p.environment,
        p.cidr,
        ...p.leases.flatMap((x) => [x.label, x.cidr]),
      ].some((x) => x.toLowerCase().includes(query)),
    );
    $("#poolData").innerHTML =
      list
        .map((p, i) => {
          const used = p.total - p.free;
          return `<article class="card stack"><div class="between"><div><small>${esc(p.project)} / ${esc(p.environment)}</small><h3>${esc(p.name)} · ${esc(p.cidr)}</h3></div><div class="row">${btn("登记明细", "poolUsage" + i)}${p.edit ? btn("预留网段", "reserve" + i, "primary") + (used ? "" : btn("删除空池", "deletePool" + i)) : badge("只读")}</div></div>
 <div><div class="between"><b>已用 ${size(used)} / ${size(p.total)}</b><span>${((used * 100) / p.total).toFixed(1)}%</span></div><meter aria-label="已用地址数" min="0" max="${p.total}" value="${used}"></meter><small>剩余 ${size(p.free)} 个地址 · 最大空闲块 ${esc(p.largest || "无")}</small></div>
 ${table(
   ["预留网段", "用途", "申请人", "状态", "到期时间", "操作"],
   p.leases.map((x, j) => [
     esc(x.cidr),
     esc(x.label),
     esc(x.actor),
     x.bound ? badge("已绑定", "ok") : badge("已预留"),
     x.bound ? "持续占用" : date(x.expires),
     x.asset
       ? `<a class="link" href="#inventory/${esc(x.asset)}">查看网络</a>`
       : !x.bound && p.edit
         ? btn("续期", "extend" + i + "-" + j) +
           btn("释放", "release" + i + "-" + j)
         : "—",
   ]),
   "暂无预留记录",
 )}</article>`;
        })
        .join("") ||
      '<div class="empty">没有匹配的地址池。管理地址池需要 IPAM 授权。</div>';
    list.forEach((p, i) => {
      const url = base + "/" + p.id;
      $("#poolUsage" + i).onclick = async () => {
        const rows = await api(url + "/usage");
        modal(
          "登记明细 · " + p.name,
          "<small>仅展示有权查看的登记记录。地址池用量还包括未绑定的预留和其他受限记录，父网段和子网可能重叠。</small>" +
            table(
              ["名称", "产品", "区域", "状态", "登记地址"],
              rows.map((x) => [
                `<a class="link" href="#inventory/${esc(x.id)}">${esc(x.name)}</a>`,
                esc(cat.products[x.product].title),
                esc(x.region),
                esc(
                  {
                    queued: "排队中",
                    running: "执行中",
                    failed: "失败",
                    planned: "待应用",
                    managed: "已纳管",
                    preview: "本地预览",
                  }[x.state] || x.state,
                ),
                esc(x.addresses.join(", ")),
              ]),
              "暂无可见记录",
            ),
        );
      };
      if (!p.edit) return;
      $("#reserve" + i).onclick = () => {
        edit(
          "预留网段 · " + p.cidr,
          field("label", "用途", "", "text", "required") +
            select(
              "prefix",
              "自动分配前缀",
              Object.fromEntries(
                Array.from({ length: 11 }, (_, n) => n + 16)
                  .filter((n) => n >= Number(p.cidr.split("/")[1]))
                  .map((n) => [n, "/" + n]),
              ),
            ) +
            field("cidr", "指定网段（可选，优先使用）") +
            field(
              "hours",
              "有效期（小时）",
              24,
              "number",
              "required min=1 max=8760",
            ) +
            "<small>自动分配选择地址最小的可用块。创建网络基座时选择此预留即可绑定。</small>",
          url + "/reserve",
        );
      };
      const del = $("#deletePool" + i);
      if (del)
        del.onclick = () => {
          if (confirm("删除空地址池 " + p.name + "？"))
            return save(url, null, "DELETE");
        };
      p.leases.forEach((x, j) => {
        const renew = $("#extend" + i + "-" + j);
        if (renew)
          renew.onclick = () =>
            edit(
              "续期 · " + x.cidr,
              field(
                "hours",
                "增加时长（小时）",
                24,
                "number",
                "required min=1 max=8760",
              ) +
                "<small>从原到期时间开始延长，剩余时间最多 8760 小时。</small>",
              url + "/leases/" + x.id + "/extend",
            );
        const b = $("#release" + i + "-" + j);
        if (b)
          b.onclick = () => {
            if (confirm("释放 " + x.cidr + " 后该网段可重新分配。继续？"))
              return save(url + "/leases/" + x.id, null, "DELETE");
          };
      });
    });
  }
  $("#poolFilter").oninput = draw;
  draw();
}

export function chooseLease(form, apply) {
  const load = $("#loadLease");
  const input = $("[name=lease]");
  let choices = [];
  load.onclick = async () => {
    const pools = await api(base);
    if (!load.isConnected) return;
    choices = pools
      .filter(
        (p) =>
          p.edit &&
          p.project === form.elements.project.value.trim() &&
          p.environment === form.elements.environment.value.trim(),
      )
      .flatMap((p) =>
        p.leases.filter((x) => !x.bound).map((x) => ({ ...x, pool: p.name })),
      );
    const old = input.value;
    input.innerHTML = options(
      {
        "": "不绑定预留",
        ...Object.fromEntries(
          choices.map((x) => [x.id, x.pool + " · " + x.cidr + " · " + x.label]),
        ),
      },
      old,
    );
    $("#leaseNote").textContent = choices.length
      ? "选择预留将重新划分子网，提交后长期占用。"
      : "当前项目环境没有可绑定的预留。";
    if (old && !input.value) apply("");
  };
  input.onchange = () =>
    apply(choices.find((x) => x.id === input.value)?.cidr || "");
  for (const k of ["project", "environment"])
    form.elements[k].addEventListener("input", () => {
      if (!load.isConnected) return;
      if (input.value) apply("");
      input.innerHTML = options({ "": "不绑定预留" });
      $("#leaseNote").textContent = "项目环境已更改，请重新读取。";
    });
}
