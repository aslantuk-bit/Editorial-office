const assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
(async()=>{
 const child=spawn('python3',['-u','tests/ui_fixture_server.py'],{stdio:['ignore','pipe','inherit']});let browser;
 try{
  const f=await new Promise((resolve,reject)=>{let s='';child.stdout.on('data',b=>{s+=b;if(s.includes('\n'))resolve(JSON.parse(s.split('\n')[0]))});child.on('exit',c=>reject(Error('fixture '+c)));});
  const base='http://127.0.0.1:'+f.port;browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
  const context=await browser.newContext({locale:'en-US',viewport:{width:1440,height:1000},extraHTTPHeaders:{'X-Editorial-Session':f.token}}),page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
  async function api(path,method='GET',data){const r=await context.request.fetch(base+path,{method,...(data?{data}:{})});assert.ok(r.ok());return r.json();}
  const m=await api('/api/demo','POST',{});const english='An English article about software licences. Keep this original text.';
  await page.goto(base+'/#access='+f.token);await page.locator('[data-open="'+m.id+'"]').click();await page.locator('[data-lang=en]').click();
  assert.equal(await page.locator('html').getAttribute('lang'),'ru');assert.equal(await page.locator('[data-lang=en]').textContent(),'Английский');assert.equal(await page.locator('[data-lang=kk]').textContent(),'Казахский');assert.equal(await page.locator('#body-input').getAttribute('lang'),'en');
  await page.locator('#body-input').fill(english);await page.locator('#save-button').click();await page.waitForFunction(()=>!state.dirty);
  assert.equal((await api('/api/materials/'+m.id)).en_body,english);assert.equal(await page.locator('#save-button').textContent(),'Сохранить');
  const title='Digital rights and everyday life: an original English headline';
  await page.route('**/api/research',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({candidates:[{title,title_original:title,title_ru:'Цифровые права в повседневной жизни',translation_status:'done',url:'https://example.org/english-article',freshness:'unknown'}],sources:[{id:'feed',name:'International journal',url:'https://example.org/feed',kind:'feed',stream:'technology',jurisdiction:'World',status:'read',count:1,enabled:true},{id:'ssl',name:'Источник с ошибкой',url:'https://example.net/',kind:'html',stream:'life',jurisdiction:'KZ',status:'unread',count:0,enabled:true,error:'[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed'}],worker:{running:false},coverage:[]})}));
  await page.locator('[data-view=research]').click();await page.locator('#topic-filter').waitFor();assert.equal(await page.locator('.candidate h3').first().textContent(),'Цифровые права в повседневной жизни');await page.locator('.original-headline summary').click();assert.ok((await page.locator('.original-headline').innerText()).includes(title));await page.locator('.coverage summary').click();
  assert.ok((await page.locator('.source-health').first().innerText()).includes('Новостная лента'));assert.ok((await page.locator('.source-health').first().innerText()).includes('Мир'));assert.ok((await page.locator('.source-health').last().innerText()).includes('сертификат'));assert.ok(!(await page.locator('.source-health').last().innerText()).includes('CERTIFICATE_VERIFY_FAILED'));

  const reading={id:'a'.repeat(64),url:'https://example.org/english-article',status:'done',title_original:title,title_ru:'Цифровые права в повседневной жизни',text_original:english,text_ru:'Русский перевод английского материала.',completed_parts:1,total_parts:1,is_excerpt:false};
  await page.route('**/api/reader',r=>r.fulfill({status:202,contentType:'application/json',body:JSON.stringify(reading)}));
  await page.locator('[data-read-url]').click();await page.locator('#reader-panes').waitFor();assert.equal(await page.locator('#reader-original').textContent(),english);assert.equal(await page.locator('#reader-russian').textContent(),reading.text_ru);assert.equal(await page.locator('html').getAttribute('lang'),'ru');
  await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);await page.screenshot({path:'artifacts/russian-reader-mobile.png',fullPage:true});await page.locator('#cancel-modal').click();await page.setViewportSize({width:1440,height:1000});
  let releaseReader,readerRequested;const waitingReader=new Promise(resolve=>readerRequested=resolve);await page.route('**/api/reader',async r=>{readerRequested();await new Promise(resolve=>releaseReader=resolve);await r.fulfill({status:202,contentType:'application/json',body:JSON.stringify(reading)})});
  await page.locator('[data-read-url]').click();await waitingReader;await page.locator('#new-button').click();const heading=await page.locator('#modal-content h2').textContent();releaseReader();await page.waitForTimeout(250);assert.equal(await page.locator('#modal-content h2').textContent(),heading);assert.equal(await page.locator('#reader-panes').count(),0);await page.locator('#cancel-modal').click();
  await page.locator('[data-view=operations]').click();await page.locator('#native-platform').selectOption('instagram');assert.ok((await page.locator('#native-platform option:checked').textContent()).includes('бизнес'));
  assert.deepEqual(errors,[]);console.log('PASS Russian UI with English browser locale and English article; original text/heading preserved; source labels and certificate error localized');
 }finally{if(browser)await browser.close();child.kill('SIGTERM')}
})().catch(e=>{console.error(e);process.exit(1)});
