import test, { mock, beforeEach, afterEach } from 'node:test';
import assert from 'node:assert/strict';

const ID = 'mat-1';
let calls, pending, listeners, local, session, mode;

function store() {
  const m = new Map();
  return { getItem: k => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: k => m.delete(k), keys: () => [...m.keys()] };
}

function respond(body) {
  return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) };
}

function installEnv() {
  calls = []; pending = []; listeners = {}; mode = 'auto';
  local = store(); session = store();
  globalThis.localStorage = local;
  globalThis.sessionStorage = session;
  globalThis.window = { localStorage: local, sessionStorage: session, addEventListener: (n, f) => { (listeners[n] ||= []).push(f); }, removeEventListener() {} };
  globalThis.addEventListener = globalThis.window.addEventListener;
  globalThis.document = { addEventListener() {}, visibilityState: 'visible' };
  globalThis.fetch = (url, opts = {}) => {
    const call = { url, method: opts.method || 'GET', headers: opts.headers || {}, keepalive: !!opts.keepalive, body: opts.body ? JSON.parse(opts.body) : null, raw: opts.body || '' };
    calls.push(call);
    if (mode === 'offline') return Promise.reject(new TypeError('network'));
    if (mode === 'deferred') {
      return new Promise((resolve, reject) => { call.resolve = body => resolve(respond(body || { overwritten_other: false })); call.reject = reject; pending.push(call); });
    }
    if (mode === 'keepalive-too-big' && call.keepalive) return Promise.reject(new TypeError('keepalive body too large'));
    return Promise.resolve(respond({ overwritten_other: false, deleted: true }));
  };
}

beforeEach(() => { installEnv(); mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'] }); });
afterEach(() => { mock.timers.reset(); });

const settle = async () => { for (let i = 0; i < 5; i++) await new Promise(r => setImmediate(r)); };
const tick = async ms => { mock.timers.tick(ms); await settle(); };
const puts = () => calls.filter(c => c.method === 'PUT');
const dels = () => calls.filter(c => c.method === 'DELETE');

async function make(opts = {}) {
  const { createDraftSaver } = await import('../static/editor/draft.js');
  const state = { data: { body: 'a' }, states: [], base: 3 };
  const saver = createDraftSaver({
    materialId: ID,
    getBase: () => state.base,
    getData: () => state.data,
    onState: (s, at) => state.states.push(s),
    ...opts,
  });
  return { saver, state };
}

test('exports the saver, emergency helpers and the browser global', async () => {
  const mod = await import('../static/editor/draft.js');
  assert.equal(typeof mod.createDraftSaver, 'function');
  assert.equal(typeof mod.readEmergency, 'function');
  assert.equal(typeof mod.clearEmergency, 'function');
  assert.equal(typeof globalThis.window.WordDraft.createDraftSaver, 'function');
});

test('creating a saver and waiting does no network and no storage writes', async () => {
  await make();
  await tick(60000);
  assert.equal(calls.length, 0);
});

test('schedule with data equal to the baseline (null) is a no-op', async () => {
  const { saver, state } = await make();
  state.data = null;
  saver.schedule();
  await tick(30000);
  assert.equal(calls.length, 0);
  const { readEmergency } = await import('../static/editor/draft.js');
  assert.equal(readEmergency(ID), null);
});

test('debounces 2 s and PUTs endpoint, base revision, data and 16-char client id', async () => {
  const { saver, state } = await make();
  saver.schedule();
  await tick(1999);
  assert.equal(calls.length, 0);
  await tick(1);
  assert.equal(puts().length, 1);
  const c = puts()[0];
  assert.ok(c.url.endsWith('/api/materials/' + ID + '/draft'));
  assert.equal(c.body.base_revision, 3);
  assert.deepEqual(c.body.data, { body: 'a' });
  assert.match(c.body.client_id, /^[A-Za-z0-9_-]{16}$/);
  assert.equal(session.keys().some(k => session.getItem(k) === c.body.client_id), true);
  assert.ok(state.states.includes('saved'));
});

test('client id is stable across savers in one session', async () => {
  const a = await make();
  a.saver.schedule();
  await tick(2000);
  const b = await make();
  b.saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 2);
  assert.equal(puts()[0].body.client_id, puts()[1].body.client_id);
});

test('continuous typing is forced out by the 10 s hard deadline', async () => {
  const { saver, state } = await make();
  for (let i = 0; i < 6; i++) {
    state.data = { body: 'a' + i };
    saver.schedule();
    await tick(1500);
  }
  state.data = { body: 'a6' };
  saver.schedule();
  assert.equal(puts().length, 0);
  await tick(1000);
  assert.ok(puts().length >= 1);
  assert.equal(puts()[0].body.data.body, 'a6');
});

test('requests are serialized: second PUT waits for the in-flight one', async () => {
  mode = 'deferred';
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  state.data = { body: 'b' };
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  pending[0].resolve();
  await settle();
  await tick(0);
  assert.equal(puts().length, 2);
  assert.equal(puts()[1].body.data.body, 'b');
  pending[1].resolve();
  await settle();
});

test('stale ack does not confirm newer edits and keeps emergency until matching ack', async () => {
  mode = 'deferred';
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  state.data = { body: 'newer' };
  saver.schedule();
  assert.equal(readEmergency(ID).data.body, 'newer');
  pending[0].resolve();
  await settle();
  assert.equal(saver.confirmed(), false);
  assert.equal(readEmergency(ID).data.body, 'newer');
  await tick(2000);
  assert.equal(puts().length, 2);
  pending[1].resolve();
  await settle();
  assert.equal(saver.confirmed(), true);
  assert.equal(readEmergency(ID), null);
});

test('schedule writes the emergency copy synchronously; clearEmergency removes it', async () => {
  const { readEmergency, clearEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  state.data = { body: 'не потерять 🙂' };
  saver.schedule();
  const rec = readEmergency(ID);
  assert.equal(rec.data.body, 'не потерять 🙂');
  assert.equal(readEmergency('other-material'), null);
  clearEmergency(ID);
  assert.equal(readEmergency(ID), null);
});

test('readEmergency rejects corrupt or foreign records', async () => {
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver } = await make();
  saver.schedule();
  for (const k of local.keys()) local.setItem(k, '{not json');
  assert.equal(readEmergency(ID), null);
  for (const k of local.keys()) local.setItem(k, JSON.stringify({ materialId: 'someone-else', data: { body: 'x' } }));
  assert.equal(readEmergency(ID), null);
});

test('network failure reports offline, keeps emergency and retries every 10 s', async () => {
  mode = 'offline';
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  assert.ok(state.states.includes('offline'));
  assert.equal(saver.confirmed(), false);
  assert.notEqual(readEmergency(ID), null);
  const before = puts().length;
  mode = 'auto';
  await tick(10000);
  assert.ok(puts().length > before);
  assert.equal(state.states.at(-1), 'saved');
  assert.equal(saver.confirmed(), true);
  assert.equal(readEmergency(ID), null);
});

test('overwritten_other response reports other-window', async () => {
  mode = 'deferred';
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  pending[0].resolve({ overwritten_other: true });
  await settle();
  assert.ok(state.states.includes('other-window'));
});

test('undo back to baseline DELETEs the draft only when the server had one', async () => {
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  state.data = null;
  saver.schedule();
  await tick(2000);
  assert.equal(dels().length, 1);
  assert.ok(dels()[0].url.endsWith('/api/materials/' + ID + '/draft'));
});

test('DELETE carries the last seen draft stamp and kept_other is not treated as discarded', async () => {
  const { saver, state } = await make();
  const base = globalThis.fetch;
  globalThis.fetch = (url, opts = {}) => {
    if ((opts.method || 'GET') === 'PUT') { calls.push({ url, method: 'PUT', body: JSON.parse(opts.body), headers: opts.headers || {} }); return Promise.resolve(respond({ updated_at: 'T1' })); }
    if (opts.method === 'DELETE') { calls.push({ url, method: 'DELETE', body: JSON.parse(opts.body), headers: opts.headers || {} }); return Promise.resolve(respond({ deleted: false, kept_other: true })); }
    return base(url, opts);
  };
  saver.schedule();
  await tick(2000);
  const cid = puts()[0].body.client_id;
  state.data = null;
  saver.schedule();
  await tick(2000);
  assert.equal(dels().length, 1);
  assert.deepEqual(dels()[0].body, { seen: { client_id: cid, updated_at: 'T1' } });
  assert.equal(state.states.at(-1), 'other-window');
  saver.schedule();
  await tick(15000);
  assert.equal(dels().length, 1);
});

test('setSeen overrides the stamp; unseen window sends a never-matching stamp', async () => {
  const { saver, state } = await make();
  assert.deepEqual(saver.seen(), { client_id: saver.seen().client_id, updated_at: '' });
  saver.setSeen({ client_id: 'other', updated_at: 'T9' });
  assert.deepEqual(saver.seen(), { client_id: 'other', updated_at: 'T9' });
});

test('edit then undo before any PUT sends no DELETE and no PUT', async () => {
  const { saver, state } = await make();
  saver.schedule();
  state.data = null;
  saver.schedule();
  await tick(15000);
  assert.equal(calls.length, 0);
});

test('acknowledge() marks a restored server snapshot as saved, without network', async () => {
  const { saver, state } = await make();
  state.data = { body: 'restored' };
  saver.acknowledge();
  assert.equal(saver.confirmed(), true);
  await tick(15000);
  assert.equal(calls.length, 0);
  state.data = null;
  saver.schedule();
  await tick(2000);
  assert.equal(dels().length, 1);
});

test('flush sends immediately; keepalive flag is passed through', async () => {
  const { saver } = await make();
  saver.schedule();
  await saver.flush({ keepalive: true });
  assert.equal(puts().length, 1);
  assert.equal(puts()[0].keepalive, true);
});

test('pagehide triggers a keepalive flush of pending text', async () => {
  const { saver } = await make();
  saver.schedule();
  assert.ok(listeners.pagehide && listeners.pagehide.length > 0);
  listeners.pagehide.forEach(f => f({}));
  await settle();
  assert.equal(puts().length, 1);
  assert.equal(puts()[0].keepalive, true);
});

test('keepalive body over 64 KiB may fail; emergency copy is retained', async () => {
  mode = 'keepalive-too-big';
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  state.data = { body: 'я'.repeat(70000) };
  saver.schedule();
  await saver.flush({ keepalive: true });
  assert.equal(saver.confirmed(), false);
  assert.equal(readEmergency(ID).data.body.length, 70000);
});

test('cancel() drops a scheduled write', async () => {
  const { saver } = await make();
  saver.schedule();
  await saver.cancel();
  await tick(30000);
  assert.equal(calls.length, 0);
});

test('cancel() waits for the in-flight PUT so a draft cannot resurrect after explicit save', async () => {
  mode = 'deferred';
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  state.data = { body: 'more' };
  saver.schedule();
  let done = false;
  const p = saver.cancel().then(() => { done = true; });
  await settle();
  assert.equal(done, false);
  pending[0].resolve();
  await p;
  assert.equal(done, true);
  await tick(30000);
  assert.equal(puts().length, 1);
});

test('auth token comes only from sessionStorage', async () => {
  local.setItem('token', 'LOCAL-SECRET');
  local.setItem('editorial.session', 'LOCAL-SECRET');
  const { saver } = await make();
  saver.schedule();
  await tick(2000);
  assert.equal(JSON.stringify(puts()[0].headers).includes('LOCAL-SECRET'), false);
});

test('only X-Editorial-Session header carries the token, no Authorization', async () => {
  session.setItem('editorial_session', 'tok');
  const { saver } = await make();
  saver.schedule();
  await tick(2000);
  const h = puts()[0].headers;
  assert.equal(h['X-Editorial-Session'], 'tok');
  assert.equal(Object.keys(h).some(k => k.toLowerCase() === 'authorization'), false);
});

test('emergency record has the exact contract', async () => {
  const { saver } = await make();
  saver.schedule();
  const raw = JSON.parse(local.getItem(local.keys()[0]));
  assert.deepEqual(Object.keys(raw).sort(), ['base_revision', 'client_id', 'data', 'materialId', 'updated_at']);
  assert.match(raw.client_id, /^[A-Za-z0-9_-]{16}$/);
  assert.equal(raw.materialId, ID);
  assert.equal(raw.base_revision, 3);
  assert.equal(new Date(raw.updated_at).toISOString(), raw.updated_at);
  assert.deepEqual(raw.data, { body: 'a' });
});

test('valid tombstone with data null is readable and keeps base', async () => {
  mode = 'offline';
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  saver.acknowledge();
  state.data = null;
  saver.schedule();
  const rec = readEmergency(ID);
  assert.notEqual(rec, null);
  assert.equal(rec.data, null);
  assert.equal(rec.base_revision, 3);
});

test('malformed emergency records are ignored, sparse data is accepted', async () => {
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver } = await make();
  saver.schedule();
  const k = local.keys()[0];
  const good = { materialId: ID, client_id: session.getItem('editorial_client_id'), base_revision: 2, updated_at: '2024-01-01T00:00:00.000Z', data: { body: 'x' } };
  local.setItem(k, JSON.stringify(good));
  assert.notEqual(readEmergency(ID), null);
  const bads = [{ base_revision: 0 }, { base_revision: 1.5 }, { base_revision: '2' }, { updated_at: 'nope' }, { updated_at: 5 }, { data: { evil: 1 } }, { data: { category: 'bogus' } }, { data: { subtitle: 'x' } }, { client_id: 'short' }, { data: { body: 5 } }, { data: [] }, { data: 'x' }];
  for (const b of bads) {
    local.setItem(k, JSON.stringify({ ...good, ...b }));
    assert.equal(readEmergency(ID), null);
  }
});

test('stale ack leaves last state pending and keeps emergency', async () => {
  mode = 'deferred';
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  state.data = { body: 'newer' };
  saver.schedule();
  pending[0].resolve();
  await settle();
  assert.equal(state.states.at(-1), 'pending');
  assert.equal(readEmergency(ID).data.body, 'newer');
});

test('changed base with same data PUTs again', async () => {
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  state.base = 4;
  assert.equal(saver.confirmed(), false);
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 2);
  assert.equal(puts()[1].body.base_revision, 4);
});

test('real metadata fields (angle, kk_body, en_body, review_base, category) round trip through emergency', async () => {
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  state.data = { title: 'T', angle: 'A', category: 'life', body: 'б', kk_body: 'қазақша', en_body: 'english', review_base: null };
  saver.schedule();
  assert.deepEqual(readEmergency(ID).data, state.data);
});

test('PUT rejected after dispatch then undo to baseline still DELETEs remote', async () => {
  mode = 'deferred';
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  pending[0].reject(new TypeError('net'));
  await settle();
  state.data = null;
  mode = 'auto';
  saver.schedule();
  await tick(2000);
  assert.equal(dels().length, 1);
});

test('failed DELETE keeps tombstone and retries until acknowledged', async () => {
  const { readEmergency } = await import('../static/editor/draft.js');
  const { saver, state } = await make();
  saver.schedule();
  await tick(2000);
  state.data = null;
  mode = 'offline';
  saver.schedule();
  await tick(2000);
  assert.equal(dels().length, 1);
  assert.equal(readEmergency(ID).data, null);
  mode = 'auto';
  await tick(10000);
  assert.equal(dels().length, 2);
  assert.equal(readEmergency(ID), null);
});

test('late ack from window A does not delete window B emergency copy', async () => {
  mode = 'deferred';
  const { readEmergency } = await import('../static/editor/draft.js');
  session.setItem('editorial_client_id', 'AAAAAAAAAAAAAAAA');
  const a = await make();
  a.saver.schedule();
  await tick(2000);
  assert.equal(puts().length, 1);
  session.setItem('editorial_client_id', 'BBBBBBBBBBBBBBBB');
  const b = await make();
  b.state.data = { body: 'b' };
  b.saver.schedule();
  assert.equal(local.keys().length, 2);
  pending[0].resolve();
  await settle();
  assert.equal(readEmergency(ID).data.body, 'b');
  await tick(2000);
  assert.equal(puts().length, 2);
  assert.equal(puts()[1].body.client_id, 'BBBBBBBBBBBBBBBB');
  pending[1].resolve();
  await settle();
  assert.equal(readEmergency(ID), null);
});

test('guarded clearEmergency removes matching record of another client only', async () => {
  const { readEmergency, clearEmergency } = await import('../static/editor/draft.js');
  session.setItem('editorial_client_id', 'AAAAAAAAAAAAAAAA');
  const a = await make();
  a.saver.schedule();
  const recA = readEmergency(ID);
  session.setItem('editorial_client_id', 'BBBBBBBBBBBBBBBB');
  clearEmergency(ID, recA);
  assert.equal(readEmergency(ID), null);
  a.state.data = { body: 'newer' };
  await tick(5);
  a.saver.schedule();
  const newer = readEmergency(ID);
  assert.equal(newer.data.body, 'newer');
  clearEmergency(ID, recA);
  assert.equal(readEmergency(ID).data.body, 'newer');
});

test('clearEmergency clears only the current client record', async () => {
  const { readEmergency, clearEmergency } = await import('../static/editor/draft.js');
  session.setItem('editorial_client_id', 'AAAAAAAAAAAAAAAA');
  const a = await make();
  a.saver.schedule();
  await tick(1);
  session.setItem('editorial_client_id', 'BBBBBBBBBBBBBBBB');
  const b = await make();
  b.state.data = { body: 'b' };
  b.saver.schedule();
  assert.equal(readEmergency(ID).data.body, 'b');
  clearEmergency(ID);
  assert.equal(readEmergency(ID).data.body, 'a');
});


test('remember after cancellation stages latest text without requests or timers', async () => {
  const { saver, state } = await make();
  saver.schedule();
  await saver.cancel();
  state.data = { body: 'new text while version save is pending' };
  saver.remember();
  const { readEmergency } = await import('../static/editor/draft.js');
  assert.deepEqual(readEmergency(ID).data, state.data);
  await tick(30000);
  assert.equal(calls.length, 0);
});


test('DELETE uses a JSON object for the server mutation contract', async () => {
  const { saver, state } = await make();
  saver.schedule();await tick(2000);
  state.data = null;saver.schedule();await tick(2000);
  assert.equal(dels().length, 1);
  assert.deepEqual(Object.keys(dels()[0].body), ['seen']);
  assert.deepEqual(Object.keys(dels()[0].body.seen).sort(), ['client_id', 'updated_at']);
  assert.equal(dels()[0].headers['Content-Type'], 'application/json');
});
