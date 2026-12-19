import {
  $,
  all,
  api,
  btn,
  esc,
  field,
  hide,
  modal,
  notify,
  select,
} from "./base.js";

export function importCluster(done) {
  if (
    !window.isSecureContext &&
    !["localhost", "127.0.0.1", "[::1]"].includes(location.hostname)
  ) {
    notify("请使用 HTTPS 或本机回环地址访问控制台后再上传凭据");
    return;
  }
  modal(
    "导入 Kubernetes 集群",
    `<form id="clusterImport" class="stack" autocomplete="off">
 <div id="sourceStep" class="stack">
 <div><b>1 / 2　选择 kubeconfig</b><p class="muted">请使用受信任的独立配置。支持内嵌 Token 或证书和私钥，文件会发送至本平台解析。建议只提供需要接入的上下文。</p></div>
 <small>Mac 用户可在文件选择窗口按 ⌘ ⇧ G，输入 ~/.kube/config 定位文件。</small><label>从电脑上传文件<input id="kubeFile" type="file"></label>
 <label>或粘贴 YAML / JSON<textarea id="kubeText" spellcheck="false" autocapitalize="off" placeholder="apiVersion: v1&#10;kind: Config&#10;clusters: …"></textarea></label>
 <small>仅支持自包含配置，最大 340 KiB。不会自动执行凭据插件。</small>
 ${btn("读取上下文 →", "inspectKube", "primary")}</div>
 <div id="bindStep" class="stack" hidden></div>
 <div id="importMessage" role="status" aria-live="polite"></div></form>`,
  );
  const form = $("#clusterImport"),
    source = $("#sourceStep"),
    bind = $("#bindStep"),
    message = $("#importMessage"),
    file = $("#kubeFile"),
    paste = $("#kubeText"),
    dialog = $("#modal");
  let config = "",
    busy = false,
    verified = "";
  function clear() {
    config = "";
    file.value = "";
    paste.value = "";
    verified = "";
  }
  dialog.addEventListener("close", clear, { once: true });
  $("#close").onclick = () => {
    clear();
    hide();
  };
  file.onchange = () => {
    if (file.files.length) paste.value = "";
  };
  paste.oninput = () => {
    file.value = "";
  };
  async function action(label, fn) {
    if (busy) return;
    busy = true;
    message.textContent = label;
    all("button,input,textarea,select", form).forEach(
      (el) => (el.disabled = true),
    );
    try {
      await fn();
    } catch (e) {
      message.className = "note";
      message.textContent = e.message;
    } finally {
      busy = false;
      all("button,input,textarea,select", form).forEach(
        (el) => (el.disabled = false),
      );
      const save = $("#saveCluster", form);
      if (save) save.disabled = !verified;
    }
  }
  const active = () => dialog.open && form.isConnected;
  function configure(info) {
    source.hidden = true;
    bind.hidden = false;
    message.textContent = "";
    const choices = info.contexts;
    bind.innerHTML = `<div class="between"><b>2 / 2　连接与归属</b>${btn("重新选择文件", "restartImport", "link")}</div>
 <div class="grid">${select(
   "context",
   "上下文",
   choices.map((c) => c.name),
   info.current,
 )}${field("namespace", "初始命名空间", "default", "text", "required maxlength=63")}</div>
 <div id="serverInfo" class="note"></div>
 <div class="grid">${field("alias", "集群别名", "", "text", 'required maxlength=48 pattern="[a-z][a-z0-9\\-]{0,47}" placeholder="例如 prod-east"')}${select("cloud", "集群来源", { local: "自建 / 本地", aws: "AWS", ali: "阿里云", gcp: "Google Cloud" })}
 ${field("project", "所属项目", "", "text", 'required maxlength=64 placeholder="例如 platform"')}${field("environment", "环境", "dev", "text", "required maxlength=32")}</div>
 <small>别名以小写字母开头，可包含数字和短横线。项目和环境可用英文、数字、下划线和短横线。保存后现有授权规则立即适用，请核对范围。</small>
 <div class="between">${btn("测试连接", "testCluster")}<button id="saveCluster" class="primary" disabled>确认导入</button></div>`;
    const input = (k) => form.elements.namedItem(k);
    const chosen = () => choices.find((c) => c.name === input("context").value);
    const invalidate = () => {
      verified = "";
      $("#saveCluster", form).disabled = true;
      message.textContent = "";
    };
    const endpoint = () => {
      const c = chosen(),
        adapt = $("#desktop", form)?.checked;
      $("#targetServer", form).textContent = adapt
        ? info.desktop
        : c.server || "无效的 HTTPS 地址";
      invalidate();
    };
    function choose() {
      const c = chosen();
      input("namespace").value = c.namespace;
      input("alias").value = c.name
        .toLowerCase()
        .replace(/[^a-z0-9-]+/g, "-")
        .replace(/^[^a-z]+/, "")
        .slice(0, 48);
      $("#serverInfo", form).innerHTML =
        `<div>实际连接地址　<strong id="targetServer"></strong></div>${c.local ? `<label class="check"><input id="desktop" type="checkbox">平台运行在 Docker Desktop 中，改用 ${esc(info.desktop)}</label><small>原地址 ${esc(c.server)} 指向回环接口。仅在接入本机 Docker Desktop 集群时勾选。</small>` : ""}`;
      if (c.local) $("#desktop", form).onchange = endpoint;
      endpoint();
    }
    input("context").onchange = choose;
    input("namespace").oninput = invalidate;
    choose();
    const selection = () => ({
      config,
      context: chosen().name,
      namespace: input("namespace").value.trim(),
      desktop: !!$("#desktop", form)?.checked,
    });
    const fingerprint = () =>
      JSON.stringify({ ...selection(), config: undefined });
    $("#restartImport", form).onclick = () => {
      clear();
      source.hidden = false;
      bind.hidden = true;
      bind.replaceChildren();
      message.textContent = "";
    };
    $("#testCluster", form).onclick = () =>
      action("正在校验证书、集群版本和 Deployment 读取权限…", async () => {
        verified = "";
        const result = await api("cluster/imports/test", selection());
        if (!active()) return;
        verified = fingerprint();
        message.className = "note";
        message.textContent =
          "连接成功 · " +
          result.version +
          " · 可读取 " +
          selection().namespace +
          " 的 Deployment";
      });
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (!verified || verified !== fingerprint()) {
        invalidate();
        message.textContent = "请先测试当前连接";
        return;
      }
      await action("正在复核连接并加密保存…", async () => {
        const fields = Object.fromEntries(
          ["alias", "project", "environment", "cloud"].map((k) => [
            k,
            input(k).value.trim(),
          ]),
        );
        const result = await api("cluster/imports", {
          ...selection(),
          ...fields,
        });
        clear();
        if (!active()) return;
        hide();
        notify("已导入集群 " + result.alias);
        await done(result.alias);
      });
    };
  }
  form.onsubmit = (e) => e.preventDefault();
  $("#inspectKube").onclick = () =>
    action("正在解析上下文…", async () => {
      const upload = file.files[0];
      if (upload?.size > 340 * 1024)
        throw Error("文件超过 340 KiB，请只保留需要的上下文");
      const text = upload ? await upload.text() : paste.value;
      if (!active()) return;
      if (!text.trim()) throw Error("请选择文件或粘贴 kubeconfig");
      if (new TextEncoder().encode(text).length > 340 * 1024)
        throw Error("配置超过 340 KiB");
      const data = await api("cluster/imports/inspect", { config: text });
      if (!active()) return;
      config = text;
      file.value = "";
      paste.value = "";
      configure(data);
    });
}
