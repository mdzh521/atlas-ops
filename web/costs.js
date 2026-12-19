import {
  $,
  api,
  head,
  page,
  btn,
  badge,
  cats,
  clouds,
  esc,
  table,
  select,
} from "./base.js";
import { limits } from "./accounts.js";
const amount = (v) =>
  (v / 100).toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
export async function costs() {
  const hash = location.hash;
  const rows = await api("cloud/costs");
  if (hash !== location.hash) return;
  page(
    head(
      "成本分析",
      "按主资源占用量与内部月单价估算，币种分开统计。云厂商实际账单、按量用量和附属磁盘等费用未计入。",
      '<a href="#billing">导入实际账单</a>' + btn("刷新", "reloadCosts"),
    ) +
      `<section class="card stack"><div class="row">${select("cloud", "云平台", { "": "全部", ...clouds })}${select("project", "项目", { "": "全部", ...Object.fromEntries(rows.map((x) => [x.project, x.project])) })}</div><div class="grid" id="costSummary"></div></section><section class="card stack"><h2>账号预算</h2><div id="costRows"></div><small>月度预算为 0 表示不限额。已提交真实应用或导入的记录可能在失败后仍占用额度。预算占用只统计已计价部分。</small></section><section class="card stack"><h2>按资源类别拆分</h2><div id="breakdown"></div></section>`,
  );
  $("#reloadCosts").onclick = costs;
  const provider = $("[name=cloud]"),
    project = $("[name=project]");
  function draw() {
    const filtered = rows.filter(
      (r) =>
        (!provider.value || provider.value === r.cloud) &&
        (!project.value || project.value === r.project),
    );
    const currencies = [...new Set(filtered.map((r) => r.currency))];
    const breakdown = [];
    $("#costSummary").innerHTML =
      currencies
        .map((currency) => {
          const group = filtered.filter((r) => r.currency === currency);
          let missing = 0;
          for (const [k, label] of Object.entries(cats)) {
            const n = group.reduce((a, r) => a + (r.counts[k] || 0), 0);
            if (!n) continue;
            const gap = group.reduce(
              (a, r) => a + (r.rates[k] ? 0 : r.counts[k] || 0),
              0,
            );
            missing += gap;
            const used = group.reduce(
              (a, r) => a + (r.counts[k] || 0) * (r.rates[k] || 0),
              0,
            );
            breakdown.push([
              currency,
              label,
              n,
              n - gap,
              gap ? badge(gap, "bad") : 0,
              amount(used),
            ]);
          }
          return `<div class="card metric"><span>${currency} · 已计价月额</span><b>${amount(group.reduce((s, r) => s + r.used, 0))}</b><small>${group.length} 个账号 · ${missing} 条未计价</small></div>`;
        })
        .join("") || '<div class="empty">暂无匹配的云账号</div>';
    $("#costRows").innerHTML = table(
      [
        "账号 / 平台",
        "项目 / 环境",
        "币种",
        "已计价月额",
        "月预算",
        "占用比例",
        "未计价类别",
        "操作",
      ],
      filtered.map((r, i) => {
        const pct = r.budget ? (r.used / r.budget) * 100 : 0;
        return [
          esc(r.name) + "<br><small>" + esc(clouds[r.cloud]) + "</small>",
          esc(r.project + " / " + r.environment),
          r.currency,
          amount(r.used),
          r.budget ? amount(r.budget) : "不限",
          r.budget
            ? `<progress max="100" value="${Math.min(100, pct)}" aria-label="已计价预算占用"></progress><br>${badge(pct.toFixed(1) + "%", pct >= 100 ? "bad" : "")}`
            : "—",
          r.missing.map((k) => cats[k]).join("、") || "—",
          btn("配置预算", "cost" + i),
        ];
      }),
    );
    filtered.forEach(
      (r, i) =>
        ($("#cost" + i).onclick = () =>
          limits(r, (result) => {
            if (hash !== location.hash) return;
            Object.assign(r, result);
            draw();
          })),
    );
    $("#breakdown").innerHTML = table(
      ["币种", "资源类别", "占用条数", "已计价", "未计价", "已计价月额"],
      breakdown,
      "当前没有占用额度的资源",
    );
  }
  provider.onchange = project.onchange = draw;
  draw();
}
