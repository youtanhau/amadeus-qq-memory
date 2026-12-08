import test from 'node:test'
import assert from 'node:assert/strict'
import { createConsoleHandler } from './qq_console.mjs'
async function invoke(handler,url,headers={},method='GET',body={}){
 const req={url,method,headers:{host:'127.0.0.1:18082',...headers},socket:{remoteAddress:'127.0.0.1'},async *[Symbol.asyncIterator](){yield Buffer.from(JSON.stringify(body))}}
 const res={setHeader(){},writeHead(status){this.status=status},end(body){this.body=body}}
 await handler(req,res);return res
}
test('reflection uses only fixed authorized console routes and assets',async()=>{
 const calls=[],handler=createConsoleHandler({health:()=>({}),request:async(...args)=>{calls.push(args);return {enabled:false}}})
 const html=await invoke(handler,'/'),token=html.body.match(/name="console-token" content="([a-f0-9]{64})"/)[1],headers={'x-console-token':token}
 assert.equal((await invoke(handler,'/reflection.js')).status,200)
 assert.equal((await invoke(handler,'/api/reflection?character_id=role')).status,401)
 assert.equal((await invoke(handler,'/api/reflection?character_id=role',headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/reflection?character_id=role',undefined,true])
 assert.equal((await invoke(handler,'/api/reflection?character_id=role&path=private',headers)).status,400)
 const history='/api/reflection-history?character_id=role&q=theme&status=saved&before=5'
 assert.equal((await invoke(handler,history)).status,401)
 assert.equal((await invoke(handler,history,headers)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/reflection/history?character_id=role&q=theme&status=saved&before=5',undefined,true])
 assert.equal((await invoke(handler,history+'&scope=private',headers)).status,400)
 assert.equal((await invoke(handler,history+'&status=failed',headers)).status,400)
 assert.equal((await invoke(handler,history,headers,'POST')).status,405)
 assert.equal((await invoke(handler,'/api/reflection/tick',headers,'POST')).status,404)
})
test('reflection mutations require same-origin admin JSON and retain the original role',async()=>{
 const calls=[],handler=createConsoleHandler({health:()=>({}),request:async(...args)=>{calls.push(args);return {enabled:false}}})
 const html=await invoke(handler,'/'),token=html.body.match(/name="console-token" content="([a-f0-9]{64})"/)[1]
 const headers={'x-console-token':token},body={character_id:'role',operation:'pause',id:'a'.repeat(32),revision:1,blocked:true}
 assert.equal((await invoke(handler,'/api/reflection',headers,'POST',body)).status,403)
 assert.equal((await invoke(handler,'/api/reflection',{...headers,origin:'http://127.0.0.1:18082','content-type':'application/json'},'POST',body)).status,200)
 assert.deepEqual(calls.at(-1),['/qq/reflection',body,true])
})
