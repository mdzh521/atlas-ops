import { $, esc, options, api } from "./base.js";
export const links = {
  security_groups: "shared",
  vpc_security_group_ids: "shared",
  security_group_ids: "shared",
  vpc_id: "network",
  network: "network",
  private_network: "network",
  vswitch_id: "network_subnet",
  vswitch_ids: "network_subnet",
  subnet_id: "network_subnet",
  subnets: "network_subnet",
  subnet_ids: "network_subnet",
  subnetwork: "network_subnet",
  cluster_name: "k8s",
  cluster_id: "k8s",
  load_balancer_arn: "lb",
  load_balancer_id: "lb",
  target: "lb_target",
  backend_service: "lb_backend",
};
function reference(key, { facts, spec }) {
  if (key === "cluster_name") return facts.name || spec.name;
  if (key === "load_balancer_arn" || key === "target")
    return facts.arn || facts.id;
  if (
    ["network", "private_network", "backend_service", "subnetwork"].includes(
      key,
    )
  )
    return facts.self_link || facts.id;
  return facts.id;
}
export function bindReferences(form, product) {
  const el = form.elements;
  const candidates = Object.keys(product.fields).filter((key) => links[key]);
  if (!candidates.length) return;
  const refNode = $("#params"),
    selected = el.product.value;
  const refresh = async () => {
    const assets = await api("cloud/assets");
    const rows = assets.flatMap((r) => {
      if (!r.spec.foundation) return [r];
      const children = [];
      for (const child of r.facts.related || []) {
        const [type, key] = child.address.split(".");
        const subnet = [
          "aws_subnet",
          "alicloud_vswitch",
          "google_compute_subnetwork",
        ].includes(type);
        if (
          !subnet &&
          !(
            key === "net_shared" &&
            ["aws_security_group", "alicloud_security_group"].includes(type)
          )
        )
          continue;
        const label = key.slice(4);
        const sub = r.spec.foundation.subnets.find((n) => n.name === label);
        children.push({
          spec: {
            ...r.spec,
            name:
              r.spec.name +
              " / " +
              label +
              (sub ? " · " + sub.cidr + " " + sub.zone : ""),
            product:
              r.spec.product.split(".")[0] +
              (subnet ? ".network_subnet" : ".shared"),
          },
          facts: { id: child.id },
        });
      }
      return [r, ...children];
    });
    if (!form.isConnected || el.product.value !== selected) return;
    for (const key of candidates) {
      const input =
        $('[name="' + key + '"]', refNode) ||
        $('#existingGroup [name="' + key + '"]', form);
      if (!input) continue;
      input.parentElement.querySelector(".refs")?.remove();
      const choices = rows.filter(
        (r) =>
          (r.spec.connection || "") === ($("#connection")?.value || "") &&
          r.spec.product === product.cloud + "." + links[key] &&
          r.spec.project === el.project.value &&
          r.spec.environment === el.environment.value &&
          (r.spec.region === el.region.value ||
            (product.cloud === "gcp" && links[key] === "network")) &&
          reference(key, r),
      );
      if (!choices.length) continue;
      const picker = document.createElement("select");
      picker.className = "refs";
      picker.setAttribute(
        "aria-label",
        product.fields[key].label + " 选择已纳管资源",
      );
      picker.innerHTML =
        '<option value="">引用已有资源…</option>' +
        options(
          Object.fromEntries(
            choices.map((r) => [
              reference(key, r),
              r.spec.name + " · " + reference(key, r),
            ]),
          ),
        );
      picker.onchange = () => {
        if (!picker.value) return;
        const values = input.value
          .split(",")
          .map((v) => v.trim())
          .filter(Boolean);
        input.value =
          product.fields[key].type === "list"
            ? [...new Set([...values, picker.value])].join(",")
            : picker.value;
        picker.value = "";
      };
      input.after(picker);
    }
  };
  for (const key of ["project", "environment", "region"])
    el[key].onchange = refresh;
  refresh();
}

const actionNames = {
  create: "新建",
  update: "变更",
  delete: "删除",
  "no-op": "无变更",
  read: "读取",
};
const printValue = (v) =>
  esc(typeof v === "object" && v !== null ? JSON.stringify(v) : (v ?? "—"));
export function planResult(job) {
  if (!job.result) return "";
  try {
    const data = JSON.parse(job.result);
    if (data.changes)
      return data.changes
        .map(
          (d) =>
            `<details><summary>${esc(d.actions.map((a) => actionNames[a] || a).join(" / "))} · ${esc(d.address)} · ${d.fields.length} 项字段</summary><p>${esc(d.fields.join(", "))}</p>${Object.entries(
              d.details || {},
            )
              .map(
                ([key, diff]) =>
                  `<p>${esc(key)}　${printValue(diff.from)} → ${printValue(diff.to)}</p>`,
              )
              .join("")}</details>`,
        )
        .join("");
    return esc(data.error || data.message || data.mode || job.result);
  } catch {
    return esc(job.result);
  }
}
