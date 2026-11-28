// Starts tests/ui_fixture_server.py on a temporary database; resolves with {base, token, stop()}.
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
async function startFixture(){
 const server=spawn('python3',['-u','tests/ui_fixture_server.py'],{stdio:['ignore','pipe','inherit']});
 const lines=createInterface({input:server.stdout});
 const [line]=await Promise.race([once(lines,'line'),once(server,'exit').then(([code])=>{throw new Error('Fixture exited '+code);})]);
 const fixture=JSON.parse(line);
 return {base:'http://127.0.0.1:'+fixture.port,token:fixture.token,stop:()=>server.kill('SIGTERM')};
}
module.exports={startFixture};
