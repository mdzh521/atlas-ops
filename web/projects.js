import {
  $,
  all,
  api,
  esc,
  head,
  field,
  btn,
  badge,
  table,
  page,
  modal,
  hide,
  notify,
  clouds,
} from "./base.js";

export const query = () =>
  new URLSearchParams(location.hash.split("?")[1] || "");
export function link(route, values) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(values)) if (v) q.set(k, v);
  return "#" + route + (q.size ? "?" + q : "");
}
export async function dataset(cat) {
  const data = await api("cloud/dashboard");
  data.clusters = {};
  data.machines = await api("operations/machines").catch(() => {
    data.machineError = true;
    return [];
  });
  if (cat.admin) {
    try {
      data.clusters = (await api("cluster/contexts")).clusters;
      data.projects = [
        ...new Set([
          ...data.projects,
          ...Object.values(data.clusters).map((x) => x.project),
        ]),
      ].sort();
    } catch {
      data.clusterError = true;
    }
  }
  return data;
}
export function collections(data) {
  const assigned = new Set(data.groups.flatMap((g) => g.projects));
  return [
    ...data.groups,
    {
      id: "none",
      name: "未分组",
      projects: data.projects.filter((x) => !assigned.has(x)),
    },
  ];
}
export function scope(data) {
  const q = query();
  const group = q.get("group") || "",
    project = q.get("project") || "",
    environment = q.get("environment") || "",
    cloud = q.get("cloud") || "";
  const groups = collections(data);
  const selected = groups.find((g) => g.id === group);
  if (group && !selected)
    throw Error("分组已移除或当前账号无可见项目，请重新选择项目分组。");
  const projects = selected?.projects || data.projects;
  const values = {
    group,
    project,
    environment,
    cloud,
    period: q.get("period") === "7d" ? "7d" : "",
  };
  const matches = (x, ignoreCloud = false) =>
    (!group ||
      (group === "none"
        ? !data.groups.some((g) => g.projects.includes(x.project))
        : projects.includes(x.project))) &&
    (!project || project === x.project) &&
    (!environment || environment === x.environment) &&
    (ignoreCloud === true ||
      !cloud ||
      cloud === (x.cloud || x.product?.split(".")[0]));
  const title = [selected?.name, project, environment, clouds[cloud]]
    .filter(Boolean)
    .join(" / ");
  return {
    matches,
    projects,
    groups,
    values,
    title,
    rows: data.items.filter(matches),
  };
}
export function scopedLink(route) {
  const q = query();
  return link(
    route,
    Object.fromEntries(
      ["group", "project", "environment", "cloud", "period", "state"].map(
        (k) => [k, q.get(k)],
      ),
    ),
  );
}
export async function drill() {
  if (!query().size) return { matches: () => true, bar: "", values: {} };
  const { matches, title, values } = scope(
    query().get("group")
      ? await api("cloud/dashboard")
      : { groups: [], projects: [], items: [] },
  );
  return {
    matches,
    values,
    bar: `<div class="between note"><a href="${link("home", values)}">← 仪表盘　${esc(title)}</a><a class="link" href="${esc(location.hash.split("?")[0])}">清除筛选</a></div>`,
  };
}
export async function projects(cat) {
  const data = await dataset(cat);
  const groups = collections(data);
  const edit = (g) => {
    modal(
      g ? "编辑项目分组" : "新建项目分组",
      `<form id="groupForm" class="stack">${field("name", "分组名称", g?.name, "text", "required maxlength=48 placeholder=例如：支付业务")}<div><h3>选择已有项目</h3><small>同一项目可以属于多个组。选择项目将覆盖其全部环境。</small></div><div class="projectChoices">${data.projects.map((p) => `<label class="check"><input type="checkbox" name="member" value="${esc(p)}" ${g?.projects.includes(p) ? "checked" : ""}>${esc(p)}</label>`).join("") || "暂无已有项目，可在下方预先登记。"}</div>${field("extra", "预先登记项目标识（可选）", "", "text", 'placeholder="多个标识用逗号分隔"')}<small>标识可用英文字母、数字、下划线和短横线，最多 64 位。分组不会授予项目权限或变更云资源。</small><div class="between">${g ? btn("删除分组", "removeGroup", "danger") : "<span></span>"}<button class="primary">保存分组</button></div></form>`,
    );
    const form = $("#groupForm");
    form.onsubmit = async (e) => {
      e.preventDefault();
      const f = new FormData(form);
      const projects = [
        ...new Set([
          ...f.getAll("member"),
          ...f
            .get("extra")
            .split(/[\s,，]+/)
            .filter(Boolean),
        ]),
      ];
      if (!projects.length) return notify("请选择或登记至少一个项目");
      if (projects.some((x) => !/^[a-zA-Z0-9_-]{1,64}$/.test(x)))
        return notify("项目标识格式无效");
      await api(
        "cloud/project-groups" + (g ? "/" + g.id : ""),
        { name: f.get("name").trim(), projects, revision: g?.revision || 0 },
        g ? "PUT" : "POST",
      );
      hide();
      await refresh();
      notify("分组已保存");
    };
    if (g)
      $("#removeGroup").onclick = async () => {
        if (
          !confirm("仅删除分组「" + g.name + "」？项目、资源和授权均会保留。")
        )
          return;
        await api(
          "cloud/project-groups/" + g.id + "?revision=" + g.revision,
          undefined,
          "DELETE",
        );
        hide();
        await refresh();
        notify("分组已删除");
      };
  };
  const refresh = () => projects(cat);
  page(
    head(
      "项目分组",
      "按业务组织跨云项目。成员只能看到已获授权的资源。",
      cat.admin ? btn("＋ 新建分组", "newGroup", "primary") : "",
    ) +
      `<div class="row"><input type="search" id="projectSearch" aria-label="查找项目或分组" placeholder="查找项目或分组"><small>${data.projects.length} 个项目 · ${data.groups.length} 个自定义分组</small></div><div id="collections" class="stack"></div>`,
  );
  const draw = () => {
    const term = $("#projectSearch").value.trim().toLowerCase();
    $("#collections").innerHTML =
      groups
        .map((g) => {
          const names = g.projects.filter(
            (p) =>
              g.name.toLowerCase().includes(term) ||
              p.toLowerCase().includes(term),
          );
          if (!names.length && (term || data.projects.length)) return "";
          return `<section class="card stack"><div class="between"><h2>${esc(g.name)}　${badge(names.length + " 个项目")}</h2><div class="row">${cat.admin && g.id !== "none" ? `<button data-edit="${g.id}">编辑</button>` : ""}<a class="link" href="${link("home", { group: g.id })}">分组仪表盘 →</a></div></div>${table(
            ["项目", "环境", "平台", "云资源", "机器", "资源告警", "操作"],
            names.map((p) => {
              const rows = data.items.filter((x) => x.project === p);
              const hosts = data.machines.filter((x) => x.project === p);
              const targets = [
                ...rows,
                ...hosts,
                ...Object.values(data.clusters).filter((x) => x.project === p),
              ];
              const issues = rows.reduce((n, x) => n + x.issues.length, 0);
              return [
                `<a class="link" href="${link("home", { group: g.id, project: p })}">${esc(p)}</a>`,
                esc(
                  [...new Set(targets.map((x) => x.environment))].join(" · ") ||
                    "—",
                ),
                [
                  ...new Set(
                    targets.map((x) =>
                      x.cloud === "local"
                        ? "自建 / 本地"
                        : esc(clouds[x.cloud] || x.cloud),
                    ),
                  ),
                ].join(" · ") || "—",
                rows.length,
                data.machineError
                  ? "—"
                  : `<a href="${link("machines", { project: p })}">${hosts.length}</a>`,
                badge(issues, issues ? "bad" : ""),
                `<a class="link" href="${link("inventory", { project: p })}">资源</a>　<a class="link" href="${link("new", { project: p })}">创建</a>`,
              ];
            }),
            "创建分组或登记资源后，项目将在这里出现。",
          )}</section>`;
        })
        .join("") || '<div class="empty">没有匹配的项目或分组</div>';
    for (const b of all("[data-edit]"))
      b.onclick = () => edit(groups.find((g) => g.id === b.dataset.edit));
  };
  if (cat.admin) $("#newGroup").onclick = () => edit();
  $("#projectSearch").oninput = draw;
  draw();
}
