const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("clipforgeDesktop", {
  isDesktop: true,
  openVideoDialog: () => ipcRenderer.invoke("dialog:openVideo"),
  revealInFolder: (filePath) => ipcRenderer.invoke("shell:openPath", filePath),
});
