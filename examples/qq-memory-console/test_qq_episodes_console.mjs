import test from 'node:test'
import assert from 'node:assert/strict'
import {createConsoleHandler} from './qq_console.mjs'
async function invoke(handler,url,headers={},method='GET',body={}){
 const req={url,method,headers:{host:'127.0.0.1:18082',...headers},socket:{remoteAddress:'127.0.0.1'},async *[Symbol.asyncIterator](){yield Buffer.from(JSON.stringify(body))}}
 const result={setHeader(){},writeHead(status){this.status=status},end(body){this.body=body}}
 await handler(req,result);return result
}
function fixture(){const calls=[],handler=createConsoleHandler({health:()=>({}),request:async(...args)=>{calls.push(args);return {enabled:false}}});return {calls,handler}}
async function token(handler){const html=await invoke(handler,'/');return html.body.match(/name="console-token" content="([a-f0-9]{64})"/)[1]}
test('episode assets and reads use the fixed authenticated scope routes',async()=>{
 const {calls,handler}=fixture(),headers={'x-console-token':await token(handler)}
 assert.equal((await invoke(handler,'/episodes.js')).status,200)
 for(const [url,route] of [['/api/episodes?bot_id=987654321&user_id=123456789','/qq/episodes?bot_id=987654321&user_id=123456789'],['/api/group-episodes?bot_id=987654321&group_id=222222222','/qq/group/episodes?bot_id=987654321&group_id=222222222']]){
  assert.equal((await invoke(handler,url)).status,401);assert.equal((await invoke(handler,url,headers)).status,200);assert.deepEqual(calls.at(-1),[route,undefined,true])
  assert.equal((await invoke(handler,url+'&path=private',headers)).status,400)
 }
})
test('index and settings actions require same-origin admin JSON and cannot name a backend file',async()=>{
 const {calls,handler}=fixture(),headers={'x-console-token':await token(handler)},body={bot_id:'987654321',user_id:'123456789',character_id:'role',operation:'index'}
 assert.equal((await invoke(handler,'/api/episodes',headers,'POST',body)).status,403)
 assert.equal((await invoke(handler,'/api/episodes',{...headers,origin:'http://127.0.0.1:18082','content-type':'application/json'},'POST',body)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/episodes',body,true]);assert.equal((await invoke(handler,'/api/episodes/execute',headers)).status,404)
})
test('shared projects are read-only and require one private scope',async()=>{
 const {calls,handler}=fixture(),headers={'x-console-token':await token(handler)}
 const query='?bot_id=987654321&user_id=123456789&project_id='+'a'.repeat(32)
 assert.equal((await invoke(handler,'/api/shared-projects'+query)).status,401)
 assert.equal((await invoke(handler,'/api/shared-projects'+query,headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/shared-projects'+query,undefined,true])
 const withVersion=query+'&version='+'b'.repeat(32)
 assert.equal((await invoke(handler,'/api/shared-projects'+withVersion,headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/shared-projects'+withVersion,undefined,true])
 assert.equal((await invoke(handler,'/api/shared-projects?bot_id=987654321&user_id=123456789&version='+'b'.repeat(32),headers)).status,400)
 assert.equal((await invoke(handler,'/api/shared-projects'+query+'&user_id=111111111',headers)).status,400)
 assert.equal((await invoke(handler,'/api/shared-projects'+query,headers,'POST')).status,405)
})
test('shared moments only accept an authenticated private scope and cursor',async()=>{
 const {calls,handler}=fixture(),headers={'x-console-token':await token(handler)}
 const query='?bot_id=987654321&user_id=123456789&before='+'a'.repeat(32)
 assert.equal((await invoke(handler,'/api/episode-moments'+query)).status,401)
 assert.equal((await invoke(handler,'/api/episode-moments'+query,headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/episodes/moments'+query,undefined,true])
 const period=query+'&period=2026-11-01..2026-11-12'
 assert.equal((await invoke(handler,'/api/episode-moments'+period,headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/episodes/moments'+period,undefined,true])
 assert.equal((await invoke(handler,'/api/episode-moments'+period+'&period=2025-01-01..2025-02-01',headers)).status,400)
 assert.equal((await invoke(handler,'/api/episode-moments'+query+'&group_id=333333333',headers)).status,400)
 const scope='?bot_id=987654321&user_id=123456789'
 assert.equal((await invoke(handler,'/api/personal-projects'+scope,headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/episodes/personal-projects'+scope,undefined,true])
 assert.equal((await invoke(handler,'/api/personal-projects'+scope+'&project=1&before=2',headers)).status,200)
 const dates='&period=2026-11-01..2026-11-12'
 assert.equal((await invoke(handler,'/api/personal-projects'+scope+'&project=1'+dates,headers)).status,200)
 assert.equal((await invoke(handler,'/api/personal-projects'+scope+dates,headers)).status,400)
 assert.equal((await invoke(handler,'/api/personal-projects'+scope+'&before=2',headers)).status,400)
 assert.equal((await invoke(handler,'/api/personal-projects'+scope+'&character_id=other-role',headers)).status,400)
 assert.equal((await invoke(handler,'/api/personal-projects'+scope,headers,'POST')).status,405)
})
