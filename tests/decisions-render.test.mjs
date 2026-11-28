import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

function load() {
  const window = {};
  vm.runInNewContext(readFileSync(new URL('../static/decisions.js', import.meta.url), 'utf8'), { window, String });
  return window.Decisions;
}
const items = [
  { id: 'remark:r1', kind: 'remark_opinion', text: 'Первое', detail: '', actions: ['opinion'], blocking: true },
  { id: 'remark:r2', kind: 'remark_opinion', text: 'Второе', detail: '', actions: ['opinion'], blocking: true },
  { id: 'russian', kind: 'russian', text: 'Проверьте замену в русском тексте и примите её.', detail: '', actions: ['accept'], blocking: true },
];

test('approved material shows items read-only: no buttons and no bulk action', () => {
  const box = { hidden: true, innerHTML: '' };
  load().render(box, { status: 'approved', decision_items: items });
  assert.match(box.innerHTML, /Первое/);
  assert.doesNotMatch(box.innerHTML, /<button/);
  assert.doesNotMatch(box.innerHTML, /Всё это моё мнение/);
});

test('open material keeps buttons and labels the Russian acceptance', () => {
  const box = { hidden: true, innerHTML: '' };
  load().render(box, { status: 'blocked', decision_items: items });
  assert.match(box.innerHTML, /Всё это моё мнение/);
  assert.match(box.innerHTML, /Принять замену в русском тексте/);
  assert.doesNotMatch(box.innerHTML, /Принять казахский и английский перевод/);
});
