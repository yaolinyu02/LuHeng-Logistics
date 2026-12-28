"use strict";
(async () => {
  try {
    if (!window.logistics) return;
    const state = await window.logistics.status();
    const target = document.getElementById("loading-text");
    if (target) target.textContent = state.mode === "client" ? "正在连接机构主机并检查共享数据服务…" : "正在启动本机主机服务并检查数据库…";
  } catch (_) { /* 保持默认文案 */ }
})();
