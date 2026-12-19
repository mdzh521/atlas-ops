import { JSDOM } from "jsdom";
import { readFileSync } from "node:fs";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import assert from "node:assert/strict";
import { setTimeout as sleep } from "node:timers/promises";
const { graph } = await import("../web/cmdb.js");
{
  const spec = {
    project: "edge",
    environment: "dev",
    region: "us-east-1",
    connection: "one",
  };
  const vpc = {
    id: "vpc",
    spec: { ...spec, product: "aws.network", name: "net" },
    facts: {
      id: "vpc-1",
      related: [{ address: "aws_subnet.net_private", id: "subnet-1" }],
    },
  };
  const host = {
    id: "host",
    spec: { ...spec, product: "aws.server", name: "db" },
    facts: { id: "i-1", vpc_id: "vpc-1", subnet_id: "subnet-1" },
  };
  const isolated = {
    ...host,
    id: "other",
    spec: { ...host.spec, connection: "two" },
  };
  const map = graph(
    [vpc, host, isolated],
    [{ ...spec, name: "agent", asset: "host", id: "machine" }],
    {},
  );
  assert.deepEqual([...map.get("host").up.keys()], ["vpc", "vpc:0"]);
  assert.equal(map.get("other").up.size, 0);
  assert.ok(map.get("host").down.has("m:machine"));
}
const dom = new JSDOM(readFileSync("web/index.html", "utf8"), {
  url: "http://testserver/",
});
const { window } = dom;
Object.defineProperty(window, "isSecureContext", { value: true });
Object.assign(globalThis, {
  window,
  document: window.document,
  location: window.location,
  FormData: window.FormData,
  confirm: () => true,
});
window.HTMLDialogElement.prototype.showModal = function () {
  this.open = true;
};
window.HTMLDialogElement.prototype.close = function () {
  this.open = false;
};
const server = spawn(".runtime/bin/python", ["-m", "tests.transport"], {
  stdio: ["pipe", "pipe", "inherit"],
});
const queue = [];
createInterface({ input: server.stdout }).on("line", (s) =>
  queue.shift()(JSON.parse(s)),
);
globalThis.fetch = async (path, init = {}) => {
  const r = await new Promise((resolve) => {
    queue.push(resolve);
    server.stdin.write(JSON.stringify({ path, method: "GET", ...init }) + "\n");
  });
  return new Response(r.body, { status: r.status });
};
const $ = (q) => document.querySelector(q);
async function until(fn) {
  for (let i = 0; i < 200; i++) {
    if (fn()) return;
    await sleep(25);
  }
  throw Error("timeout " + document.body.textContent.slice(-500));
}
const enter = (q, value) => {
  const el = $(q);
  assert.ok(el, q);
  el.value = value;
  el.dispatchEvent(new window.Event("change", { bubbles: true }));
};
const submit = async (q) =>
  $(q).onsubmit({ target: $(q), preventDefault() {} });
try {
  assert.equal(
    (await fetch("/api/iam/login", { method: "POST", body: "{}" })).status,
    403,
  );
  await import("../web/app.js");
  await until(() => $("form"));
  enter("[name=name]", "admin");
  enter("[name=password]", "test-123456789");
  await submit("form");
  assert.ok($(".metrics"));
  assert.equal($("nav [aria-current=page]").hash, "#home");
  assert.ok($(".horizon .landscape"));
  assert.equal(document.querySelectorAll(".metricIcon").length, 4);
  $("#theme").click();
  assert.equal(document.documentElement.dataset.theme, "night");
  assert.equal(window.localStorage.getItem("atlas.ui.theme"), "night");
  $("#theme").click();
  $("#menu").click();
  assert.ok(document.documentElement.classList.contains("folded"));
  $("#menu").click();
  document.dispatchEvent(
    new window.KeyboardEvent("keydown", { key: "k", metaKey: true }),
  );
  assert.ok($("#finder"));
  $("#jump").value = "k8s";
  $("#jump").dispatchEvent(new window.Event("input"));
  await until(() => $(".hit[href='#cluster/local']"));
  assert.equal($(".hit.selected").hash, "#cluster");
  $("#jump").dispatchEvent(
    new window.KeyboardEvent("keydown", { key: "ArrowDown" }),
  );
  assert.equal($(".hit.selected").hash, "#cluster/local");
  $("#close").click();
  location.hash = "new/server";
  await until(() => $(".appbox"));
  enter("[name=cloud]", "ali");
  assert.equal($("[name=product]").value, "ali.server");
  enter("[name=cloud]", "aws");
  enter("#basis [name=mode]", "import");
  assert.ok($("[name=external]"));
  enter("#basis [name=mode]", "create");
  enter("[name=name]", "web-prod");
  enter("[name=subnet_id]", "subnet-demo");
  enter("[name=ami]", "ami-demo");
  enter("#networkMode select", "existing");
  enter("[name=vpc_security_group_ids]", "sg-demo");
  $(".appbox input").click();
  assert.equal($("fieldset").disabled, false);
  assert.ok($("#editor").reportValidity());
  await $("#preview").onclick();
  assert.match($("dialog").textContent, /valkey-server/);
  $("#close").click();
  enter("#networkMode select", "new");
  enter(".appbox [name=port]", "16379");
  enter("[name=defaultSource]", "10.9.0.0/16");
  $("#autoRules").click();
  $("#ssh").click();
  enter("#custom [name=source]", "10.9.0.20/32");
  assert.ok($("#editor").reportValidity());
  await $("#review").onclick();
  assert.match($("#modal").textContent, /16379/);
  assert.match($("#modal").textContent, /10\.9\.0\.20\/32/);
  $("#close").click();
  await $("#preview").onclick();
  assert.match($("#modal").textContent, /aws_security_group/);
  assert.match($("#modal").textContent, /0\.0\.0\.0:16379:6379/);
  $("#close").click();
  await submit("#editor");
  await until(() => $("#modify"));
  assert.match($("#page").textContent, /仅预览/);
  assert.match($("#page").textContent, /TCP 16379/);
  await $("#modify").onclick();
  assert.equal($("[name=name]").value, "web-prod");
  assert.equal($("#profiles input").value, "10.9.0.0/16");
  assert.equal($("#custom [name=source]").value, "10.9.0.20/32");
  location.hash = "inventory";
  await until(() => $("#results"));
  assert.ok($("#results").textContent.includes("web-prod"));
  location.hash = "ipam";
  await until(() => $("#newPool"));
  $("#newPool").click();
  enter("#ipamForm [name=name]", "demo-pool");
  enter("#ipamForm [name=cidr]", "10.42.0.0/15");
  await submit("#ipamForm");
  $("#reserve0").click();
  enter("#ipamForm [name=label]", "network-lab");
  await submit("#ipamForm");
  assert.match($("#poolData").textContent, /10.42.0.0\/16/);
  $("#extend0-0").click();
  await submit("#ipamForm");
  await $("#poolUsage0").onclick();
  assert.match($("#modal").textContent, /暂无可见记录/);
  $("#close").click();
  location.hash = "new/network";
  await until(() => $("#basis"));
  enter("#basis [name=name]", "base-lab");
  await $("#loadLease").onclick();
  enter("[name=lease]", $("[name=lease]").options[1].value);
  assert.equal($("#params [name=cidr_block]").value, "10.42.0.0/16");
  assert.ok($("#params [name=cidr_block]").readOnly);
  assert.equal($(".netrow [name=cidr]").value, "10.42.0.0/24");
  $("#zonePreset").click();
  assert.equal(document.querySelectorAll(".netrow").length, 4);
  assert.equal($(".netrow [name=cidr]").value, "10.42.0.0/24");
  $("#netEndpoints [name=ssm]").click();
  enter("#prices [name=natPrice]", "15");
  $("#prices [name=natPrice]").dispatchEvent(
    new window.Event("input", { bubbles: true }),
  );
  assert.match($("#costTotal").textContent, /月度小计 30.00/);
  $("#addRoute").click();
  enter("#routeRows [name=subnet]", "app-a");
  enter("#routeRows [name=destination]", "10.80.0.0/16");
  enter("#routeRows [name=next_hop]", "vpc-12345678");
  enter("[name=aclSubs]", "app-a");
  $("#addAcl").click();
  enter("#aclList [name=cidr]", "10.80.0.0/16");
  await $("#review").onclick();
  assert.match($("#modal").textContent, /aws_network_acl_rule.net_in100/);
  assert.match(
    $("#modal").textContent,
    /aws_vpc_peering_connection.net_vpc-12345678/,
  );
  assert.match($("#modal").textContent, /IPAM/);
  assert.match($("#modal").textContent, /预留将绑定/);
  assert.match($("#modal .paths").textContent, /vpc-12345678/);
  assert.match($("#modal").textContent, /aws_vpc_endpoint.net_s3/);
  assert.match($("#modal").textContent, /aws_vpc_endpoint.net_ssm/);
  assert.match($("#modal").textContent, /aws_nat_gateway.net_ap-southeast-1b/);
  $("#close").click();
  enter("#basis [name=cloud]", "ali");
  await $("#preview").onclick();
  assert.match($("#modal").textContent, /alicloud_snat_entry/);
  $("#close").click();
  enter("#basis [name=cloud]", "gcp");
  await $("#preview").onclick();
  assert.match($("#modal").textContent, /google_compute_router_nat/);
  $("#close").click();
  enter("#basis [name=cloud]", "aws");
  $("#isolatedPreset").click();
  await $("#preview").onclick();
  assert.doesNotMatch($("#modal").textContent, /aws_nat_gateway/);
  $("#close").click();
  enter("[name=mode]", "import");
  enter("[name=external]", "vpc-test");
  enter("[name=name]", "network-lab");
  enter("[name=cidr_block]", "10.10.0.0/16");
  await submit("#editor");
  await until(() => $("#modify"));
  assert.match($("#page").textContent, /未连接云端/);
  location.hash = "access";
  await until(() => $("#add"));
  $("#add").click();
  enter("#account [name=name]", "tester");
  enter("#account [name=password]", "test-123456789");
  enter("#account [name=teams]", "platform");
  await submit("#account");
  $("#grant").click();
  enter("#binding [name=role]", "operator");
  enter("#binding [name=subject]", "@platform");
  $("#verbs input").click();
  await submit("#binding");
  assert.ok($("#page").textContent.includes("@platform"));
  location.hash = "cluster";
  await until(() => $(".kSummary"));
  assert.ok($("[data-issue]"));
  $(".kResources [data-kind=Deployment]").click();
  await until(() => $("#ops0"));
  await until(() => $("#namespaceTabs button"));
  assert.equal($("#kindCount").textContent, "1 / 1");
  await $("#showSnapshots").onclick();
  assert.match($("#snapshotRows").textContent, /api/);
  $("#close").click();
  $("#workloadStats [data-filter=paused]").click();
  assert.equal($("#kindCount").textContent, "0 / 1");
  $("#workloadStats [data-filter=all]").click();
  const apiFetch = globalThis.fetch;
  globalThis.fetch = async (path, init) => {
    const response = await apiFetch(path, init);
    if (!path.endsWith("/Deployment")) return response;
    const rows = await response.json();
    return new Response(
      JSON.stringify(
        rows.map((row) => ({
          ...row,
          replicas: 0,
          status: "0 / 0",
          attention: false,
        })),
      ),
    );
  };
  await $("#reload").onclick();
  assert.equal($("#workloadStats [data-filter=paused] b").textContent, "1");
  assert.match($("#items").textContent, /已缩至零/);
  globalThis.fetch = apiFetch;
  await $("#namespaceTabs button").onclick();
  assert.equal($("#ns").value, "api");
  $("#importCluster").click();
  enter(
    "#kubeText",
    JSON.stringify({
      apiVersion: "v1",
      kind: "Config",
      clusters: [
        { name: "docker", cluster: { server: "https://127.0.0.1:6443" } },
      ],
      contexts: [
        {
          name: "desktop",
          context: { cluster: "docker", user: "sample", namespace: "team" },
        },
      ],
      users: [{ name: "sample", user: { token: "example" } }],
    }),
  );
  const sampleConfig = $("#kubeText").value;
  await $("#inspectKube").onclick();
  assert.ok($("#saveCluster").disabled);
  $("#restartImport").click();
  assert.equal($("#kubeText").value, "");
  Object.defineProperty($("#kubeFile"), "files", {
    value: [{ size: sampleConfig.length, text: async () => sampleConfig }],
  });
  await $("#inspectKube").onclick();
  assert.equal($("#clusterImport [name=namespace]").value, "team");
  $("#desktop").click();
  assert.match($("#targetServer").textContent, /kubernetes.docker.internal/);
  enter("#clusterImport [name=project]", "project1");
  await $("#testCluster").onclick();
  assert.match($("#importMessage").textContent, /v1.34.1/);
  assert.ok(!$("#saveCluster").disabled);
  await submit("#clusterImport");
  assert.equal($("#context").value, "desktop");
  assert.equal($("#ns").value, "team");
  await $("#removeCluster").onclick();
  assert.equal($("#context").value, "local");
  $("#Panorama").click();
  await until(() => $("#mapGrid"));
  assert.equal(document.querySelectorAll(".mapObject").length, 6);
  $("#issuesOnly").click();
  assert.equal(document.querySelectorAll(".mapObject").length, 4);
  $('.mapObject[data-section="3"]').click();
  await until(() => $("#logs0"));
  assert.equal($("#query").value, "api");
  $("#backMap").click();
  await until(() => $("#mapGrid"));
  const normalFetch = globalThis.fetch;
  globalThis.fetch = async (path, init) =>
    path.endsWith("/Ingress")
      ? new Response(JSON.stringify({ detail: "无权查看" }), { status: 403 })
      : normalFetch(path, init);
  $("#mapRefresh").click();
  await until(() => $("#mapGrid"));
  assert.match($("#mapGrid").textContent, /无权查看/);
  assert.equal(document.querySelectorAll(".mapObject").length, 5);
  globalThis.fetch = normalFetch;
  $("#Deployment").click();
  await until(() => $("#ops0"));
  $("#wizard").click();
  enter("#workload [name=name]", "demo");
  enter("#workload [name=image]", "nginx:1.28");
  await submit("#workload");
  assert.equal(JSON.parse($("#yaml").value).metadata.name, "demo");
  await $("#dry").onclick();
  $("#close").click();
  await $("#related0").onclick();
  assert.ok($("#modal #relatedPod0"));
  await $("#relatedPod0").onclick();
  assert.equal($("#output").textContent, "ready");
  $("#close").click();
  $("#ops0").click();
  await $("#scale").onclick();
  $("#Pod").click();
  await until(() => $("#logs0"));
  await $("#logs0").onclick();
  assert.equal($("#output").textContent, "ready");
  $("#close").click();
  await $("#logs0").onclick();
  await $("#captureLog").onclick({ currentTarget: $("#captureLog") });
  $("#close").click();
  location.hash = "audit";
  await until(() => $("#records"));
  assert.match($("#records").textContent, /cluster.scale/);
  location.hash = "accounts";
  await until(() => $("#connect"));
  $("#connect").click();
  enter("#register [name=cloud]", "gcp");
  assert.ok($("#register textarea[name=secret]"));
  assert.equal($("#register [name=region]").value, "asia-southeast1");
  enter("#register [name=cloud]", "aws");
  enter("#register [name=name]", "ui-lab");
  enter("#register [name=access]", "SYNTHETIC");
  enter("#register [name=secret]", "synthetic-secret");
  await submit("#register");
  await $("#enable0").onclick();
  await $("#limits0").onclick();
  enter("#limits [name=cap_server]", "3");
  enter("#limits [name=rate_server]", "34.56");
  enter("#limits [name=rate_network]", "10");
  enter("#limits [name=budget]", "100");
  await submit("#limits");
  assert.equal($("#limits [name=cap_server]").value, "3");
  assert.equal($("#limits [name=rate_server]").value, "34.56");
  $("#close").click();
  location.hash = "costs";
  await until(() => $("#costSummary"));
  assert.match($("#costRows").textContent, /100\.00/);
  await $("#cost0").onclick();
  assert.equal($("#limits [name=rate_server]").value, "34.56");
  enter("#limits [name=budget]", "105.50");
  await submit("#limits");
  assert.match($("#costRows").textContent, /105\.50/);
  $("#close").click();
  location.hash = "billing";
  await until(() => $("#billForm"));
  enter("#billForm [name=month]", "2026-12");
  const csv = new TextEncoder().encode(
    "month,currency,service,cost\n2026-12,USD,<compute>,15.50\n2026-12,USD,credits,-1.10",
  );
  Object.defineProperty($("#billFile"), "files", {
    value: [{ size: csv.length, arrayBuffer: async () => csv.buffer }],
  });
  await submit("#billForm");
  assert.match($("#billPreview").textContent, /14\.40/);
  assert.ok(!$("#billPreview compute"));
  await $("#confirmBill").onclick();
  assert.match($("#page").textContent, /14\.40/);
  location.hash = "changes";
  await until(() => $("#reloadChanges"));
  location.hash = "agents";
  await until(() => $("#registerAgent"));
  $("#registerAgent").click();
  enter("#agentForm [name=name]", "worker-a");
  enter("#agentForm [name=vpc]", "vpc-lab");
  await submit("#agentForm");
  assert.match($("#modal").textContent, /ATLAS_AGENT_ID/);
  const token = document.querySelectorAll("#modal code")[1].textContent;
  const beat = await fetch("/api/cloud/agent/claim", {
    method: "POST",
    headers: {
      "X-Atlas": "1",
      "X-Worker-Token": token,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ protocol: 2, busy: true }),
  });
  assert.equal(beat.status, 200);
  $("#close").click();
  assert.match($("#page").textContent, /worker-a/);
  location.hash = "new/server";
  await until(() => $("[name=deployAgent]"));
  enter("#connection", $("#connection").options[1].value);
  assert.match($("[name=deployAgent]").textContent, /vpc-lab/);
  assert.match($("[name=deployAgent]").textContent, /自动调度/);
  location.hash = "access";
  await until(() => $("#grant"));
  $("#grant").click();
  assert.match($("#binding [name=connection]").textContent, /ui-lab/);
  $("#close").click();
  location.hash = "discover";
  await until(() => $("#scan"));
  enter("#page [name=product]", "aws.network");
  await $("#scan").onclick({ target: $("#scan") });
  await until(() => $("[data-pick]"));
  const listHash = location.hash;
  await $("[data-topology]").onclick();
  await until(() => $("#adoptVpc"));
  $("[data-path]").click();
  assert.match($("#routeList").textContent, /nat-test/);
  $("#adoptVpc").click();
  assert.equal($("#details [name=cidr_block]").value, "10.21.0.0/16");
  $("#close").click();
  $("[data-sub]").click();
  $("#adoptSubs").click();
  assert.equal($("#details [name=vpc_id]").value, "vpc-alpha");
  assert.ok($("#details [name=map_public_ip_on_launch]").checked);
  $("#close").click();
  location.hash = listHash;
  await until(() => $("[data-pick]"));
  $("[data-pick='0']").click();
  $("[data-pick='1']").click();
  $("#prepare").click();
  for (const cidr of ["10.21.0.0/16", "10.22.0.0/16"]) {
    enter("#details [name=cidr_block]", cidr);
    await submit("#adopt");
  }
  await $("#send").onclick({ target: $("#send") });
  assert.ok($("#result0 a") && $("#result1 a"), $("#modal").textContent);
  assert.equal(document.querySelectorAll("#matches a").length, 2);
  $("#close").click();
  const account = (await (await fetch("/api/cloud/connections")).json())
    .items[0];
  const post = async (path, body, agent = false) => {
    const response = await fetch("/api/cloud/" + path, {
      method: "POST",
      headers: {
        "X-Atlas": "1",
        "Content-Type": "application/json",
        ...(agent ? { "X-Worker-Token": token } : {}),
      },
      body: JSON.stringify(body),
    });
    const result = await response.json();
    assert.equal(response.status, 200, JSON.stringify(result));
    return result;
  };
  const imported = await post("assets", {
    connection: account.id,
    project: account.project,
    environment: account.environment,
    region: account.region,
    product: "aws.server",
    name: "existing-host",
    external: "i-existing",
    params: {
      ami: "ami-demo",
      subnet_id: "subnet-demo",
      vpc_security_group_ids: "sg-demo",
    },
  });
  location.hash = "runs";
  await until(() => $("#runForm"));
  enter("#runForm [name=name]", "每日核对");
  enter("#runForm [name=asset]", imported.id);
  $("#appendStep").click();
  assert.match($("#sequence").textContent, /existing-host/);
  const candidates = [...$("#runForm [name=asset]").options].filter(
    (x) => x.value !== imported.id,
  );
  if (candidates.length) {
    enter("#runForm [name=asset]", candidates[0].value);
    $("#appendStep").click();
    $("#up1").click();
    assert.match($("#node1").textContent, /existing-host/);
    enter("#runForm [name=route0]", imported.id);
    $("#down0").click();
    assert.match($("#node1").textContent, /existing-host/);
    $("#drop0").click();
  }
  await $("#reloadHistory").onclick();
  assert.match($("#sequence").textContent, /existing-host/);
  await $("#saveFlow").onclick();
  $("#drop0").click();
  assert.ok($("#submitRun").disabled);
  $("#templates").click();
  $("#loadFlow0").click();
  assert.match($("#sequence").textContent, /existing-host/);
  await submit("#runForm");
  assert.ok($("#stopRun0"));
  await $("#stopRun0").onclick();
  assert.match($("#page").textContent, /已停止/);
  location.hash = "cmdb/" + imported.id;
  await until(() => $(".mapFocus"));
  assert.match($(".mapFocus").textContent, /existing-host/);
  assert.equal($(".mapFocus a").hash, "#inventory/" + imported.id);
  location.hash = "inventory/" + imported.id;
  await until(() => $("#installHost"));
  await $("#installHost").onclick();
  $("#hostInstall input[value=Nginx]").click();
  await submit("#hostInstall");
  await $("#approveHost").onclick();
  const task = await post("agent/claim", { protocol: 2 }, true);
  assert.ok(task.reserved && task.standalone);
  const { asset, lease, address } = task;
  await post("agent/start", { asset, lease, address }, true);
  await post("agent/report", { asset, lease, result: "healthy" }, true);
  await $("#reload").onclick();
  assert.match($("#installHost").textContent, /切换 Nginx/);
  assert.match($("#page").textContent, /健康检查通过/);
  location.hash = "monitor";
  await until(() => $("#refreshChecks"));
  await $("#workerStatus").onclick();
  assert.match($("#modal").textContent, /主备状态/);
  $("#close").click();
  const probe = await post(
    "agent/claim",
    { protocol: 2, health: true, samples: true },
    true,
  );
  assert.deepEqual(probe.apps, ["Nginx"]);
  await post(
    "agent/health",
    {
      asset,
      lease: probe.lease,
      result: { Nginx: "unhealthy" },
      samples: {
        Nginx: {
          at: Math.floor(Date.now() / 1000),
          cpu: 12.7,
          memory: 32,
          lines: ["<test>"],
        },
      },
    },
    true,
  );
  await $("#refreshChecks").onclick();
  assert.match($("#page").textContent, /Nginx · unhealthy/);
  assert.match($("#page").textContent, /待处理告警 · 1/);
  await $('[data-history="' + asset + '/health"]').onclick();
  assert.match($("#probeHistory").textContent, /Nginx · unhealthy/);
  $("#close").click();
  location.hash = "runs";
  await until(() => $("#scheduleFlow"));
  enter("#runForm [name=name]", "夜间混合巡检");
  for (const v of [asset, asset + "/health"]) {
    enter("#runForm [name=asset]", v);
    $("#appendStep").click();
  }
  assert.match($("#node1").textContent, /中间件健康/);
  enter("#runForm [name=route0]", asset + "/health");
  $("#scheduleFlow").click();
  enter("#planRun [name=minutes]", "360");
  await submit("#planRun");
  assert.match($("#scheduled").textContent, /夜间混合巡检/);
  assert.match($("#scheduled").textContent, /每 6 小时/);
  assert.match($("#scheduled").textContent, /异常 → 2/);
  $("#editPlan0").click();
  enter("#planRun [name=minutes]", "1440");
  await submit("#planRun");
  assert.match($("#scheduled").textContent, /每 24 小时/);
  await $("#pausePlan0").onclick();
  assert.match($("#scheduled").textContent, /已暂停/);
  await $("#resumePlan0").onclick();
  assert.ok($("#pausePlan0"));
  await $("#removePlan0").onclick();
  assert.ok(!$("#removePlan0"));
  globalThis.fetch = async (path, init) => {
    if (!path.endsWith("/cluster/observe/local")) return apiFetch(path, init);
    const nodes = [{ name: "worker", cpu: "500000000n", memory: "1048576Ki" }];
    return Response.json({
      nodes,
      services: [],
      source: "kubelet",
      probe: { calls: 1 },
      podCount: 1,
      pods: [{ name: "otel", namespace: "monitor", cpu: 2, memory: 20 }],
      history: [0, 60].map((age) => ({
        at: Date.now() / 1000 - age,
        nodeSamples: nodes,
        services: 0,
      })),
    });
  };
  location.hash = "observe/k-local";
  await until(() => $("#nodeGraphs svg"));
  enter("#livePick", "0");
  assert.match($("#nodeGraphs").textContent, /500/);
  assert.match($("#podGraphs").textContent, /monitor\/otel/);
  assert.match($("#signals").textContent, /等待业务上报/);
  assert.match($("#signals").textContent, /诊断通路已验证/);
  assert.equal(document.querySelectorAll("#nodeGraphs circle").length, 4);
  globalThis.fetch = apiFetch;
  location.hash = "observe/" + asset;
  await until(() => $("#signals pre"));
  assert.match($("#signals").textContent, /12.7\s*%/);
  assert.equal($("#signals pre").textContent, "<test>");
  location.hash = "observe/removed";
  await until(() => $("#page").textContent.includes("重新选择监控对象"));
  assert.ok(!$("#signals"));
  location.hash = "projects";
  await until(() => $("#newGroup"));
  $("#newGroup").click();
  enter("#groupForm [name=name]", "业务组");
  enter("#groupForm [name=extra]", account.project + ",future-app");
  await submit("#groupForm");
  assert.match($("#collections").textContent, /future-app/);
  const groupId = $("[data-edit]").dataset.edit;
  $("[data-edit]").click();
  enter("#groupForm [name=name]", "支付运营");
  await submit("#groupForm");
  assert.match($("#collections").textContent, /支付运营/);
  location.hash = "home?group=" + groupId;
  await until(() => $("#dashFilters"));
  assert.equal($("#dashFilters [name=group]").value, groupId);
  assert.match($("#page").textContent, /12.7%/);
  assert.ok($(".activity"));
  assert.equal(document.querySelectorAll(".activity g").length, 24);
  location.hash = $(".period a:last-child").hash;
  await until(() => document.querySelectorAll(".activity g").length === 7);
  assert.equal($("#dashFilters [name=group]").value, groupId);
  $("#saveView").click();
  enter("#viewForm [name=name]", "我的周报");
  $("#viewForm [name=pinned]").click();
  await submit("#viewForm");
  assert.match($("#myViews").textContent, /首页 · 我的周报/);
  location.hash = "";
  await until(() => location.hash.includes("period=7d") && $("#dashFilters"));
  assert.equal($("#dashFilters [name=group]").value, groupId);
  $("#manageViews").click();
  $("[data-viewedit]").click();
  enter("#viewForm [name=name]", "交付趋势");
  await submit("#viewForm");
  assert.match($("#myViews").textContent, /交付趋势/);
  enter("#dashFilters [name=project]", "future-app");
  await until(() => $(".dashMetrics b")?.textContent === "0");
  enter("#dashFilters [name=project]", account.project);
  await until(() => $("#page").textContent.includes("existing-host"));
  const dashboardHash = location.hash;
  location.hash = $(".dashMetrics a:last-child").hash;
  await until(() => $("#inbox"));
  assert.equal($("[data-mode=cloud]").getAttribute("aria-pressed"), "true");
  assert.match($("#incidentList").textContent, /Nginx · unhealthy/);
  assert.ok($("#incidentList a[href='#logs/app-" + asset + "']"));
  location.hash = dashboardHash;
  await until(() => $(".dashMetrics a"));
  location.hash = $(".dashMetrics a").hash;
  await until(() => $("#results"));
  assert.match($("#results").textContent, /existing-host/);
  location.hash = $('#results a[href*="' + asset + '"]').hash;
  await until(() => $("#reload"));
  const back = $('a[href^="#inventory?group="]');
  assert.ok(back.hash.includes("period=7d") && back.hash.includes(groupId));
  location.hash = back.hash;
  await until(() => $("#results"));
  assert.ok($("#results").textContent.includes("existing-host"));
  location.hash = "projects";
  await until(() => $("[data-edit]"));
  $("[data-edit]").click();
  await $("#removeGroup").onclick();
  assert.ok(!$("[data-edit]"));
  await post("assets", {
    product: "aws.network",
    project: "other-team",
    environment: "stage",
    name: "stage-net",
    region: "ap-southeast-1",
    params: { cidr_block: "10.190.0.0/16" },
  });
  location.hash = "home";
  await until(() => $("#comparison"));
  assert.ok(document.querySelectorAll("#comparison tbody tr").length >= 2);
  assert.ok($("#myViews option:disabled"));
  assert.match($("#page").textContent, /默认视图的范围已不可用/);
  $("#manageViews").click();
  await $("[data-viewremove]").onclick();
  assert.ok(!$("#myViews"));
  location.hash = "home?group=" + groupId;
  await until(() => $("#page").textContent.includes("分组已移除"));
  location.hash = "machines";
  await until(() => $("#addHost"));
  await $("#deliveries").onclick();
  assert.match($("#modal").textContent, /未启用/);
  $("#close").click();
  await $("#addHost").onclick();
  enter("#enroll [name=name]", "linux-a");
  enter("#enroll [name=project]", "edge");
  $("#enroll [name=logs]").checked = true;
  await submit("#enroll");
  const machineToken = $("#machineToken").textContent;
  $("#close").click();
  await until(() => $("#policy"));
  const id = location.hash.split("/")[1];
  const report = await fetch("/api/operations/report", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-Atlas": "1",
      "X-Machine-Token": machineToken,
    },
    body: JSON.stringify({
      at: Math.floor(Date.now() / 1000),
      hostname: "edge01",
      system: "linux",
      cpu: 8,
      memory: 35,
      disk: 96,
      cores: 2,
      ram_mb: 2048,
      root_gb: 64,
      uptime: 100,
      lines: ["<tag>error", "token=hidden"],
    }),
  });
  assert.equal(report.status, 200);
  await $("#refreshHost").onclick();
  assert.ok($("[data-ack]"));
  location.hash = "machines";
  await until(() => $("#fleetSummary"));
  assert.match($("#fleet").textContent, /edge01/);
  assert.match($("#fleet").textContent, /2 核/);
  const withArchive = async (path, init) =>
    path.endsWith("/operations/archive-status")
      ? Response.json({
          enabled: true,
          available: false,
          pending: 3,
          exported: 10,
          expired: 0,
        })
      : apiFetch(path, init);
  globalThis.fetch = withArchive;
  location.hash = "observe/m-" + id;
  await until(() => $("#signals svg"));
  assert.ok($('#metricRange option[value="90"]'));
  assert.match(document.body.textContent, /待同步 3 条/);
  globalThis.fetch = apiFetch;
  assert.match($("#signals").textContent, /峰值 96%/);
  enter("#metricRange", "30");
  await until(() => $(".historyPlot"));
  assert.match($("#signals").textContent, /每 6 小时/);
  assert.match($("#signals").textContent, /96%/);
  location.hash = "home?project=edge";
  await until(() => $("#openIncidents"));
  assert.equal($("#openIncidents").hash, "#monitor?project=edge");
  location.hash = $("#openIncidents").hash;
  await until(() => $("#inbox [data-claim]"));
  assert.equal($("[data-mode=open] b").textContent, "1");
  assert.equal($("#incidentList a").hash, "#machines/" + id);
  assert.ok($("#incidentList a[href='#logs/" + id + "']"));
  $("[data-mode=taken]").click();
  assert.ok(!$("#incidentList [data-claim]"));
  $("[data-mode=open]").click();
  enter("#incidentSearch", "zzz");
  $("#incidentSearch").dispatchEvent(new window.Event("input"));
  assert.ok(!$("#incidentList [data-claim]"));
  enter("#incidentSearch", "LINUX-A");
  $("#incidentSearch").dispatchEvent(new window.Event("input"));
  globalThis.fetch = async (path, init) => {
    if (path.startsWith("/api/cloud/"))
      return new Response("{}", { status: 503 });
    const response = await apiFetch(path, init);
    if (!path.endsWith("/operations/machines")) return response;
    const machines = await response.json();
    return new Response(
      JSON.stringify(
        machines.map((m) => ({ ...m, canEdit: false, canLogs: false })),
      ),
    );
  };
  await $("#refreshChecks").onclick();
  assert.match($("#inbox").textContent, /云资源巡检暂不可用/);
  assert.match($("#incidentList").textContent, /根分区空间不足/);
  assert.ok(!$("#incidentList [data-claim]"));
  assert.ok(!$("#incidentList a[href^='#logs/']"));
  globalThis.fetch = apiFetch;
  await $("#refreshChecks").onclick();
  $("#incidentList [data-claim]").click();
  enter("#ack input", "查日志");
  await submit("#ack");
  assert.equal($("#incidentSearch").value, "LINUX-A");
  assert.equal($("[data-mode=open] b").textContent, "0");
  $("[data-mode=taken]").click();
  assert.match($("#incidentList").textContent, /查日志/);
  assert.ok(!$("#incidentList [data-claim]"));
  globalThis.fetch = async (path, init) =>
    path.endsWith("/operations/machines")
      ? new Response("{}", { status: 503 })
      : apiFetch(path, init);
  await $("#refreshChecks").onclick();
  assert.equal($("[data-mode=taken] b").textContent, "—");
  assert.match($("#inbox").textContent, /机器事件暂不可用/);
  globalThis.fetch = apiFetch;
  await $("#refreshChecks").onclick();
  location.hash = $("#incidentList a[href^='#tickets/']").hash;
  await until(() => $("#ticketForm"));
  assert.match($("#modal").textContent, /查日志/);
  enter("#ticketForm input", "<test>正在扩容");
  await submit("#ticketForm");
  await $("#timeline0").onclick();
  assert.match($("#modal").textContent, /<test>正在扩容/);
  assert.ok(!$("#modal test"));
  $("#close").click();
  await $("#seenTickets").onclick();
  assert.ok(!$("#seenTickets"));
  assert.equal($("[data-stage=active] b").textContent, "1");
  location.hash = $("#ticketRows a").hash;
  await until(() => $("#refreshHost"));
  assert.match($("#page").textContent, /已认领/);
  assert.match($("#page").textContent, /查日志/);
  location.hash = "home?project=edge";
  await until(
    () =>
      $("#dashFilters") && $("#page").textContent.includes("根分区空间不足"),
  );
  location.hash = $("#ticketBell").hash;
  await until(() => $("#feed"));
  assert.match($("#feed").textContent, /自动建单/);
  assert.match($("#feed").textContent, /每日核对/);
  $("#kinds [data-kind=ticket]").click();
  assert.ok(!$("#feed").textContent.includes("每日核对"));
  await $("#readAll").onclick();
  assert.ok(!$("#readAll"));
  location.hash = "license";
  await until(() => $("#instance"));
  assert.match($("#instance").textContent, /^[a-f0-9]{32}$/);
  assert.ok(!$("#installLicense"));
  globalThis.fetch = withArchive;
  location.hash = "logs/" + id;
  await until(() => $("#logQuery"));
  assert.ok($('#logQuery option[value="43200"]'));
  globalThis.fetch = apiFetch;
  await submit("#logQuery");
  assert.match($("#result").textContent, /<tag>error/);
  assert.ok(!$("#result tag") && !$("#result").textContent.includes("hidden"));
  enter("#logQuery [name=level]", "warn");
  await submit("#logQuery");
  assert.match($("#result").textContent, /没有匹配/);
  location.hash = "logs/kube";
  await until(() => $("#pods"));
  await submit("#pods");
  assert.ok($("#pod0"));
  await $("#logSnapshots").onclick();
  assert.equal($("#snapshotRows pre").textContent, "ready");
  $("#close").click();
  console.log(
    "PASS · 授权状态、消息与已读、拓扑、模板、主题与导航、快速搜索、命名空间与缩零筛选 / 集群文件与粘贴导入、连接测试、解除纳管 / 机器接入、审批入口、混合巡检与定时计划、账单预览与导入、成本分析与预算、事故工单与通知、统一告警筛选、跨页认领、部分服务故障、日志中心 / 个人首页与失效视图 / 分组增删改及仪表盘下钻 / 采集端与监控中心 / 健康巡检与告警 / 私网调度与存量主机审批 / 登录 / 账号授权与预算 / 网络基座 / 跨云表单 / 安全组联建 / 多组件 / 预览 / Worker / 发现与批量纳管 / 授权 / K8s 全景、操作与日志 / 审计",
  );
} finally {
  server.stdin.end();
  dom.window.close();
}
