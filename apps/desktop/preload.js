const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("clipcatDesktop", {
  isDesktop: true,
  openVideoDialog: () => ipcRenderer.invoke("dialog:openVideo"),
  revealInFolder: (filePath) => ipcRenderer.invoke("shell:openPath", filePath),
});
