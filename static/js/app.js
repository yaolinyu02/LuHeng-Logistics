/* 路衡 · 桌面壳增强：离线提示、角色侧栏说明与快捷刷新。核心启动由 core.js 负责。 */
(function () {
  'use strict';
  const A = window.App; if (!A) return;

  A.updateClock = function () {
    const tip = document.getElementById('side-tip'); if (!tip || !A.user) return;
    tip.innerHTML = A.isManager()
      ? '<b>总经理视角</b><span>全局监督 · 异常预警 · 资源与权限</span>'
      : '<b>调度员视角</b><span>仅操作名下工厂 · 实时共享集中数据</span>';
  };

  let offlineShown = false;
  window.addEventListener('offline', () => {
    offlineShown = true; A.toast('与主机服务的网络连接已断开，请恢复网络后点击刷新。', 'warning', 7000);
  });
  window.addEventListener('online', () => {
    if (offlineShown) { offlineShown = false; A.toast('网络已恢复，可继续使用；如数据未刷新请点击右上角刷新。', 'success', 5000); }
  });

  document.addEventListener('keydown', e => {
    if (!A.state.booted || !(e.ctrlKey || e.metaKey) || e.altKey) return;
    if (e.key === 'F5' || e.key.toLowerCase() === 'r') { e.preventDefault(); A.render(); A.toast('正在刷新当前页面数据…', 'info', 1700); }
  });
})();
