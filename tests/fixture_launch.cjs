// Starts tests/ui_fixture_server.py on a temporary database; resolves with {base, token, stop()}.
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
async function startFixture(){
 const server=spawn('python3',['-u','tests/ui_fixture_server.py'],{stdio:['ignore','pipe','inherit']});
 const lines=createInterface({input:server.stdout});
 const [line]=await Promise.race([once(lines,'line'),once(server,'exit').then(([code])=>{throw new Error('Fixture exited '+code);})]);
 const fixture=JSON.parse(line);
 // stop() закрывает чтение вывода и ждёт выхода дочернего процесса: сценарий завершается сам, без process.exit.
 const stop=async()=>{
  lines.close();server.stdout.destroy();
  if(server.exitCode===null&&server.signalCode===null){const gone=once(server,'exit');server.kill('SIGTERM');await gone;}
 };
 return {base:'http://127.0.0.1:'+fixture.port,token:fixture.token,stop};
}
module.exports={startFixture};
