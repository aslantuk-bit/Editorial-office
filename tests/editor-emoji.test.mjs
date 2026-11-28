import assert from 'node:assert/strict';
import test from 'node:test';

const loadEmoji = () => import('../static/editor/emoji.js');
const KEY = 'editorial.emoji.recent';

function withStorage(t, descriptor) {
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, ...descriptor });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else delete globalThis.localStorage;
  });
}

function memoryStorage(t, initial) {
  const data = new Map(initial === undefined ? [] : [[KEY, initial]]);
  withStorage(t, {
    value: {
      getItem: (key) => data.get(key) ?? null,
      setItem: (key, value) => data.set(key, value)
    }
  });
  return data;
}

test('recent emoji are persisted newest first without duplicates', async (t) => {
  const { recentEmoji, pushRecent } = await loadEmoji();
  const data = memoryStorage(t);

  assert.deepEqual(recentEmoji(), []);
  pushRecent('👍');
  pushRecent('👩‍⚖️');
  pushRecent('👍');

  assert.deepEqual(JSON.parse(data.get(KEY)), ['👍', '👩‍⚖️']);
  assert.deepEqual(recentEmoji(), ['👍', '👩‍⚖️']);
});

test('the recent list retains only the 24 most recent choices', async (t) => {
  const { EMOJI_GROUPS, recentEmoji, pushRecent } = await loadEmoji();
  const otherChoices = EMOJI_GROUPS[0].items.filter((item) => item !== '👍').slice(0, 23);
  memoryStorage(t, JSON.stringify([...otherChoices, '👍']));

  pushRecent('👩‍⚖️');

  const result = recentEmoji();
  assert.equal(result.length, 24);
  assert.equal(result[0], '👩‍⚖️');
  assert.equal(result.at(-1), otherChoices.at(-1));
  assert.ok(!result.includes('👍'));
});

test('malformed storage can recover and non-emoji values are discarded', async (t) => {
  const { recentEmoji, pushRecent } = await loadEmoji();
  const data = memoryStorage(t, '{');

  assert.deepEqual(recentEmoji(), []);
  pushRecent('🇰🇿');
  assert.deepEqual(recentEmoji(), ['🇰🇿']);

  data.set(KEY, JSON.stringify([null, '🇺🇳', { item: '👍' }, '<b>👍</b>', '🇺🇳', '👩‍⚖️']));
  assert.deepEqual(recentEmoji(), ['🇺🇳', '👩‍⚖️']);
  data.set(KEY, '{"recent":["👍"]}');
  assert.deepEqual(recentEmoji(), []);
});

test('security and quota errors do not prevent using the picker', async (t) => {
  const { recentEmoji, pushRecent } = await loadEmoji();
  await t.test('blocked access', (subtest) => {
    withStorage(subtest, { get() { throw new DOMException('Blocked', 'SecurityError'); } });
    assert.deepEqual(recentEmoji(), []);
    assert.doesNotThrow(() => pushRecent('👍'));
  });
  await t.test('blocked writes', (subtest) => {
    withStorage(subtest, {
      value: {
        getItem: () => '["👍"]',
        setItem() { throw new DOMException('Full', 'QuotaExceededError'); }
      }
    });
    assert.doesNotThrow(() => pushRecent('👩‍⚖️'));
    assert.deepEqual(recentEmoji(), ['👍']);
  });
});
