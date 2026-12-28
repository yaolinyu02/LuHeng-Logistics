"use strict";
(function () {
  const api = window.logistics;
  if (!api) return;
  const title = document.getElementById("offline-title");
  const message = document.getElementById("offline-message");
  const detail = document.getElementById("offline-detail");
  const retry = document.getElementById("retry-btn");
  function setBusy(busy) {
    retry.disabled = busy;
    retry.textContent = busy ? "正在重新连接…" : "重新连接";
  }
  async function loadStatus() {
    try {
      const state = await api.status();
      if (state.mode === "client") title.textContent = "暂时无法连接机构主机";
      else title.textContent = state.error ? "主机服务需要处理" : "主机服务正在准备";
      if (state.error) message.textContent = state.error;
      detail.textContent = [
        `当前模式：${state.mode === "client" ? "客户端" : "主机"}`,
        `服务地址：${state.baseUrl || "尚未连接"}`,
        `版本：${state.version || "-"}`,
        state.detail ? `诊断详情：\n${state.detail}` : "",
        state.dataPath ? `数据目录：${state.dataPath}` : "",
        state.logPath ? `日志目录：${state.logPath}` : ""
      ].filter(Boolean).join("\n\n");
    } catch (err) {
      detail.textContent = String(err && err.message ? err.message : err);
    }
  }
  retry.addEventListener("click", async () => {
    setBusy(true);
    try {
      const result = await api.retry();
      if (result && result.ok) setBusy(false);
      else await loadStatus();
    } catch (err) {
      detail.textContent = String(err && err.message ? err.message : err);
    } finally {
      setBusy(false);
    }
  });
  document.getElementById("settings-btn").addEventListener("click", () => api.openSettings());
  document.getElementById("logs-btn").addEventListener("click", () => api.openLogs());
  document.getElementById("quit-btn").addEventListener("click", () => api.quitApp());
  loadStatus();
})();
