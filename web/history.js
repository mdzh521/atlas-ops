import { esc, date, table } from "./base.js";
const pct = (n) => (n == null ? "—" : Number(n.toFixed(2)) + "%");
function plot(data, rows, k, label) {
  const samples = rows.filter((r) => r[k] != null);
  if (!samples.length) return "";
  const total = samples.reduce((sum, r) => sum + r[k + "_count"], 0);
  const mean =
    samples.reduce((sum, r) => sum + r[k] * r[k + "_count"], 0) / total;
  const peak = Math.max(...samples.map((r) => r[k + "_peak"]));
  const slots = (data.end + 1 - data.start) / data.step,
    scale = 90 / Math.max(100, peak);
  const bars = samples
    .map((r) => {
      const high = r[k + "_peak"] * scale,
        avg = r[k] * scale;
      return `<g transform="translate(${r.bucket * 6},0)"><title>${date(data.start + r.bucket * data.step)} · 均值 ${pct(r[k])} · 峰值 ${pct(r[k + "_peak"])} · ${r[k + "_count"]} 次</title><rect width="5" y="${94 - high}" height="${high}" fill="var(--teal)" opacity=".5"/><rect width="5" y="${94 - avg}" height="${avg}" fill="var(--blue)"/><rect width="5" y="95" height="2" fill="var(--blue)"/></g>`;
    })
    .join("");
  return `<div class="historyPlot"><div class="between"><h3>${label}</h3><span>均值 <b>${pct(mean)}</b>　峰值 <b>${pct(peak)}</b>　${total} 次</span></div><svg viewBox="0 0 ${slots * 6} 100" role="img" aria-label="${label}均值与峰值"><path d="M0 4H${slots * 6} M0 49H${slots * 6} M0 94H${slots * 6}" stroke="var(--line)"/>${bars}</svg><div class="between"><small>${date(data.start)}</small><small>${date(data.end)}</small></div></div>`;
}
export function historyView(data, host) {
  const groups = Object.entries(data.groups);
  if (!groups.length)
    return '<div class="card empty">所选时间内没有指标样本。请检查采集配置，已清理的历史无法补录。</div>';
  const labels = host
    ? { cpu: "CPU", memory: "内存", disk: "根分区" }
    : { cpu: "CPU（每核 100%）", memory: "内存占容器限额" };
  return (
    `<div class="note">每 ${data.step / 3600} 小时汇总一次 · 蓝色为均值，绿色延伸部分为峰值。空白时段未采到数据。均值按实际样本数计算。</div>` +
    groups
      .map(
        ([name, rows]) =>
          `<section class="card stack"><div class="between"><h2>${esc(name)}</h2><small>最近采样 ${date(rows.at(-1).latest)}</small></div>${Object.entries(
            labels,
          )
            .map(([k, label]) => plot(data, rows, k, label))
            .join(
              "",
            )}<details class="snapshot"><summary>查看各时段数据 · ${rows.length} 段</summary>${table(
            [
              "时段起点",
              "样本",
              ...Object.values(labels).map((v) => v + " 均值 / 峰值"),
            ],
            rows
              .slice()
              .reverse()
              .map((r) => [
                date(data.start + r.bucket * data.step),
                r.samples,
                ...Object.keys(labels).map(
                  (k) => pct(r[k]) + " / " + pct(r[k + "_peak"]),
                ),
              ]),
          )}</details></section>`,
      )
      .join("")
  );
}
