const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require(process.env.PLAYWRIGHT_MODULE||'playwright');

// The real fixture finishes the request. Hold its response until the test finishes editing or navigating.
async function holdResponse(page, path, method) {
  let started, resume, finish;
  const waiting = new Promise(resolve => { started = resolve; });
  const gate = new Promise(resolve => { resume = resolve; });
  const finished = new Promise(resolve => { finish = resolve; });
  const url = '**' + path;
  let intercepted = false;
  async function handler(route) {
    if (intercepted || route.request().method() !== method) return route.fallback();
    intercepted = true;
    const response = await route.fetch();
    started({body: route.request().postDataJSON(), status: response.status()});
    await gate;
    await route.fulfill({response});
    finish();
  }
  await page.route(url, handler);
  return {waiting, async release() {
    const received = page.waitForResponse(r=>r.url().endsWith(path) && r.request().method()===method);
    resume();
    await (await received).finished();
    await finished;
    await page.unroute(url, handler);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  }};
}

async function main() {
  const server = spawn('python3', ['-u', 'tests/ui_fixture_server.py'], {stdio: ['ignore', 'pipe', 'inherit']});
  let browser;
  try {
    const lines = createInterface({input: server.stdout});
    const [line] = await Promise.race([
      once(lines, 'line'),
      once(server, 'exit').then(([code]) => {throw new Error('Fixture exited ' + code);})
    ]);
    const fixture = JSON.parse(line), base = 'http://127.0.0.1:' + fixture.port;
    browser = await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', headless:true});
    const context = await browser.newContext({extraHTTPHeaders: {'X-Editorial-Session':fixture.token}});
    const page = await context.newPage(), errors = [], outbound = [];
    page.on('pageerror', err => errors.push(err.message));
    page.on('dialog', dialog => dialog.accept());
    await context.route('**/*', route => {
      if (new URL(route.request().url()).origin === base) return route.continue();
      outbound.push(route.request().url());
      return route.abort();
    });
    async function api(path, method='GET', data) {
      const response = await context.request.fetch(base + path, {method, data});
      assert.ok(response.ok(), path + ' ' + await response.text());
      return response.json();
    }
    const m = await api('/api/demo', 'POST', {});
    const job = await api('/api/materials/'+m.id+'/jobs','POST',{revision:m.revision,task:'human_check'});
    for (let i=0; i<100; i++) {
      const result = await api('/api/jobs/'+job.id);
      if (result.status==='done') break;
      assert.notEqual(result.status,'failed');
      await new Promise(r=>setTimeout(r,20));
    }
    const reviewed = await api('/api/materials/'+m.id);
    await api('/api/materials/'+m.id+'/review','POST',{revision:reviewed.revision,action:'approve',note:'Учебный тест'});
    const create = platform => api('/api/materials/'+m.id+'/variants','POST',{language:'ru',platform});
    const a = await create('linkedin'), b = await create('facebook');
    const publish = () => page.getByRole('button',{name:'Публикации',exact:true}).click();
    const open = variant => page.locator('[data-variant="'+variant.id+'"]').click();
    const text = page.locator('#variant-content'), toast = page.locator('#toast');
    const target = page.locator('#delivery-target');
    const dirty = () => page.evaluate(()=>window.releaseDirty);
    await page.goto(base+'/#access='+fixture.token);
    await publish();
    await open(a);
    const path = '/api/variants/'+a.id;
    await text.fill('Первая сохранённая правка');
    const patch = await holdResponse(page,path,'PATCH');
    await page.locator('#variant-save').click();
    assert.equal((await patch.waiting).body.revision,a.revision);
    await text.fill('Правка во время сохранения');
    await patch.release();
    assert.equal(await text.inputValue(),'Правка во время сохранения');
    assert.equal(await dirty(),true);
    assert.equal(await page.locator('#variant-approve').isDisabled(),true);
    assert.equal((await api(path)).content,'Первая сохранённая правка');
    await page.locator('#variant-save').click();
    await page.waitForFunction(()=>!window.releaseDirty);
    assert.equal((await api(path)).content,'Правка во время сохранения');

    const switched = await holdResponse(page,path,'PATCH');
    await text.fill('Сохранено перед переключением');
    await page.locator('#variant-save').click();
    await switched.waiting;
    await open(b);
    await text.fill('Черновик другой версии');
    await switched.release();
    assert.equal(await text.inputValue(),'Черновик другой версии');
    assert.equal(await dirty(),true);
    assert.equal(await page.locator('.variant-item.selected').getAttribute('data-variant'),b.id);
    console.log('PASS late input, second save and pending save across selection');

    await open(a);
    await page.locator('#variant-approve').click();
    await page.waitForFunction(()=>!document.querySelector('#variant-export').disabled);
    await page.locator('#load-accounts').click();
    await target.selectOption('fixture-linkedin');
    const delayed = await holdResponse(page,'/api/accounts/integrations','POST');
    await page.locator('#load-accounts').click();
    assert.equal((await delayed.waiting).body.connection_revision,'fixture-v1');
    await page.locator('#publication-settings').click();
    const oldCheck=await holdResponse(page,'/api/accounts/fixture-linkedin/test','POST');
    await page.locator('[data-test-account]').click();await oldCheck.waiting;
    await page.locator('[data-edit-account]').click();
    await page.locator('#native-token').fill('fixture-rotation');
    await page.locator('#native-form button.primary').click();
    await toast.filter({hasText:/Аккаунт сохранён/}).waitFor();
    await oldCheck.release();
    assert.equal((await api('/api/accounts')).revision,'fixture-v2');
    await publish();await text.waitFor();await delayed.release();
    assert.deepEqual(await target.locator('option').evaluateAll(rows=>rows.map(r=>r.value)),['manual']);
    await page.locator('#load-accounts').click();await target.selectOption('fixture-linkedin-2');
    const day=new Date(Date.now()+86400000).toISOString().slice(0,10);
    await page.locator('#delivery-time').fill(day+'T10:00');await page.locator('#delivery-armed').check();
    const dateSubmit=page.locator('#delivery-form .primary');
    await api('/api/accounts','POST',{id:'fixture-linkedin-2',platform:'linkedin',name:'Учебный аккаунт',target:'urn:li:person:fixture',token:'fixture-next'});
    await dateSubmit.click();await page.waitForFunction(()=>document.querySelector('#toast').classList.contains('error'));
    assert.deepEqual(await api('/api/deliveries'),[]);
    await publish();await page.locator('#load-accounts').click();await target.selectOption('fixture-linkedin-3');
    await page.locator('#delivery-time').fill(day+'T10:00');await page.locator('#delivery-armed').check();await dateSubmit.click();
    await page.locator('[data-cancel-delivery]').click();await page.locator('#delivery-list').getByText('Отменено',{exact:true}).waitFor();
    await dateSubmit.click();await toast.filter({hasText:/отменена.*другое время/i}).waitFor();
    await page.locator('#delivery-time').fill(day+'T11:00');await dateSubmit.click();
    await page.locator('#delivery-list').getByText('Разрешена отправка',{exact:true}).waitFor();
    assert.equal((await api('/api/fixture/dispatch','POST',{}))[0].status,'submitted');
    await dateSubmit.click();await toast.filter({hasText:/уже передана площадке/i}).waitFor();
    await page.locator('#publication-settings').click();await page.locator('[data-edit-account]').click();
    await page.locator('#editorial-instructions').fill('Несохранённый черновик');await page.locator('#schedule-time').fill('04:21');
    await page.locator('#native-token').fill('fixture-unsaved');await page.locator('[data-revoke-account]').click();
    await toast.filter({hasText:'Локальное подключение отозвано'}).waitFor();
    assert.equal(await page.locator('#editorial-instructions').inputValue(),'Несохранённый черновик');
    assert.equal(await page.locator('#schedule-time').inputValue(),'04:21');assert.equal(await page.locator('#native-token').inputValue(),'');
    assert.equal((await api('/api/accounts')).configured,false);assert.equal(await dirty(),true);
    await page.locator('#schedule-form button.primary').click();await toast.filter({hasText:'Расписание сохранено'}).waitFor();assert.equal(await dirty(),true);
    await page.locator('#policy-form button.primary').click();await toast.filter({hasText:'Редакционные указания сохранены'}).waitFor();assert.equal(await dirty(),false);
    assert.deepEqual(errors,[]);assert.deepEqual(outbound,[]);
    console.log('PASS native stale responses, credential revision, exact replays, revocation preserves dirty forms, all requests local');
  } finally {
    if (browser) await browser.close();
    server.kill('SIGTERM');
  }
}

main().catch(error=>{console.error(error);process.exitCode=1;});
