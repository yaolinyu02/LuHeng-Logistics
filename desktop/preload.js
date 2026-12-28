"use strict";
const { contextBridge, ipcRenderer } = require("electron");

// 桌面壳只暴露最小 API。业务界面仍通过同源 HTTP 与 Python 服务通信。
contextBridge.exposeInMainWorld("logistics", {
  bootstrap: () => ipcRenderer.invoke("logistics:bootstrap"),
  saveChoice: (data) => ipcRenderer.invoke("logistics:wizard-save", data),
  testServer: (url) => ipcRenderer.invoke("logistics:test-server", url),
  cancelSetup: () => ipcRenderer.send("logistics:wizard-cancel"),
  retry: () => ipcRenderer.invoke("logistics:retry"),
  status: () => ipcRenderer.invoke("logistics:status"),
  openSettings: () => ipcRenderer.send("logistics:open-settings"),
  openLogs: () => ipcRenderer.send("logistics:open-logs"),
  openData: () => ipcRenderer.send("logistics:open-data"),
  copyHost: () => ipcRenderer.invoke("logistics:copy-host"),
  quitApp: () => ipcRenderer.send("logistics:quit")
});
