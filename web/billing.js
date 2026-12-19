import {
  $,
  api,
  badge,
  btn,
  date,
  esc,
  field,
  head,
  page,
  read,
  select,
  table,
  notify,
} from "./base.js";
export async function billing() {
  const hash = location.hash;
  const [rows, accounts] = await Promise.all([
    api("cloud/billing"),
    api("cloud/costs"),
  ]);
  if (hash !== location.hash) return;
  page(
    head(
      "账单导入",
      "导入云厂商实际账单的 UTF-8 CSV 月度明细。与内部预算估算分开记录。",
      '<a href="#costs">返回成本分析</a>',
    ) +
      `<section class="card stack"><h2>月度账单</h2>${
        accounts.length
          ? `<form class="stack" id="billForm">
 <div class="row">${select("connection", "云账号", Object.fromEntries(accounts.map((r) => [r.id, r.name + " · " + r.cloud])))}${field("month", "账期", "", "month", "required")}${field("currency", "币种", "USD", "text", 'pattern="[A-Z]{3}" required maxlength=3')}</div>
 <small>每份文件仅含一个账号、账期和币种，逗号分隔，最多 8 MB。请先剔除合计行，按原始表头填写列名。账期支持 YYYY-MM、YYYYMM 和 ISO 日期，金额可为负数。</small>
 <div><a class="link" href="/billing-template.csv" download>下载示例 CSV</a></div>
 <label>账单文件<input type="file" accept=".csv" required id="billFile"></label>
 <div class="grid">${[
   ["period", "账期列", "month"],
   ["unit", "币种列", "currency"],
   ["service", "产品列", "service"],
   ["amount", "费用列", "cost"],
   ["account", "账号 ID 列（可选）", ""],
 ]
   .map(([k, label, v]) =>
     field(k, label, v, "text", k === "account" ? "" : "required"),
   )
   .join("")}</div>
 <div><button class="primary">预览账单</button></div></form><div id="billPreview"></div>`
          : "请先登记云账号"
      }</section>
 <section class="card stack"><h2>已导入账单</h2>${table(
   ["账期", "账号", "币种", "合计", "明细条数", "产品费用", "导入人 / 时间"],
   rows.map((r) => [
     r.month,
     esc(r.name) + (r.matched ? "" : badge("账号未核对")),
     r.currency,
     esc(r.total),
     r.count,
     detail(r),
     esc(r.actor) + "<br>" + date(r.updated),
   ]),
 )}</section>`,
  );
  const form = $("#billForm"),
    box = $("#billPreview");
  if (!form) return;
  let version = 0;
  form.oninput = form.onchange = () => {
    version++;
    box.replaceChildren();
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const rev = ++version;
    box.replaceChildren();
    const file = $("#billFile").files[0];
    if (!file || file.size > 8000000) return notify("请选择 8 MB 以内的文件");
    const body = {
      ...read(form),
      source: new TextDecoder("utf-8", { fatal: true }).decode(
        await file.arrayBuffer(),
      ),
    };
    if (rev !== version) return;
    const p = await api("cloud/billing", body);
    if (hash !== location.hash || rev !== version) return;
    box.innerHTML = `<div class="stack note"><b>${esc(body.month)} · ${esc(p.total)} ${body.currency} · ${p.count} 条</b>${detail(p)}<span>${p.matched ? "账号列已核对" : "未提供账号列，请自行核对云账号。"} ${p.previous ? "本次将替换同一账期和币种的原账单。" : ""}</span>${p.previous === p.digest ? "该账单已导入" : btn("确认导入", "confirmBill", "primary")}</div>`;
    const b = $("#confirmBill", box);
    if (b)
      b.onclick = async () => {
        if (rev !== version) return;
        b.disabled = true;
        try {
          await api("cloud/billing", {
            ...body,
            confirm: p.digest,
            previous: p.previous,
          });
          if (location.hash === hash) await billing();
        } finally {
          b.disabled = false;
        }
      };
  };
}
function detail(r) {
  return `<details><summary>产品拆分</summary>${table(
    ["产品", "金额"],
    Object.entries(r.services).map(([k, v]) => [esc(k), esc(v)]),
  )}</details>`;
}
