// Looks inside the running Mac app: is the dashboard loaded, with real prices? Saves a picture of it.
import fs from 'fs';
const out = process.argv[2];
const page = JSON.parse(fs.readFileSync(out + '/windows.json', 'utf8')).find(t => /ndx-breadth-dashboard/.test(t.url));
if (!page) { console.log('no dashboard window'); process.exit(1); }
const ws = new WebSocket(page.webSocketDebuggerUrl); await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
let n = 0; const waiting = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (waiting.has(m.id)) { waiting.get(m.id)(m.result); waiting.delete(m.id); } };
const call = (method, params = {}) => new Promise(ok => { waiting.set(++n, ok); ws.send(JSON.stringify({ id: n, method, params })); });
const run = async js => (await call('Runtime.evaluate', { expression: js, returnByValue: true, awaitPromise: true })).result.value;
let s;
for (let i = 0; i < 20; i++) {   // a first start downloads every chart, so give it time
  s = await run(`({source: S.source, bars: Object.keys(S.daily || {}).length, brief: !!S.brief, econ: document.querySelectorAll('#sec-econ tr.nc').length, bridge: !!window.nqUpdate, top: document.body.innerText.slice(0, 300)})`);
  if (s && s.source === 'yahoo' && s.econ >= 10 && s.brief && !/loading/i.test(s.top)) break;
  await new Promise(r => setTimeout(r, 5000));
}
console.log(JSON.stringify(s, null, 1));
console.log('update check:', JSON.stringify(await run('window.nqUpdate.check()')));
const shot = await call('Page.captureScreenshot', { format: 'png' });
fs.writeFileSync(out + '/dashboard.png', Buffer.from(shot.data, 'base64'));
ws.close();
process.exit(s && s.source === 'yahoo' && s.econ >= 10 && s.bridge ? 0 : 1);
