const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const readline = require('node:readline/promises');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE||'playwright');

const MOD = process.platform === 'darwin' ? 'Meta' : 'Control';
const ED = '#body-input';
const T = 10000;
const fallbackNote = 'Текст открыт без оформления, чтобы ничего не изменилось';
const html = fs.readFileSync(path.join(__dirname, 'fixtures', 'word-clipboard.html'), 'utf8');

function paste(page, formats) {
  return page.locator(ED).evaluate((editor, values) => {
    const clipboardData = new DataTransfer();
    for (const [type, value] of Object.entries(values)) clipboardData.setData(type, value);
    editor.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true }));
  }, formats);
}

async function pasteWithoutFormatting(page, formats) {
  await page.keyboard.down(MOD);
  await page.keyboard.down('Shift');
  await page.keyboard.down('v');
  await paste(page, formats);
  await page.keyboard.up('v');
  await page.keyboard.up('Shift');
  await page.keyboard.up(MOD);
}

function selectText(page, selector, collapse) {
  return page.locator(selector).evaluate((element, edge) => {
    document.querySelector('#body-input').focus();
    const range = document.createRange();
    range.selectNodeContents(element);
    if (edge) range.collapse(edge === 'start');
    window.getSelection().removeAllRanges();
    window.getSelection().addRange(range);
  }, collapse);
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
    page.setDefaultTimeout(T);
    const errors = [];
    await context.route('https://clipboard.invalid/**', (route) => {
      errors.push('Unexpected clipboard resource request');
      return route.abort();
    });
    page.on('pageerror', (error) => errors.push(error.message));
    page.on('dialog', (dialog) => dialog.accept());
    page.on('console', (message) => {
      if (message.text().includes('Content Security Policy')) errors.push(message.text());
    });

    async function api(route, method = 'GET', data) {
      const response = await context.request.fetch(base + route, { method, data });
      assert.ok(response.ok(), route + ' returned ' + response.status());
      return response.json();
    }

    async function makeMaterial(title, body) {
      return api('/api/materials', 'POST', { title, category: 'life', body });
    }

    async function openMaterial(material) {
      await page.locator('[data-open="' + material.id + '"]').click();
      await page.waitForFunction((body) => (
        document.querySelector('#body-input') && window.WordEditor.getTexts().body === body
      ), material.body, { timeout: T });
    }

    const body = () => page.evaluate(() => window.WordEditor.getTexts().body);
    const button = (name) => page.getByRole('button', { name, exact: true });
    const title = page.locator('#title-input');
    const angle = page.locator('#angle-input');
    const format = page.getByRole('combobox', { name: 'Стиль абзаца' });
    const bold = button('Жирный');

    const rich = await makeMaterial('Проверка форматирования', 'Первый абзац.');
    const word = await makeMaterial('Проверка вставки Word', '');
    const images = await makeMaterial('Проверка вставки изображения', 'Оригинал');
    const plainHeading = await makeMaterial('Простой текст в заголовке', '## Начало');
    const richHeading = await makeMaterial('Текст Word в заголовке', '## Начало');
    const plain = await makeMaterial('Проверка исходного текста', 'a\n\n\nb');
    const percentage = await makeMaterial('Оформление знака', 'Тариф вырос на 5%');
    const typedPercentage = await makeMaterial('Набор знака', 'Тариф5');
    const crlf = await makeMaterial('Проверка истории формата', 'первая\r\n\r\nвторая\r\n');
    await page.goto(base + '/#access=' + fixture.token);
    await openMaterial(rich);

    const originalTitle = await title.elementHandle();
    const originalAngle = await angle.elementHandle();
    await selectText(page, ED + ' p', 'end');
    await page.keyboard.press('Enter');
    await page.keyboard.press(MOD + '+b');
    await page.keyboard.insertText('жирно');
    assert.equal(await body(), 'Первый абзац.\n\n**жирно**');
    assert.equal(await bold.getAttribute('aria-pressed'), 'true');

    await format.selectOption({ label: 'Заголовок' });
    assert.equal(await page.locator(ED + ' h2').textContent(), 'жирно');
    await page.keyboard.press('Shift+Enter');
    await page.keyboard.insertText('пункт');
    assert.equal(await page.locator(ED + ' p').last().textContent(), 'пункт');
    await button('Маркированный список').click();
    await page.keyboard.press('Enter');
    await page.keyboard.insertText('вложенный');
    await page.keyboard.press('Tab');
    assert.equal(await page.locator(ED + ' ul ul li').textContent(), 'вложенный');
    await page.keyboard.press('Shift+Tab');
    assert.equal(await page.locator(ED + ' ul > li').count(), 2);
    await button('Нумерованный список').click();
    assert.equal(await page.locator(ED + ' ol > li').count(), 2);
    await button('Маркированный список').click();

    await selectText(page, ED + ' li:first-child p');
    await page.keyboard.press(MOD + '+k');
    const dialog = page.getByRole('dialog');
    const url = dialog.getByLabel('URL');
    await url.fill('javascript:alert(1)');
    await dialog.getByRole('button', { name: 'Применить' }).click();
    await dialog.getByText('Укажите ссылку с http:// или https://.').waitFor();
    assert.equal(await page.locator(ED + ' a').count(), 0);
    await url.fill('https://example.kz');
    await dialog.getByRole('button', { name: 'Применить' }).click();
    await dialog.waitFor({ state: 'hidden' });
    assert.equal(await page.locator(ED + ' a').getAttribute('href'), 'https://example.kz/');

    const expected = await body();
    assert.match(expected, /^## /m);
    assert.match(expected, /\*\*жирно\*\*/);
    assert.match(expected, /^- \[пункт\]\(https:\/\/example\.kz\/\)/m);
    assert.ok(await title.evaluate((node, original) => node === original, originalTitle));
    assert.ok(await angle.evaluate((node, original) => node === original, originalAngle));
    await button('Сохранить').click();
    await page.waitForFunction(() => !window.WordEditor.isDirty(), null, { timeout: T });
    assert.equal((await api('/api/materials/' + rich.id)).body, expected);

    await selectText(page, ED + ' a', 'end');
    await button('Ссылка').click();
    assert.equal(await url.inputValue(), 'https://example.kz/');
    await url.fill('');
    await dialog.getByRole('button', { name: 'Применить' }).click();
    await dialog.waitFor({ state: 'hidden' });
    assert.doesNotMatch(await body(), /https:\/\/example\.kz/);
    await selectText(page, ED + ' > p:first-child');
    await button('Цитата').click();
    assert.match(await body(), /^> Первый абзац\.$/m, errors.join('\n'));
    await button('Цитата').click();
    assert.equal(await page.locator(ED + ' blockquote').count(), 0);
    await selectText(page, ED + ' > p');
    await page.keyboard.press(MOD + '+i');
    assert.match(await body(), /^\*Первый абзац\.\*/);
    await button('Зачёркнутый').click();
    assert.equal(await page.locator(ED + ' s').textContent(), 'Первый абзац.');

    const beforeReadOnly = await body();
    await page.evaluate(() => window.WordEditor.setReadOnly(true));
    assert.equal(await bold.isDisabled(), true);
    assert.equal(await format.isDisabled(), true);
    await page.keyboard.press(MOD + '+b');
    await page.keyboard.press(MOD + '+k');
    await page.keyboard.press(MOD + '+z');
    await page.keyboard.press('Shift+Enter');
    await page.keyboard.press('Enter');
    assert.equal(await dialog.isVisible(), false);
    assert.equal(await body(), beforeReadOnly);
    await page.evaluate(() => window.WordEditor.setReadOnly(false));

    await openMaterial(word);
    await page.locator(ED).focus();
    await paste(page, { 'text/html': html, 'text/plain': 'Только простой текст' });
    const wordBody = await body();
    for (const fragment of ['Первая ячейка', 'Вторая ячейка', '**жирный Word**', '*курсив Word*',
      '- Пункт из Word', '## **Заголовок с переносом**', '**Вторая строка заголовка**', 'Небезопасная ссылка']) {
      assert.ok(wordBody.includes(fragment), 'Missing pasted text: ' + fragment + '\n' + wordBody);
    }
    assert.match(wordBody, /Первая ячейка\s+Вторая ячейка/);
    assert.doesNotMatch(wordBody, /style|Calibri|<img|<table|javascript:/i);
    assert.equal(await page.locator(ED + ' img, ' + ED + ' table, ' + ED + ' [style]').count(), 0);
    await button('Сохранить').click();
    await page.waitForFunction(() => !window.WordEditor.isDirty(), null, { timeout: T });
    assert.equal((await api('/api/materials/' + word.id)).body, wordBody);
    await selectText(page, ED + ' > p:last-child', 'end');
    await page.keyboard.press('Enter');
    await pasteWithoutFormatting(page, { 'text/html': '<strong>HTML</strong>', 'text/plain': 'Вставка без оформления' });
    assert.match(await body(), /\n\nВставка без оформления$/);
    assert.doesNotMatch(await body(), /HTML|\*\*Вставка/);

    await openMaterial(plain);
    await page.getByText(fallbackNote, { exact: true }).waitFor();
    assert.equal(await bold.isDisabled(), true);
    assert.equal(await format.isDisabled(), true);
    await selectText(page, ED + ' p:last-child', 'end');
    await page.keyboard.press(MOD + '+b');
    await paste(page, { 'text/html': '<em>HTML</em>', 'text/plain': ' без оформления\nстрока' });
    assert.equal(await body(), 'a\n\n\nb без оформления\nстрока');
    assert.equal(await button('Отменить').isEnabled(), true);
    await button('Отменить').click();
    assert.equal(await body(), plain.body);
    await selectText(page, ED + ' p:last-child', 'end');
    await paste(page, { 'text/html': '<span><br></span>' });
    assert.equal(await body(), plain.body + '\n');
    await button('Отменить').click();
    assert.equal(await body(), plain.body);
    await selectText(page, ED + ' p:last-child', 'end');
    await paste(page, { 'text/html': '<p><b>Только HTML</b></p><table><tr><td>Ячейка</td></tr></table>' });
    assert.equal(await body(), plain.body + 'Только HTML\n\nЯчейка');
    assert.equal(await page.locator(ED + ' strong, ' + ED + ' table').count(), 0);

    await openMaterial(crlf);
    assert.equal(await bold.isDisabled(), true);
    const replacement = '**С форматированием**';
    await page.evaluate((next) => window.WordEditor.applyExternal({ body: next }), replacement);
    assert.equal(await body(), replacement);
    assert.equal(await bold.isDisabled(), false);
    await button('Отменить').click();
    assert.equal(await body(), crlf.body);
    assert.equal(await bold.isDisabled(), true);
    await button('Повторить').click();
    assert.equal(await body(), replacement);
    assert.equal(await bold.isDisabled(), false);
    await page.evaluate((next) => window.WordEditor.applyExternal({ body: next }), crlf.body);
    assert.equal(await body(), crlf.body);
    await button('Отменить').click();
    assert.equal(await body(), replacement);

    await page.evaluate(() => window.WordEditor.applyExternal({ body: 'Строка\nЕщё\nПоследняя' }));
    await selectText(page, ED + ' p', 'start');
    await format.selectOption({ label: 'Подзаголовок' });
    assert.equal(await body(), '### Строка\n\nЕщё\n\nПоследняя');
    await page.evaluate(() => window.WordEditor.applyExternal({ body: 'Начало' }));
    await selectText(page, ED + ' p', 'end');
    await page.keyboard.press('Shift+Enter');
    await page.keyboard.press('Shift+Enter');
    await page.keyboard.insertText('Конец');
    await format.selectOption({ label: 'Заголовок' });
    assert.equal(await page.locator(ED + ' h2').textContent(), 'Начало');
    assert.deepEqual(await page.locator(ED + ' p').allTextContents(), ['', 'Конец']);

    await openMaterial(images);
    await selectText(page, ED + ' p');
    await paste(page, { 'text/html': '<img src="/image-only" alt="Картина">' });
    assert.equal(await body(), images.body);
    assert.equal(await page.evaluate(() => window.getSelection().toString()), images.body);
    assert.equal(await button('Отменить').isDisabled(), true);
    for (const insert of [paste, pasteWithoutFormatting]) {
      await page.locator(ED + ' p').evaluate(async (paragraph) => {
        paragraph.closest('#body-input').focus();
        window.getSelection().collapse(paragraph.firstChild, 1);
        await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      });
      await insert(page, { 'text/html': '<span><br></span>' });
      assert.equal(await body(), 'О\nригинал', insert.name);
      await button('Отменить').click();
      assert.equal(await body(), images.body);
    }

    for (const [material, insert, clipboard, expected] of [
      [plainHeading, pasteWithoutFormatting, { 'text/plain': 'слово1\nслово2' },
        '## Началослово1\n\nслово2'],
      [richHeading, paste, { 'text/html': '<strong>слово1</strong><br><em>слово2</em>' },
        '## Начало**слово1**\n\n*слово2*']
    ]) {
      await openMaterial(material);
      await selectText(page, ED + ' h2', 'end');
      await insert(page, clipboard);
      assert.equal(await body(), expected);
      await button('Сохранить').click();
      await page.waitForFunction(() => !window.WordEditor.isDirty(), null, { timeout: T });
      assert.equal((await api('/api/materials/' + material.id)).body, expected);
      await page.reload();
      await openMaterial({ ...material, body: expected });
      assert.equal(await bold.isEnabled(), true);
      assert.equal(await page.locator(ED + ' h2').textContent(), 'Началослово1');
      assert.equal(await page.locator(ED + ' p').textContent(), 'слово2');
    }

    await openMaterial(percentage);
    async function selectTail(count) {
      await page.locator(ED + ' p').evaluate((p, count) => {
        const node = p.firstChild, range = document.createRange();
        document.querySelector('#body-input').focus();
        range.setStart(node, node.textContent.length - count);range.setEnd(node, node.textContent.length);
        window.getSelection().removeAllRanges();window.getSelection().addRange(range);
      }, count);
    }
    await selectTail(1);await bold.click();
    assert.equal(await body(), percentage.body, 'Unrepresentable punctuation formatting must not appear successful');
    assert.ok((await page.locator('#toast').textContent()).includes('целиком'));
    await selectTail(2);await bold.click();
    const safePercentage='Тариф вырос на **5%**';assert.equal(await body(), safePercentage);
    await button('Сохранить').click();await page.waitForFunction(() => !window.WordEditor.isDirty());
    await page.reload();await openMaterial({...percentage,body:safePercentage});
    assert.equal(await page.locator(ED+' strong').textContent(),'5%');
    await openMaterial(typedPercentage);await selectText(page, ED+' p', 'end');
    await page.keyboard.press(MOD+'+b');await page.keyboard.insertText('%');
    assert.equal(await body(),'Тариф5%','Typed character must survive rejected punctuation styling');
    await button('Отменить').click();assert.equal(await body(),typedPercentage.body);
    await selectText(page, ED+' p', 'end');
    await paste(page, {'text/html':'<strong>%</strong><span> продолжение</span>'});
    assert.equal(await body(),'Тариф5% продолжение','Styled paste must retain all characters without literal markup');

    for (const width of [320, 390, 820]) {
      await page.setViewportSize({ width, height: 840 });
      assert.equal(await page.locator('.word-toolbar').evaluate((node) => node.scrollWidth > node.clientWidth), false);
    }
    assert.deepEqual(errors, []);
    console.log('PASS editor toolbar, keys, clean paste and cross-mode history');
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
