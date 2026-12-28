"use strict";
(function () {
  const bridge = window.logistics;
  const cards = Array.from(document.querySelectorAll(".mode-card"));
  const hostPanel = document.getElementById("host-panel");
  const clientPanel = document.getElementById("client-panel");
  const portInput = document.getElementById("host-port");
  const autoInput = document.getElementById("host-autostart");
  const urlInput = document.getElementById("client-url");
  const testBtn = document.getElementById("test-btn");
  const testStatus = document.getElementById("test-status");
  const errorBox = document.getElementById("wizard-error");
  const saveBtn = document.getElementById("save-btn");
  const cancelBtn = document.getElementById("cancel-btn");
  const titleEl = document.getElementById("wizard-title");
  const subtitleEl = document.getElementById("wizard-subtitle");
  const versionEl = document.getElementById("wizard-version");
  let firstRun = true;
  let mode = "host";
  let testing = false;
  let saving = false;

  function showError(message) {
    errorBox.textContent = message || "";
    errorBox.classList.toggle("hidden", !message);
  }
  function setTestStatus(message, kind) {
    testStatus.textContent = message || "";
    testStatus.classList.remove("ok", "bad");
    if (kind) testStatus.classList.add(kind);
  }
  function repaint(initial) {
    cards.forEach(card => {
      const selected = card.dataset.mode === mode;
      card.classList.toggle("selected", selected);
      card.setAttribute("aria-checked", selected ? "true" : "false");
    });
    hostPanel.classList.toggle("hidden", mode !== "host");
    clientPanel.classList.toggle("hidden", mode !== "client");
    if (!initial) {
      setTestStatus("", "");
      showError("");
    }
  }
  function normalizedUrl() {
    let value = urlInput.value.trim();
    if (!value) return "";
    if (!/^https?:\/\//i.test(value)) value = "http://" + value;
    return value.replace(/\/+$/, "");
  }

  cards.forEach(card => {
    card.addEventListener("click", () => { mode = card.dataset.mode; repaint(false); });
    card.addEventListener("keydown", ev => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); card.click(); }
    });
  });
  portInput.addEventListener("input", () => { showError(""); });
  urlInput.addEventListener("input", () => { setTestStatus("", ""); showError(""); });
  urlInput.addEventListener("keydown", ev => { if (ev.key === "Enter") { ev.preventDefault(); testBtn.click(); } });

  testBtn.addEventListener("click", async () => {
    if (testing) return;
    const url = normalizedUrl();
    if (!url) { setTestStatus("请先填写主机地址。", "bad"); return; }
    testing = true; testBtn.disabled = true; setTestStatus("正在连接主机…", "");
    try {
      const result = await bridge.testServer(url);
      if (result && result.ok) {
        setTestStatus("连接成功，已找到物流调度主机。" + (result.version ? "（v" + result.version + "）" : ""), "ok");
      } else {
        setTestStatus((result && (result.message || result.error)) || "无法连接，请检查地址、主机状态和局域网。", "bad");
      }
    } catch (err) {
      setTestStatus("无法连接：" + (err && err.message ? err.message : String(err)), "bad");
    } finally { testing = false; testBtn.disabled = false; }
  });

  saveBtn.addEventListener("click", async () => {
    if (saving) return;
    showError("");
    const port = Number(portInput.value);
    let choice;
    if (mode === "host") {
      if (!Number.isInteger(port) || port < 1024 || port > 65535) { showError("端口必须是 1024–65535 之间的整数。"); portInput.focus(); return; }
      choice = { mode, port, auto_start: autoInput.checked };
    } else {
      const url = normalizedUrl();
      if (!url) { showError("请填写机构主机的局域网地址，例如 192.168.1.10:8765。"); urlInput.focus(); return; }
      choice = { mode, client_url: url, auto_start: false };
    }
    saving = true; saveBtn.disabled = true; saveBtn.textContent = "正在检查并保存…";
    try {
      const result = await bridge.saveChoice(choice);
      if (result && result.ok) {
        saveBtn.textContent = "设置已保存，正在启动系统…";
        const hint = document.getElementById("footer-hint");
        if (hint) hint.textContent = mode === "host" ? "正在启动本机数据主机，首次使用将进入调度总经理账号创建。" : "正在连接并验证机构主机…";
      } else {
        showError((result && (result.error || result.message)) || "保存失败，请重试。");
        saving = false; saveBtn.disabled = false; saveBtn.textContent = "保存并进入系统 →";
      }
    } catch (err) {
      showError("保存失败：" + (err && err.message ? err.message : String(err)));
      saving = false; saveBtn.disabled = false; saveBtn.textContent = "保存并进入系统 →";
    }
  });

  cancelBtn.addEventListener("click", () => bridge.cancelSetup());
  document.addEventListener("keydown", ev => {
    if (ev.ctrlKey && ev.key === "Enter" && !saveBtn.disabled) saveBtn.click();
  });

  async function boot() {
    if (!bridge) { showError("请在桌面客户端中使用此设置页面。"); saveBtn.disabled = true; return; }
    try {
      const state = await bridge.bootstrap();
      firstRun = Boolean(state.firstRun);
      mode = state.mode === "client" ? "client" : "host";
      if (Number.isInteger(state.port)) portInput.value = String(state.port);
      if (state.clientUrl) urlInput.value = state.clientUrl;
      autoInput.checked = state.autoStart !== false;
      if (versionEl && state.version) versionEl.textContent = "v" + state.version;
      cancelBtn.classList.toggle("hidden", firstRun);
      if (!firstRun) {
        titleEl.textContent = "连接与启动设置";
        subtitleEl.textContent = "更改这台电脑的“主机 / 客户端”角色或连接地址";
        saveBtn.textContent = "保存并重新启动 →";
      }
      repaint(true);
    } catch (err) {
      showError("读取本机设置失败：" + (err && err.message ? err.message : String(err)));
    }
  }
  boot();
})();
