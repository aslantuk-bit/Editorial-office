const assert=require('node:assert/strict'),http=require('node:http'),fs=require('node:fs'),path=require('node:path');
const{chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const root=path.join(__dirname,'..','static');
const types={'.js':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.html':'text/html; charset=utf-8'};
const csp="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'";
const page_html='<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>fixture</title><link rel="stylesheet" href="/vendor/editor-kit.css"></head><body><div id="host"></div><script type="module" src="/editor/editor.js"></script></body></html>';
function serve(){return new Promise(resolve=>{const s=http.createServer((req,res)=>{const u=decodeURIComponent(req.url.split('?')[0]);if(u==='/favicon.ico'){res.writeHead(204,{'Content-Security-Policy':csp});return res.end();}if(u==='/'||u==='/fixture.html'){res.writeHead(200,{'Content-Type':types['.html'],'Content-Security-Policy':csp});return res.end(page_html);}const f=path.normalize(path.join(root,u));if(!f.startsWith(root)||!fs.existsSync(f)||fs.statSync(f).isDirectory()){res.writeHead(404,{'Content-Security-Policy':csp});return res.end('not found');}res.writeHead(200,{'Content-Type':types[path.extname(f)]||'application/octet-stream','Content-Security-Policy':csp});res.end(fs.readFileSync(f));});s.listen(0,'127.0.0.1',()=>resolve(s));});}
(async()=>{
 const server=await serve();let browser;
 try{
  const base='http://127.0.0.1:'+server.address().port;
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
  const page=await browser.newPage(),errors=[];
  page.on('pageerror',e=>errors.push('pageerror: '+e.message));
  page.on('console',m=>{if(m.type()==='error')errors.push('console: '+m.text());});
  await page.goto(base+'/fixture.html');
  await page.waitForFunction(()=>window.WordEditor,null,{timeout:5000});
  await page.evaluate(()=>{const c=document.createElement('div');c.id='own-editor';document.body.appendChild(c);window.__changes=0;window.WordEditor.mount(c,{onChange(){window.__changes++;}});});
  const A={id:'fake-a',revision:1,body:'Привет мир',kk_body:'Сәлем әлем',en_body:'Hello world'};
  const B={id:'fake-b',revision:1,body:'Другой',kk_body:'Басқа',en_body:'Other'};
  const E=(fn,arg)=>page.evaluate(fn,arg);
  await E(a=>window.WordEditor.open(a,'ru'),A);
  assert.equal(await E(()=>window.WordEditor.isDirty()),false);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Привет мир');
  assert.equal(await E(()=>window.WordEditor.getTexts().kk_body),'Сәлем әлем');
  assert.equal(await E(()=>window.WordEditor.getTexts().en_body),'Hello world');
  assert.equal(await E(()=>window.WordEditor.wordCount()),2);
  // typing, markSaved, undo/redo dirtiness
  await page.locator('#own-editor [contenteditable=true]').first().click();
  await page.keyboard.press('Control+End');await page.keyboard.press('Meta+ArrowDown');
  await page.keyboard.type('!!');
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Привет мир!!');
  assert.equal(await E(()=>window.WordEditor.isDirty()),true);
  await E(a=>window.WordEditor.markSaved(Object.assign({},a,{revision:2,body:'Привет мир!!'})),A);
  assert.equal(await E(()=>window.WordEditor.isDirty()),false);
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Привет мир');
  assert.equal(await E(()=>window.WordEditor.isDirty()),true);
  assert.equal(await E(()=>window.WordEditor.redo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Привет мир!!');
  assert.equal(await E(()=>window.WordEditor.isDirty()),false);
  // language switch keeps history
  await E(()=>window.WordEditor.switchLanguage('kk'));
  assert.equal(await E(()=>window.WordEditor.wordCount()),2);
  assert.equal(await E(()=>window.WordEditor.undo()),false);
  await E(()=>window.WordEditor.switchLanguage('ru'));
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Привет мир');
  assert.equal(await E(()=>window.WordEditor.redo()),true);
  // A->B->A cache keeps unsaved text and history
  await page.locator('#own-editor [contenteditable=true]').first().click();
  await page.keyboard.press('Meta+ArrowDown');await page.keyboard.type('?');
  const unsaved=await E(()=>window.WordEditor.getTexts().body);
  assert.ok(unsaved.endsWith('?'));
  await E(b=>window.WordEditor.open(b,'ru'),B);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Другой');
  assert.equal(await E(()=>window.WordEditor.undo()),false);
  await E(a=>window.WordEditor.open(a,'ru'),Object.assign({},A,{revision:2,body:'Привет мир!!'}));
  assert.equal(await E(()=>window.WordEditor.getTexts().body),unsaved);
  assert.equal(await E(()=>window.WordEditor.isDirty()),true);
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Привет мир!!');
  // applyExternal: exactly one undo, whitespace preserved
  await E(b=>window.WordEditor.open(b,'ru'),B);
  const ext='  Новый текст\n\nвторой абзац  \n';
  await E(t=>window.WordEditor.applyExternal({body:t}),ext);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),ext);
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Другой');
  assert.equal(await E(()=>window.WordEditor.undo()),false);
  assert.equal(await E(()=>window.WordEditor.redo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),ext);
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  // leading/trailing whitespace changed by external change
  await E(()=>window.WordEditor.applyExternal({body:'\tДругой\n\n'}));
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'\tДругой\n\n');
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'Другой');
  assert.equal(await E(()=>window.WordEditor.undo()),false);
  // open() emits no callbacks; revision refresh is clean; user Undo emits exactly one
  const R1={id:'fake-r',revision:1,body:'one',kk_body:'бір',en_body:'uno'};
  const R2={id:'fake-r',revision:2,body:'two',kk_body:'бір',en_body:'uno'};
  await E(()=>{window.__changes=0;});
  await E(a=>window.WordEditor.open(a,'ru'),R1);
  assert.equal(await E(()=>window.__changes),0);
  assert.equal(await E(()=>window.WordEditor.isDirty()),false);
  await E(a=>window.WordEditor.markSaved(a),R1);
  assert.equal(await E(()=>window.__changes),0);
  assert.equal(await E(()=>window.WordEditor.isDirty()),false);
  await E(a=>window.WordEditor.open(a,'ru'),R2);
  assert.equal(await E(()=>window.__changes),0);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'two');
  assert.equal(await E(()=>window.WordEditor.isDirty()),false);
  assert.equal(await E(()=>window.WordEditor.undo()),true);
  assert.equal(await E(()=>window.__changes),1);
  assert.equal(await E(()=>window.WordEditor.getTexts().body),'one');
  assert.equal(await E(()=>window.WordEditor.isDirty()),true);
  // readonly
  await E(()=>window.WordEditor.setReadOnly(true));
  assert.equal(await page.locator('#own-editor .ProseMirror').first().getAttribute('contenteditable'),'false');
  assert.equal(await page.getByLabel('Отменить').isDisabled(),true);
  await E(()=>window.WordEditor.setReadOnly(false));
  assert.equal(await page.locator('#own-editor .ProseMirror').first().getAttribute('contenteditable'),'true');
  assert.deepEqual(errors,[]);
  console.log('PASS editor controller');
 }finally{if(browser)await browser.close();server.close();}
})().catch(e=>{console.error(e);process.exit(1)});
