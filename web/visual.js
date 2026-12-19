const paths = {
  messages: "M3 4h18v13H9l-5 4v-4H3zM7 9h10M7 13h6",
  cmdb: "M9 2h6v5H9zM2 17h6v5H2zM16 17h6v5h-6zM12 7v5M5 17v-5h14v5",
  license: "M12 2 21 6v6q-1 7-9 10-8-3-9-10V6zM8 12l3 3 5-6",
  changes: "M5 3h14v18H5zM8 9h8M8 14l3 3 5-5",
  runs: "M3 3h7v6H3z M14 15h7v6h-7zM6 9v9h8M14 3l6 3-6 3z",
  billing: "M5 2h14v20l-4-2-3 2-3-2-4 2zM8 7h8M8 12h8M8 16h4",
  tickets: "M5 4h14v17H5zM9 2h6v4H9zM8 11h8M8 16h5",
  costs: "M3 20V4M3 20h18M8 16v-5M13 16V5M18 16V9",
  home: "M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z",
  projects: "M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z M2 10h20",
  new: "M3 6q0-3 3-3h12q3 0 3 3v12q0 3-3 3H6q-3 0-3-3z M12 7v10M7 12h10",
  inventory: "m12 2 10 5-10 5L2 7z M2 12l10 5 10-5M2 17l10 5 10-5",
  machines: "M3 3h18v7H3zM3 14h18v7H3zM6 6.5h1m-1 11h1M14 6.5h4m-4 11h4",
  observe: "M2 12h5l3-8 4 16 3-8h5M4 7V4h2m14 13v3h-2",
  monitor: "M18 9a6 6 0 0 0-12 0q0 5-3 8h18q-3-3-3-8M10 20q2 3 4 0M12 2v1",
  logs: "M4 3h11l5 5v13H4zM14 3v6h6M8 12h8M8 16h6",
  ipam: "M9 2h6v6H9zM2 16h6v6H2zM16 16h6v6h-6zM12 8v4M5 16v-4h14v4",
  cluster: "M12 2 21 7v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5",
  accounts: "M6 19h12a4.5 4.5 0 0 0 .4-9A7 7 0 0 0 5 8a5.6 5.6 0 0 0 1 11z",
  access: "M12 2 3 6v6q0 6 9 10 9-4 9-10V6z M8 12l3 3 5-6",
  audit: "M8 5H4v17h16V5h-4M8 3h8v5H8zM8 14l3 3 5-6",
  search: "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6",
  fold: "M3 5h18M3 12h11M3 19h18M21 9l-3 3 3 3",
  moon: "M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12Z",
  sun: "M17 12a5 5 0 1 0-10 0 5 5 0 1 0 10 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
  exit: "M11 4H4v16h7m-1-8h11m-4-4 4 4-4 4",
  arrow: "M5 12h14m-6-6 6 6-6 6",
  diag: "M5 19 19 5M7 5h12v12",
  close: "M6 6l12 12M18 6 6 18",
  compass: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M16 8l-2 6-6 2 2-6z",
  plan: "M4 4h16v16H4zM8 9h8m-8 5h5",
};
export function icon(id) {
  return `<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true"><path d="${paths[id] || paths.compass}"/></svg>`;
}
export const logo = `<a class="logo" href="#home" aria-label="Atlas Ops 首页"><svg viewBox="0 0 44 42" aria-hidden="true"><path fill="#25e4d6" d="M1 37 21 3l6 10L13 37Z"/><path fill="#479aff" d="m26 15 16 22H30l-9-13z"/><path fill="#d0f5ff" d="m21 29 5 8H16z"/></svg><span>Atlas <em>Ops</em></span></a>`;

// A family of elevation contours, with the cloud nodes positioned on the ridgelines.
export function landscape(id) {
  const ridge = (x, t) => {
    const peak = (c, w, h) => h * Math.exp(-(((x - c) / w) ** 2));
    return (
      237 +
      t * 102 -
      (1 - t * 0.58) *
        (peak(367 - t * 126, 81, 171) +
          peak(119 + t * 42, 64, 72) +
          peak(608 - t * 41, 85, 110) +
          peak(254 + t * 10, 49, 42)) +
      Math.sin(x / 27 + t * 9) * 9 +
      Math.sin(x / 12 + t * 7) * 3
    );
  };
  const line = (t) =>
    Array.from({ length: 151 }, (_, j) => {
      const x = j * 5 - 25;
      return (j ? "L" : "M") + x + " " + ridge(x, t).toFixed(1);
    }).join("");
  const lights = [
    [119, 0],
    [367, 0],
    [608, 0],
    [271, 0.38],
    [493, 0.57],
  ];
  return `<svg class="landscape" aria-hidden="true" viewBox="0 0 700 340" fill="none">
 <defs><linearGradient id="${id}sky" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#41dfff" stop-opacity=".35"/><stop offset="1" stop-color="#1262f0" stop-opacity="0"/></linearGradient>
 <linearGradient id="${id}wave"><stop stop-color="#3384ff" stop-opacity=".1"/><stop offset=".48" stop-color="#62e6ff"/><stop offset="1" stop-color="#157df5"/></linearGradient>
 <pattern id="${id}dots" width="22" height="22" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r="1" fill="#b7edff" opacity=".3"/></pattern></defs>
 <path fill="url(#${id}dots)" d="M0 0h700v340H0z"/>
 <circle cx="440" cy="85" r="66" fill="url(#${id}sky)" opacity=".8"/>
 <circle cx="440" cy="85" r="77" stroke="#80d9ff" stroke-opacity=".27" stroke-dasharray="1 5"/>
 <path d="${line(0)}V350H-30Z" fill="url(#${id}sky)"/>
 <g stroke="url(#${id}wave)">${Array.from({ length: 36 }, (_, i) => `<path d="${line(i / 35)}" stroke-width="${i % 6 ? 0.85 : 1.45}" opacity="${0.93 - i * 0.021}"/>`).join("")}</g>
 <path d="${lights.map(([x, t], i) => (i ? "L" : "M") + x + " " + ridge(x, t)).join("")}" stroke="#b5ffff" stroke-dasharray="3 6" opacity=".62"/>
 ${lights.map(([x, t]) => `<g transform="translate(${x} ${ridge(x, t)})"><path d="M0 0v-42" stroke="#a4f9ff"/><circle r="8" cy="-42" fill="#44ffec" opacity=".19"/><circle cy="-42" r="3.2" fill="#c0ffff"/><ellipse rx="12" ry="5" stroke="#a5f7ff"/><ellipse rx="21" ry="8" stroke="#8ef4fa" opacity=".4"/><circle r="3" fill="#8affed"/></g>`).join("")}</svg>`;
}
