const PFX = 'editorial.draft.emergency.';
const CATS = ['life', 'technology', 'workflow', 'institutions'];
let memClient = null;

function store(kind) {
  try { const w = globalThis.window; return (w && w[kind]) || globalThis[kind] || null; } catch (e) { return null; }
}

function fp(d, b) { return d === undefined || d === null ? 'null' : JSON.stringify([b, d]); }
function efp(d, b) { return JSON.stringify([b, d === undefined ? null : d]); }

function clientId() {
  const re = /^[A-Za-z0-9_-]{16}$/;
  const s = store('sessionStorage');
  try { const v = s && s.getItem('editorial_client_id'); if (v && re.test(v)) return v; } catch (e) {}
  const ch = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-';
  let id = '';
  const arr = new Uint8Array(16);
  try { globalThis.crypto.getRandomValues(arr); } catch (e) { for (let i = 0; i < 16; i++) arr[i] = Math.floor(Math.random() * 256); }
  for (let i = 0; i < 16; i++) id += ch[arr[i] % 64];
  try { if (s) { s.setItem('editorial_client_id', id); return id; } } catch (e) {}
  if (!memClient) memClient = id;
  return memClient;
}

function authHeaders() {
  const h = { 'Content-Type': 'application/json' };
  try {
    const s = store('sessionStorage');
    const t = s && s.getItem('editorial_session');
    if (t) h['X-Editorial-Session'] = t;
  } catch (e) {}
  return h;
}

const FIELDS = { title: 's', angle: 's', category: 's', body: 's', kk_body: 's', en_body: 's', review_base: 'n' };

function validRec(r, id) {
  if (!r || typeof r !== 'object' || Array.isArray(r)) return false;
  if (r.materialId !== id) return false;
  if (typeof r.client_id !== 'string' || !/^[A-Za-z0-9_-]{16}$/.test(r.client_id)) return false;
  if (!Number.isInteger(r.base_revision) || r.base_revision < 1) return false;
  if (typeof r.updated_at !== 'string' || isNaN(Date.parse(r.updated_at))) return false;
  const d = r.data;
  if (d === null) return true;
  if (!d || typeof d !== 'object' || Array.isArray(d)) return false;
  for (const k of Object.keys(d)) {
    if (!Object.prototype.hasOwnProperty.call(FIELDS, k)) return false;
    const v = d[k], t = FIELDS[k];
    if (t === 's' && typeof v !== 'string') return false;
    if (t === 'n' && v !== null && (typeof v !== 'object' || Array.isArray(v) ||
        !Object.entries(v).every(([key, text]) => ['body', 'kk_body', 'en_body'].includes(key) && typeof text === 'string'))) return false;
    if (k === 'category' && CATS.indexOf(v) < 0) return false;
  }
  return true;
}

function listKeys(s) {
  try {
    if (typeof s.keys === 'function') return Array.from(s.keys());
    const out = [];
    for (let i = 0; i < s.length; i++) { const k = s.key(i); if (k !== null && k !== undefined) out.push(k); }
    return out;
  } catch (e) { return []; }
}

function ownKey(id, cid) { return PFX + id + '.' + cid; }

function readEmergency(id) {
  try {
    const s = store('localStorage');
    if (!s) return null;
    const pre = PFX + id + '.';
    let best = null, bestT = -Infinity;
    for (const k of listKeys(s)) {
      if (typeof k !== 'string' || k.indexOf(pre) !== 0) continue;
      try {
        const raw = s.getItem(k);
        if (!raw) continue;
        const rec = JSON.parse(raw);
        if (!validRec(rec, id) || k !== pre + rec.client_id) continue;
        const t = Date.parse(rec.updated_at);
        if (t >= bestT) { best = rec; bestT = t; }
      } catch (e) {}
    }
    return best;
  } catch (e) { return null; }
}

function clearEmergency(id, record) {
  try {
    const s = store('localStorage');
    if (!s) return;
    if (record === undefined || record === null) { s.removeItem(ownKey(id, clientId())); return; }
    if (!validRec(record, id)) return;
    const k = ownKey(id, record.client_id);
    const raw = s.getItem(k);
    if (!raw) return;
    const cur = JSON.parse(raw);
    if (!validRec(cur, id)) return;
    if (cur.materialId === record.materialId && cur.client_id === record.client_id && cur.base_revision === record.base_revision && cur.updated_at === record.updated_at && efp(cur.data, cur.base_revision) === efp(record.data, record.base_revision)) s.removeItem(k);
  } catch (e) {}
}

function clearOwn(id, cid, data, base) {
  try {
    const s = store('localStorage');
    if (!s) return;
    const k = ownKey(id, cid);
    const raw = s.getItem(k);
    if (!raw) return;
    const rec = JSON.parse(raw);
    if (validRec(rec, id) && efp(rec.data, rec.base_revision) === efp(data, base)) s.removeItem(k);
  } catch (e) {}
}

function dropOwn(id, cid) {
  try { const s = store('localStorage'); if (s) s.removeItem(ownKey(id, cid)); } catch (e) {}
}

function writeEmergency(id, cid, base, data) {
  try {
    const s = store('localStorage');
    if (!s) return;
    const rec = { materialId: id, client_id: cid, base_revision: base, updated_at: new Date().toISOString(), data: data };
    s.setItem(ownKey(id, cid), JSON.stringify(rec));
  } catch (e) {}
}

function createDraftSaver(opts) {
  const id = opts.materialId;
  const cid = clientId();
  const url = '/api/materials/' + encodeURIComponent(id) + '/draft';
  const norm = (d) => (d === undefined ? null : d);
  let confirmedFp = fp(null);
  let serverHasDraft = false, cancelled = false, seen = null;
  const seenBody = () => ({ client_id: seen ? seen.client_id : cid, updated_at: seen ? seen.updated_at : '' });
  let debounceT = null, deadlineT = null, retryT = null;
  let chain = Promise.resolve();

  function state(s, at) { try { if (opts.onState) opts.onState(s, at); } catch (e) {} }
  function clearTimers() {
    if (debounceT) clearTimeout(debounceT);
    if (deadlineT) clearTimeout(deadlineT);
    if (retryT) clearTimeout(retryT);
    debounceT = deadlineT = retryT = null;
  }
  function retry() {
    if (cancelled) return;
    if (retryT) clearTimeout(retryT);
    retryT = setTimeout(() => { retryT = null; send(false); }, 10000);
  }
  function request(method, body, keepalive) {
    const o = { method: method, headers: authHeaders() };
    if (body !== null) o.body = JSON.stringify(body);
    if (keepalive) o.keepalive = true;
    return globalThis.fetch(url, o);
  }
  async function doSend(keep) {
    if (cancelled) return;
    const data = norm(opts.getData());
    const base = opts.getBase();
    const f = fp(data, base);
    const isDel = data === null;
    if (isDel) {
      if (!serverHasDraft) { confirmedFp = f; clearOwn(id, cid, data, base); return; }
    } else if (f === confirmedFp) return;
    if (!isDel) serverHasDraft = true;
    let ok = false, body = {};
    try {
      const res = await request(isDel ? 'DELETE' : 'PUT', isDel ? { seen: seenBody() } : { base_revision: base, data: data, client_id: cid }, keep);
      if (res && res.ok) { ok = true; try { body = (await res.json()) || {}; } catch (e) { body = {}; } }
    } catch (e) { ok = false; }
    if (!ok) { state('offline'); retry(); return; }
    if (isDel && body.kept_other) {
      serverHasDraft = false; seen = null; confirmedFp = f; clearOwn(id, cid, data, base);
      if (!cancelled) state('other-window', undefined);
      return;
    }
    serverHasDraft = !isDel;
    if (isDel) seen = null; else if (body.updated_at) seen = { client_id: body.client_id || cid, updated_at: body.updated_at };
    confirmedFp = f;
    clearOwn(id, cid, data, base);
    const current = fp(norm(opts.getData()), opts.getBase()) === f;
    if (current && !cancelled) state(body.overwritten_other ? 'other-window' : 'saved', body.updated_at);
  }
  function send(keep) {
    clearTimers();
    chain = chain.then(() => doSend(keep)).catch(() => {});
    return chain;
  }
  function needsSend(data) {
    return fp(data, opts.getBase()) !== confirmedFp || (data === null && serverHasDraft);
  }

  const onHide = () => { if (!cancelled) send(true); };
  try { const w = globalThis.window; if (w && w.addEventListener) w.addEventListener('pagehide', onHide); } catch (e) {}

  return {
    schedule() {
      if (cancelled) return;
      const data = norm(opts.getData());
      if (!needsSend(data)) { clearTimers(); dropOwn(id, cid); return; }
      writeEmergency(id, cid, opts.getBase(), data);
      state('pending');
      if (debounceT) clearTimeout(debounceT);
      debounceT = setTimeout(() => { debounceT = null; send(false); }, 2000);
      if (!deadlineT) deadlineT = setTimeout(() => { deadlineT = null; send(false); }, 10000);
    },
    flush(o) { if (cancelled) return Promise.resolve(); return send(!!(o && o.keepalive)); },
    remember() { writeEmergency(id, cid, opts.getBase(), norm(opts.getData())); },
    async cancel() {
      cancelled = true;
      clearTimers();
      try { const w = globalThis.window; if (w && w.removeEventListener) w.removeEventListener('pagehide', onHide); } catch (e) {}
      await chain;
    },
    acknowledge() {
      const data = norm(opts.getData());
      const base = opts.getBase();
      confirmedFp = fp(data, base);
      serverHasDraft = true;
      clearTimers();
      clearOwn(id, cid, data, base);
    },
    seen() { return seenBody(); },
    setSeen(d) { if (d && typeof d.client_id === 'string' && typeof d.updated_at === 'string') seen = { client_id: d.client_id, updated_at: d.updated_at }; },
    confirmed() {
      const data = norm(opts.getData());
      return !needsSend(data);
    }
  };
}

const api = { createDraftSaver: createDraftSaver, readEmergency: readEmergency, clearEmergency: clearEmergency };
try {
  const w = globalThis.window;
  if (w) {
    w.WordDraft = api;
    if (typeof w.dispatchEvent === 'function' && typeof CustomEvent === 'function') w.dispatchEvent(new CustomEvent('word-draft-ready'));
  }
} catch (e) {}

export { createDraftSaver, readEmergency, clearEmergency };
