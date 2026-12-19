// Gives the update banner two buttons that talk to the app. Nothing else is exposed to the page.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('nqUpdate', {
  now: () => ipcRenderer.send('nq-update-now'),
  later: () => ipcRenderer.send('nq-update-later'),
});
