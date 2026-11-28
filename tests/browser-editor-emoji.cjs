const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const readline = require('node:readline/promises');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE||'playwright');

const ED = '#body-input';
const KEY = 'editorial.emoji.recent';

async function placeCursor(page, paragraph) {
  await page.locator(paragraph).evaluate((node) => {
    document.querySelector('#body-input').focus();
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(node);
    range.collapse(false);
    selection.removeAllRanges();
    selection.addRange(range);
  });
}

(async () => {
  const server = spawn('python3', ['-u', 'tests/ui_fixture_server.py'], { stdio: ['ignore', 'pipe', 'inherit'] });
  let browser;
  try {
    const lines = readline.createInterface({ input: server.stdout });
    const { value: first } = await lines[Symbol.asyncIterator]().next();
    lines.close();
    const fixture = JSON.parse(first);
    const base = 'http://127.0.0.1:' + fixture.port;
    browser = await chromium.launch({
      executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
      headless: true
    });
    const context = await browser.newContext({
      viewport: { width: 1440, height: 1000 },
      extraHTTPHeaders: { 'X-Editorial-Session': fixture.token }
    });
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    await context.route('**/*', (route) => {
      if (new URL(route.request().url()).origin === base) return route.continue();
      errors.push('Unexpected external request: ' + route.request().url());
      return route.abort();
    });
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('console', (message) => {
      if (message.text().includes('Content Security Policy')) errors.push(message.text());
    });

    async function api(route, method = 'GET', data) {
      const response = await context.request.fetch(base + route, { method, data });
      assert.ok(response.ok(), route + ' returned ' + response.status());
      return response.json();
    }

    async function openMaterial(material) {
      await page.locator('[data-open="' + material.id + '"]').click();
      await page.waitForFunction((body) => window.WordEditor?.getTexts().body === body, material.body);
    }

    const created = await api('/api/materials', 'POST', {
      title: 'Проверка смайлов', category: 'life', body: 'Привет'
    });
    const rich = await api('/api/materials/' + created.id, 'PATCH', {
      revision: created.revision, changes: { kk_body: 'Сәлем' }
    });
    const plain = await api('/api/materials', 'POST', {
      title: 'Смайлы без форматирования', category: 'life', body: 'a\n\n\nb'
    });
    await page.goto(base + '/#access=' + fixture.token);
    await openMaterial(rich);

    const button = (name) => page.getByRole('button', { name, exact: true });
    const trigger = button('Смайлы');
    const popup = page.getByRole('dialog', { name: 'Смайлы' });
    const recent = popup.getByRole('group', { name: 'Недавние' });
    const choose = (group, emoji) => popup.getByRole('group', { name: group }).getByRole('button', { name: emoji, exact: true });
    const texts = () => page.evaluate(() => window.WordEditor.getTexts());
    const focused = () => page.locator(ED).evaluate((node) => node === document.activeElement);

    assert.equal(await trigger.count(), 1, 'toolbar has a Смайлы button');
    await placeCursor(page, ED + ' p');
    await trigger.click();
    await choose('Жесты и люди', '👍').click();
    assert.equal((await texts()).body, 'Привет👍');
    assert.equal(await focused(), true);
    assert.equal(await popup.isVisible(), false);
    await button('Сохранить').click();
    await page.waitForFunction(() => !window.WordEditor.isDirty());
    assert.equal((await api('/api/materials/' + rich.id)).body, 'Привет👍');

    await page.evaluate((key) => {
      const entries = JSON.parse(localStorage.getItem(key));
      localStorage.setItem(key, JSON.stringify(['<img src=x>', '<svg onload="window.injected=1">', ...entries]));
    }, KEY);
    await trigger.click();
    assert.equal(await recent.getByRole('button').first().textContent(), '👍');
    assert.equal(await popup.locator('img, svg').count(), 0);
    assert.equal(await page.evaluate(() => window.injected), undefined);
    await page.keyboard.press('Escape');
    assert.equal(await popup.isVisible(), false);
    await trigger.click();
    await page.locator('#title-input').click();
    assert.equal(await popup.isVisible(), false);

    await trigger.click();
    const staleChoice = await choose('Жесты и люди', '👍').elementHandle();
    await page.evaluate(() => window.WordEditor.setReadOnly(true));
    assert.equal(await trigger.isDisabled(), true);
    assert.equal(await popup.isVisible(), false);
    await staleChoice.evaluate((node) => node.click());
    assert.equal((await texts()).body, 'Привет👍');
    await page.evaluate(() => window.WordEditor.setReadOnly(false));

    await trigger.click();
    const oldLanguageChoice = await choose('Жесты и люди', '👍').elementHandle();
    await page.evaluate(() => window.WordEditor.switchLanguage('kk'));
    assert.equal(await popup.isVisible(), false);
    await oldLanguageChoice.evaluate((node) => node.click());
    assert.deepEqual(await texts(), { body: 'Привет👍', kk_body: 'Сәлем', en_body: '' });
    await page.evaluate(() => window.WordEditor.switchLanguage('ru'));

    await trigger.click();
    const oldMaterialChoice = await choose('Жесты и люди', '👍').elementHandle();
    await openMaterial(plain);
    assert.equal(await popup.isVisible(), false);
    await oldMaterialChoice.evaluate((node) => node.click());
    assert.equal((await texts()).body, plain.body);

    assert.equal(await button('Жирный').isDisabled(), true);
    assert.equal(await trigger.isEnabled(), true);
    await page.setViewportSize({ width: 320, height: 800 });
    await placeCursor(page, ED + ' p:last-child');
    await trigger.click();
    const bounds = await popup.boundingBox();
    assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= 320, 'picker fits a narrow viewport');
    assert.ok(bounds.y >= 0 && bounds.y + bounds.height <= 800, 'picker fits above or below the toolbar');
    await choose('Жесты и люди', '👩‍⚖️').click();
    assert.equal((await texts()).body, 'a\n\n\nb👩‍⚖️');
    assert.equal(await focused(), true);
    await button('Отменить').click();
    assert.equal((await texts()).body, plain.body);
    await button('Повторить').click();
    assert.equal((await texts()).body, 'a\n\n\nb👩‍⚖️');
    assert.deepEqual(errors, []);
    console.log('PASS emoji insertion, persistence, context transitions and plain-mode history');
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
