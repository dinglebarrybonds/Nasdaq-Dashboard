// Lets the update banner and the Refresh button talk to the app. Nothing else is exposed to the page.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('nqUpdate', {
  now: () => ipcRenderer.send('nq-update-now'),
  check: () => ipcRenderer.invoke('nq-check'),
  later: () => ipcRenderer.send('nq-update-later'),
});

// Tells the page that this app can show Live News inside the dashboard
contextBridge.exposeInMainWorld('nqApp', { news: true });
