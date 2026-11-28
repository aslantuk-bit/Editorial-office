// Read-only guard for smoke tests that run against the live app: any non-GET request is aborted and fails the test.
const SAFE=new Set(['GET','HEAD','OPTIONS']);
function installLiveReadOnlyGuard(context){
 const attempts=[];
 context.route('**/*',route=>{
  const request=route.request();
  // POST /api/session only checks the access token and changes no data.
  if(SAFE.has(request.method())||(request.method()==='POST'&&new URL(request.url()).pathname==='/api/session'))return route.continue();
  attempts.push(request.method()+' '+request.url());
  return route.abort();
 });
 // context.request bypasses routing, so refuse writes there too.
 const api=context.request;
 for(const method of ['post','put','patch','delete','fetch']){
  const original=api[method].bind(api);
  api[method]=(url,options)=>{
   const verb=method==='fetch'?String((options&&options.method)||'GET').toUpperCase():method.toUpperCase();
   if(!SAFE.has(verb)){attempts.push(verb+' '+url);throw new Error('Live smoke test attempted a write: '+verb+' '+url);}
   return original(url,options);
  };
 }
 return {assertNoWrites(){if(attempts.length)throw new Error('Live smoke test attempted writes: '+attempts.join(', '));}};
}
module.exports={installLiveReadOnlyGuard};
