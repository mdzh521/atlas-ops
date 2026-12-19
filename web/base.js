export const $ = (q, r = document) => r.querySelector(q),
  all = (q, r = document) => [...r.querySelectorAll(q)];
export const esc = (v) =>
  String(v ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
export const pretty = (v) => esc(JSON.stringify(v, null, 2));
export const date = (t) =>
  new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
export const badge = (s, c = "") => `<span class="badge ${c}">${esc(s)}</span>`;
export const head = (title, sub = "", actions = "") =>
  `<div class="between"><div><h1>${esc(title)}</h1><p class="muted">${esc(sub)}</p></div><div class="row">${actions}</div></div>`;
export const btn = (label, id, c = "") =>
  `<button type="button" id="${id}" class="${c}">${esc(label)}</button>`;
export const table = (cols, rows, empty = "暂无记录") =>
  rows.length
    ? `<div class="table"><table><thead><tr>${cols.map((v) => `<th>${esc(v)}</th>`).join("")}</tr></thead><tbody>${rows.map((row) => `<tr>${row.map((v) => `<td>${v}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
    : `<div class="empty">${esc(empty)}</div>`;
export const options = (items, value) =>
  Object.entries(
    Array.isArray(items) ? Object.fromEntries(items.map((x) => [x, x])) : items,
  )
    .map(
      ([k, v]) =>
        `<option value="${esc(k)}" ${k === value ? "selected" : ""}>${esc(v)}</option>`,
    )
    .join("");
export const field = (key, label, val = "", type = "text", extra = "") =>
  `<label class="${type === "checkbox" ? "check" : ""}">${esc(label)}<input name="${esc(key)}" type="${type}" ${type === "checkbox" ? (val ? "checked" : "") : `value="${esc(val)}"`} ${extra}></label>`;
export const select = (key, label, items, val) =>
  `<label>${esc(label)}<select name="${key}">${options(items, val)}</select></label>`;
export function read(form) {
  return Object.fromEntries(
    all("input,select,textarea", form)
      .filter((x) => x.name && !x.disabled)
      .map((x) => [
        x.name,
        x.type === "checkbox"
          ? x.checked
          : x.type === "number"
            ? Number(x.value)
            : x.value.trim(),
      ]),
  );
}
let timer;
export function notify(msg) {
  const t = $("#toast");
  ($("#modal").open ? $("#modal") : document.body).append(t);
  t.hidden = false;
  t.textContent = msg;
  clearTimeout(timer);
  timer = setTimeout(() => (t.hidden = true), 4500);
}
export function hide() {
  document.body.append($("#toast"));
  $("#modal").close();
}
export function modal(title, html) {
  const d = $("#modal");
  document.body.append($("#toast"));
  d.innerHTML = `<div class="stack"><div class="between"><h2>${esc(title)}</h2>${btn("关闭", "close")}</div>${html}</div>`;
  $("#close").onclick = hide;
  if (!d.open) d.showModal();
}
export const page = (html) => ($("#page").innerHTML = html);
export async function api(path, body, method = body ? "POST" : "GET") {
  const r = await fetch("/api/" + path, {
    method,
    headers: { "Content-Type": "application/json", "X-Atlas": "1" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const v = await r.json().catch(() => ({ detail: "服务异常" }));
  if (!r.ok) {
    if (r.status === 401 && $("#page")) location.reload();
    throw new Error(v.detail || "请求失败");
  }
  return v;
}
export const clouds = { aws: "AWS", ali: "阿里云", gcp: "Google Cloud" };
export const cats = {
  network: "网络",
  server: "服务器",
  k8s: "Kubernetes",
  lb: "负载均衡",
  database: "数据库",
};
