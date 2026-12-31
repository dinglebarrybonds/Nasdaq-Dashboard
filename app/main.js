// Nasdaq Dashboard desktop app (shared version).
// Starts the Yahoo, Alpaca, Webull and Schwab proxies in the background with the Python inside the app,
// opens the dashboard in its own window, keeps itself and the dashboard pages up to date from GitHub,
// and stops the proxies it started on exit.
//
// Two ways to run it:
//  - Installed (from the GitHub Release): everything it needs is in the install folder.
//  - From source (npm start in app/): uses the files in the folder above and your own Python 3.10+.
const { app, BrowserWindow, shell, dialog, ipcMain, nativeTheme, powerMonitor, screen } = require('electron');
const { spawn, spawnSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const http = require('http');
const https = require('https');
const crypto = require('crypto');

const REPO = 'dinglebarrybonds/Nasdaq-Dashboard';
const testUrl = v => (/^http:\/\/127\.0\.0\.1:\d+(\/|$)/.test(v || '') ? v : '');   // for testing only: this computer, nothing else
const RAW = testUrl(process.env.NQ_UPDATE_URL) || `https://raw.githubusercontent.com/${REPO}/main`;
const TEST_FEED = testUrl(process.env.NQ_UPDATE_FEED);
const PACKED = app.isPackaged;
const UPDATES_ON = PACKED || process.env.NQ_UPDATE_TEST === '1';
const MAC = process.platform === 'darwin';

const BUNDLED = PACKED ? path.join(process.resourcesPath, 'content') : path.join(__dirname, '..');
const USER_CONTENT = () => path.join(app.getPath('userData'), 'content');
const ICON = path.join(BUNDLED, 'dashboard.ico');
const LOG_DIR = () => (PACKED ? path.join(app.getPath('userData'), 'logs') : path.join(__dirname, 'logs'));

const PROXIES = [
  { name: 'Yahoo proxy', dir: 'yahoo-proxy', port: 3002 },
  // These wait quietly until the user connects an account on their setup page
  { name: 'Alpaca proxy', dir: 'alpaca-proxy', port: 3004 },
  { name: 'Webull proxy', dir: 'webull-proxy', port: 3001 },
  { name: 'Schwab proxy', dir: 'schwab-proxy', port: 3003 },
];

let win = null;
let quitting = false;
let appReady = '';        // version of a downloaded app update, installed when the app closes
let barHidden = false;    // the user clicked Later
let pagesWaiting = null;  // new pages are saved; the open window still shows the old ones
const started = new Map();   // proxy name -> child process this app started

if (MAC) nativeTheme.themeSource = 'dark';   // dark title bar to match the dashboard
else app.setAppUserModelId('NQDashboard.Share');
// own settings folder, so it never mixes with a from-source copy on the same computer
if (PACKED) app.setPath('userData', path.join(app.getPath('appData'), 'NQ-Dashboard'));

/* ---------------- versions and content folder ---------------- */
function readVersion(dir) {
  try { return JSON.parse(fs.readFileSync(path.join(dir, 'version.json'), 'utf8')); } catch (e) { return null; }
}
function cmpVer(a, b) {   // "2026.12.19-2" style; compares every number in order
  const x = String(a || '0').match(/\d+/g) || [0], y = String(b || '0').match(/\d+/g) || [0];
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (+x[i] || 0) - (+y[i] || 0);
    if (d) return d > 0 ? 1 : -1;
  }
  return 0;
}
// the newer of: the pages that came with the app, or pages downloaded by an update
function contentDir() {
  if (!UPDATES_ON) return BUNDLED;
  const b = readVersion(BUNDLED), u = readVersion(USER_CONTENT());
  const ok = u && fs.existsSync(path.join(USER_CONTENT(), 'ndx-breadth-dashboard.html'));
  return ok && cmpVer(u.version, b && b.version) > 0 ? USER_CONTENT() : BUNDLED;
}

/* ---------------- Python + proxies ---------------- */
// On a Mac nothing may be written inside the app itself, so the helpers run from a copy in the user's
// own folder. The copy is refreshed when the app version changes; their saved data stays.
let helperRoot = BUNDLED;
function prepareHelpers() {
  if (!MAC || !PACKED) return;
  const dest = path.join(app.getPath('userData'), 'helpers'), mark = path.join(dest, 'app-version.txt');
  try {
    let have = '';
    try { have = fs.readFileSync(mark, 'utf8'); } catch (e) { /* first start */ }
    if (have !== app.getVersion()) {
      for (const p of PROXIES) fs.cpSync(path.join(BUNDLED, p.dir), path.join(dest, p.dir), { recursive: true, force: true });
      fs.writeFileSync(mark, app.getVersion());
    }
    helperRoot = dest;
  } catch (e) { ulog(`helpers: ${e.message}`); }
}
function findPython() {
  if (PACKED) {
    const exe = MAC ? path.join(process.resourcesPath, 'python', 'bin', 'python3') : path.join(process.resourcesPath, 'python', 'python.exe');
    return fs.existsSync(exe) ? { cmd: exe, pre: [] } : null;
  }
  const candidates = [
    ['py', ['-3']],
    [path.join(process.env.LOCALAPPDATA || '', 'Programs', 'Python', 'Python312', 'python.exe'), []],
    ['python', []],
    ['python3', []],
  ];
  for (const [cmd, pre] of candidates) {
    try {
      const r = spawnSync(cmd, [...pre, '--version'], { windowsHide: true, timeout: 8000 });
      if (r.status === 0) return { cmd, pre };
    } catch (e) { /* try the next one */ }
  }
  return null;
}

function healthy(port) {
  return new Promise(resolve => {
    const req = http.get({ host: '127.0.0.1', port, path: '/api/health', timeout: 2000 }, res => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.on('error', () => resolve(false));
    req.on('timeout', () => { req.destroy(); resolve(false); });
  });
}

async function waitHealthy(port, ms) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await healthy(port)) return true;
    await new Promise(r => setTimeout(r, 500));
  }
  return false;
}

function startProxy(p, py, attempt = 1) {
  fs.mkdirSync(LOG_DIR(), { recursive: true });
  const log = fs.createWriteStream(path.join(LOG_DIR(), p.name.split(' ')[0].toLowerCase() + '.log'), { flags: 'a' });
  log.write(`\n===== ${new Date().toLocaleString()} starting ${p.name} (attempt ${attempt}) =====\n`);
  const child = spawn(py.cmd, [...py.pre, '-u', 'server.py'], {
    cwd: path.join(helperRoot, p.dir), windowsHide: true, env: { ...process.env, PYTHONIOENCODING: 'utf-8', ...(MAC ? { PYTHONDONTWRITEBYTECODE: '1' } : {}), ...(PACKED ? { NQ_DATA_DIR: path.join(app.getPath('userData'), 'accounts') } : {}) },
  });
  child.stdout.pipe(log, { end: false });
  child.stderr.pipe(log, { end: false });
  child.on('error', e => log.write(`----- ${p.name} could not start: ${e.message} -----\n`));
  started.set(p.name, child);
  child.on('exit', async code => {
    log.write(`----- ${p.name} exited with code ${code} -----\n`);
    if (started.get(p.name) === child) started.delete(p.name);
    if (quitting) return;
    if (await healthy(p.port)) return;   // another copy is already serving the port
    if (attempt < 3) setTimeout(() => startProxy(p, py, attempt + 1), 3000);
  });
}

async function startProxies() {
  prepareHelpers();
  const py = findPython();
  const status = [];
  for (const p of PROXIES) {
    if (p.enabled && !p.enabled()) { status.push(`${p.name}: not set up`); continue; }
    if (await healthy(p.port)) { status.push(`${p.name}: already running, reused`); continue; }
    if (!py) { status.push(`${p.name}: Python not found`); continue; }
    startProxy(p, py);
    status.push(`${p.name}: started`);
  }
  await Promise.all(PROXIES.filter(p => !p.enabled || p.enabled()).map(p => waitHealthy(p.port, 20000)));
  return { py, status };
}

function stopProxies() {
  for (const [, child] of started) {
    if (process.platform !== 'win32') { child.kill('SIGKILL'); continue; }
    // wait for each one to end, so an update can replace the files it was using
    try { spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, timeout: 5000 }); } catch (e) { /* already gone */ }
  }
  started.clear();
}

/* ---------------- automatic updates ----------------
   Pages (most updates): downloaded and checked, then shown the next time the app opens. If it is already
   open, the window reloads once nobody is using the computer and the stock market is closed.
   App (rare, needs an installer): downloaded in the background by electron-updater, which checks the
   file against the release's SHA-512, and installed quietly when the app closes.
   On a Mac an app can only replace itself with a paid Apple signature, so there the bar links to the download. */
function ulog(msg) {
  try { fs.mkdirSync(LOG_DIR(), { recursive: true }); fs.appendFileSync(path.join(LOG_DIR(), 'update.log'), `${new Date().toLocaleString()} ${msg}\n`); } catch (e) { /* ignore */ }
}
function get(url, ms = 20000) {
  return new Promise((resolve, reject) => {
    const req = (url.startsWith('http:') ? http : https).get(url, { headers: { 'User-Agent': 'NQ-Dashboard-app', 'Cache-Control': 'no-cache' }, timeout: ms }, res => {
      if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) { res.resume(); return resolve(get(res.headers.location, ms)); }
      if (res.statusCode !== 200) { res.resume(); return reject(new Error('HTTP ' + res.statusCode)); }
      const chunks = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => resolve(Buffer.concat(chunks)));
    });
    req.on('error', reject);
    req.on('timeout', () => { req.destroy(); reject(new Error('timeout')); });
  });
}

let pagesBusy = false;
async function updatePages() {
  if (!UPDATES_ON) return 'off';
  if (pagesBusy) return 'busy';
  pagesBusy = true;
  const tmp = path.join(app.getPath('userData'), 'content-new');
  try {
    const u = JSON.parse((await get(`${RAW}/version.json?t=${Date.now()}`)).toString('utf8'));
    const local = readVersion(contentDir()) || {};
    if (cmpVer(u.version, local.version) <= 0) return 'same';
    if (u.min_app && cmpVer(u.min_app, app.getVersion()) > 0) return 'same';   // these pages come with the next app update
    const files = Array.isArray(u.files) ? u.files : [];
    if (!files.includes('ndx-breadth-dashboard.html')) throw new Error('update has no dashboard page');
    fs.rmSync(tmp, { recursive: true, force: true });
    fs.mkdirSync(tmp, { recursive: true });
    const h = crypto.createHash('sha256');
    for (const f of files) {
      if (!/^[\w.-]+$/.test(f)) throw new Error('bad file name ' + f);   // plain file names only, no folders
      const buf = await get(`${RAW}/${encodeURIComponent(f)}?v=${encodeURIComponent(u.version)}`);
      h.update(f); h.update(buf);
      fs.writeFileSync(path.join(tmp, f), buf);
    }
    // GitHub can serve a mix of old and new files for a few minutes after a change: wait for the full set
    if (h.digest('hex') !== u.hash) throw new Error(`files for ${u.version} are not complete yet`);
    fs.writeFileSync(path.join(tmp, 'version.json'), JSON.stringify(u, null, 2));
    const dest = USER_CONTENT();
    fs.rmSync(dest, { recursive: true, force: true });
    fs.renameSync(tmp, dest);
    pagesWaiting = u;
    ulog(`pages ${u.version} saved`);
    return 'new';
  } catch (e) { ulog(`pages: ${e.message}`); return 'error'; }   // offline or not ready: tried again later
  finally { pagesBusy = false; }
}

function marketHours(d = new Date()) {   // weekdays 9:00 AM to 4:15 PM New York time
  const p = new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', weekday: 'short', hour: 'numeric', minute: 'numeric', hourCycle: 'h23' }).formatToParts(d);
  const g = k => p.find(x => x.type === k).value, min = +g('hour') * 60 + +g('minute');
  return !['Sat', 'Sun'].includes(g('weekday')) && min >= 540 && min < 975;
}
async function showDashboard() {
  const u = pagesWaiting;
  pagesWaiting = null;
  if (!win) return;
  await win.loadFile(path.join(contentDir(), 'ndx-breadth-dashboard.html'));
  if (u && win) win.webContents.executeJavaScript(`toast(${JSON.stringify('Dashboard updated. ' + (u.notes || ''))}, 'up', 12000)`).catch(() => {});
}
function reloadWhenQuiet() {
  if (pagesWaiting && win && !marketHours() && powerMonitor.getSystemIdleTime() >= (TEST_FEED ? 0 : 120)) showDashboard().catch(() => {});
}

async function macUpdate() {   // the version number of a newer Mac download, or ''
  const r = JSON.parse((await get(`https://api.github.com/repos/${REPO}/releases/latest`)).toString('utf8')), v = String(r.tag_name || '').replace(/^v/, '');
  return (r.assets || []).some(a => /\.dmg$/.test(a.name)) && cmpVer(v, app.getVersion()) > 0 ? v : '';
}
let updater = null;
function setUpUpdater() {
  if (!PACKED || MAC) return;
  try {
    updater = require('electron-updater').autoUpdater;
    updater.logger = null;
    updater.autoDownload = true;
    updater.autoInstallOnAppQuit = true;
    if (TEST_FEED) updater.setFeedURL({ provider: 'generic', url: TEST_FEED });
    updater.on('update-downloaded', i => { appReady = i.version; ulog(`app ${i.version} downloaded, installs on close`); showBanner(); });
    updater.on('error', e => ulog(`app: ${String((e && e.message) || e).split('\n')[0].slice(0, 200)}`));
  } catch (e) { updater = null; ulog(`app updater: ${e.message}`); }
}
function checkApp() {
  if (MAC && PACKED && !appReady) { macUpdate().then(v => { if (v) { appReady = v; showBanner(); } }).catch(e => ulog(`app: ${e.message}`)); return; }
  if (updater && !appReady) updater.checkForUpdates().catch(() => {});   // errors are logged above
}

// The Refresh button: look for new pages and a new app version now, and show new pages right away.
async function checkNow() {
  const out = { pages: 'same', app: 'same', version: '' };
  const app1 = (async () => {
    if (appReady) { barHidden = false; showBanner(); return { app: 'ready', version: appReady }; }
    if (MAC && PACKED) { const v = await macUpdate(); if (!v) return {}; appReady = v; barHidden = false; showBanner(); return { app: 'ready', version: v }; }
    if (!updater) return {};
    const r = await updater.checkForUpdates(), v = r && r.updateInfo && r.updateInfo.version;
    return v && cmpVer(v, app.getVersion()) > 0 ? { app: 'downloading', version: v } : {};
  })().catch(() => ({ app: 'error' }));
  let pages = await updatePages();
  for (let i = 0; pages === 'busy' && i < 20; i++) { await new Promise(r => setTimeout(r, 500)); pages = await updatePages(); }
  if (pagesWaiting) pages = 'new';
  Object.assign(out, await app1, { pages });
  if (pages === 'new') setTimeout(() => showDashboard().catch(() => {}), 100);
  return out;
}

function showBanner() {
  if (!win || win.isDestroyed() || !appReady || barHidden) return;
  const msg = MAC ? `Nasdaq Dashboard ${appReady} is out. Download it and drag it into Applications to replace this one.` : `Nasdaq Dashboard ${appReady} is ready. It installs by itself when you close the app.`;
  const js = `(() => {
    if (document.getElementById('nqUpd')) return;
    const d = document.createElement('div'); d.id = 'nqUpd';
    d.style.cssText = 'position:fixed;left:50%;top:10px;transform:translateX(-50%);z-index:99999;background:#13233a;border:1px solid #3b82f6;color:#e5e7eb;padding:10px 14px;border-radius:8px;font:13px Segoe UI,sans-serif;display:flex;gap:12px;align-items:center;box-shadow:0 6px 24px rgba(0,0,0,.5);max-width:80vw';
    const t = document.createElement('span'); t.textContent = ${JSON.stringify(msg)}; d.appendChild(t);
    const mk = (label, primary, fn) => { const b = document.createElement('button'); b.textContent = label;
      b.style.cssText = 'border:0;border-radius:5px;padding:5px 12px;cursor:pointer;font:600 12px Segoe UI,sans-serif;' + (primary ? 'background:#3b82f6;color:#fff' : 'background:#273244;color:#cbd5e1');
      b.onclick = fn; d.appendChild(b); return b; };
    const now = mk(${JSON.stringify(MAC ? 'Download' : 'Restart now')}, true, () => { ${MAC ? '' : "now.textContent = 'Restarting…'; now.disabled = true;"} window.nqUpdate.now(); });
    mk('Later', false, () => { d.remove(); window.nqUpdate.later(); });
    document.body.appendChild(d);
  })()`;
  win.webContents.executeJavaScript(js).catch(() => {});
}

ipcMain.on('nq-update-now', () => { if (MAC) shell.openExternal(`https://github.com/${REPO}/releases/latest`); else if (updater && appReady) updater.quitAndInstall(true, true); });   // quiet install, then reopen
ipcMain.handle('nq-check', checkNow);
ipcMain.on('nq-update-later', () => { barHidden = true; });

/* ---------------- window ---------------- */
const STATE_FILE = () => path.join(app.getPath('userData'), 'window-state.json');
function loadState() {
  try { return JSON.parse(fs.readFileSync(STATE_FILE(), 'utf8')); } catch (e) { return { width: 1600, height: 1000, maximized: true }; }
}
function saveState() {
  if (!win || win.isDestroyed()) return;
  const b = win.getNormalBounds();
  try { fs.writeFileSync(STATE_FILE(), JSON.stringify({ ...b, maximized: win.isMaximized() })); } catch (e) { /* ignore */ }
}

function windowOptions(extra = {}) {
  return {
    ...(MAC ? {} : { icon: ICON }),
    backgroundColor: '#0b0f16',
    autoHideMenuBar: true,
    webPreferences: { contextIsolation: true, nodeIntegration: false, sandbox: true, webviewTag: true, preload: path.join(__dirname, 'preload.js') },   // webview = the Live News section, checked in allowNewsView
    ...extra,
  };
}

function wireLinks(w) {
  w.webContents.setWindowOpenHandler(({ url }) => {
    if (url === NEWS_URL) { openNews(); return { action: 'deny' }; }   // the Live News button
    if (url.startsWith('file:')) return { action: 'allow', overrideBrowserWindowOptions: windowOptions({ width: 1300, height: 950 }) };
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  w.webContents.on('will-navigate', (e, url) => {
    if (/^https?:/i.test(url)) { e.preventDefault(); shell.openExternal(url); }
  });
  w.webContents.on('did-create-window', child => wireLinks(child));
  allowNewsView(w);
}

/* ---------------- Live News (FinancialJuice) ----------------
   Their real website in its own window, with its own saved sign-in kept apart from the dashboard.
   The user signs in on their page; the dashboard never sees or stores the password. */
const NEWS_URL = 'https://www.financialjuice.com/home';
const NEWS_PARTITION = 'persist:financialjuice';   // one sign-in for the section and the window
const NEWS_FILE = () => path.join(app.getPath('userData'), 'news-window.json');
let newsWin = null;
const hostOf = url => { try { const u = new URL(url); return u.protocol === 'https:' ? u.hostname : ''; } catch (e) { return ''; } };
const isNews = url => /(^|\.)financialjuice\.com$/.test(hostOf(url));
const isSignIn = url => /^(accounts\.google\.com|appleid\.apple\.com|(www|m)\.facebook\.com)$/.test(hostOf(url));

function newsBounds() {
  try {
    const b = JSON.parse(fs.readFileSync(NEWS_FILE(), 'utf8'));
    const a = screen.getDisplayMatching(b).workArea;   // ignore a saved place on a monitor that is gone
    if (b.x < a.x + a.width - 80 && b.x + b.width > a.x + 80 && b.y >= a.y - 10 && b.y < a.y + a.height - 80) return b;
  } catch (e) { /* first time */ }
  return { width: 1100, height: 850 };
}
function newsOptions(extra) {
  return {
    ...(MAC ? {} : { icon: ICON }), backgroundColor: '#0b0f16', autoHideMenuBar: true,
    // no preload: the site gets no access to the dashboard. No throttling: the voice keeps playing behind other windows.
    webPreferences: { partition: NEWS_PARTITION, contextIsolation: true, nodeIntegration: false, sandbox: true, backgroundThrottling: false },
    ...extra,
  };
}
function wireNews(w) {
  w.webContents.setWindowOpenHandler(({ url }) => {
    if (isNews(url) || isSignIn(url)) return { action: 'allow', overrideBrowserWindowOptions: newsOptions({ width: 900, height: 800 }) };
    if (/^https?:/i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  w.webContents.on('will-navigate', (e, url) => {
    if (isNews(url) || isSignIn(url)) return;
    e.preventDefault();
    if (/^https?:/i.test(url)) shell.openExternal(url);
  });
  w.webContents.on('did-create-window', child => wireNews(child));
}
// The Live News section on the dashboard: only FinancialJuice may be embedded, without any access to the dashboard.
function allowNewsView(w) {
  w.webContents.on('will-attach-webview', (e, prefs, params) => {
    if (!isNews(params.src) || params.partition !== NEWS_PARTITION) { e.preventDefault(); return; }
    delete prefs.preload;
    Object.assign(prefs, { nodeIntegration: false, nodeIntegrationInSubFrames: false, contextIsolation: true, sandbox: true, webSecurity: true, backgroundThrottling: false });
  });
  w.webContents.on('did-attach-webview', (e, contents) => { limitNews(contents.session); wireNews({ webContents: contents }); });
}
function limitNews(ses) {
  const allowed = new Set(['fullscreen', 'clipboard-sanitized-write']);   // no camera, microphone, location or notifications
  ses.setPermissionRequestHandler((wc, permission, done) => done(allowed.has(permission)));
}
function openNews() {
  if (newsWin && !newsWin.isDestroyed()) { if (newsWin.isMinimized()) newsWin.restore(); newsWin.show(); newsWin.focus(); return; }
  const w = newsWin = new BrowserWindow(newsOptions({ ...newsBounds(), title: 'Live News - FinancialJuice' }));
  limitNews(w.webContents.session);
  wireNews(w);
  w.on('page-title-updated', e => e.preventDefault());
  w.on('close', () => { try { fs.writeFileSync(NEWS_FILE(), JSON.stringify(w.getNormalBounds())); } catch (e) { /* ignore */ } });
  w.on('closed', () => { newsWin = null; });
  w.webContents.on('did-fail-load', (e, code, desc, url, main) => {
    if (main && code !== -3) w.loadURL(loadingPage('Live News could not load. Check your internet, close this window and click Live News again.'));
  });
  w.loadURL(NEWS_URL).catch(() => {});
}

function loadingPage(msg) {
  return 'data:text/html;charset=utf-8,' + encodeURIComponent(`<html><body style="margin:0;background:#0b0f16;color:#9aa4b2;font:14px Segoe UI,sans-serif;display:flex;align-items:center;justify-content:center;height:100vh"><div style="text-align:center"><div style="font-size:18px;color:#e5e7eb;margin-bottom:8px">Nasdaq Dashboard</div>${msg}</div></body></html>`);
}

async function createWindow() {
  const s = loadState();
  win = new BrowserWindow(windowOptions({ x: s.x, y: s.y, width: s.width || 1600, height: s.height || 1000, title: 'Nasdaq Dashboard', show: false }));
  if (s.maximized) win.maximize();
  wireLinks(win);
  win.once('ready-to-show', () => win.show());
  win.on('close', saveState);
  win.on('closed', () => { win = null; if (newsWin && !newsWin.isDestroyed()) newsWin.close(); });   // closing the dashboard closes Live News too
  win.on('page-title-updated', e => { e.preventDefault(); win.setTitle('Nasdaq Dashboard'); });
  win.webContents.on('did-finish-load', () => showBanner());
  await win.loadURL(loadingPage('Starting the data feed…'));

  // pages that arrive within a few seconds are used right away
  const pages = Promise.race([updatePages(), new Promise(r => setTimeout(r, 8000))]);
  const { py, status } = await startProxies();
  await pages;
  if (!py && status.some(x => x.includes('Python not found'))) {
    dialog.showErrorBox('Nasdaq Dashboard', 'Python was not found, so the data feed could not start.\n\nThe dashboard will open with sample data.');
  }
  await showDashboard();
  setUpUpdater();
  checkApp();
  setInterval(() => { updatePages(); checkApp(); }, TEST_FEED ? 15e3 : 3600e3);   // and every hour while it stays open
  setInterval(reloadWhenQuiet, TEST_FEED ? 5e3 : 60e3);
}

/* ---------------- app lifecycle ---------------- */
if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (win) { if (win.isMinimized()) win.restore(); win.focus(); }
  });
  app.whenReady().then(createWindow);
  app.on('window-all-closed', () => app.quit());
  app.on('before-quit', () => { quitting = true; stopProxies(); });
}
