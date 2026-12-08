import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import {createConsoleHandler} from './qq_console.mjs'

test('backup control stays on the authenticated same-origin admin route with no file or download proxy',async()=>{
  let handler;const calls=[]
  const server=http.createServer((req,res)=>handler(req,res));await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve))
  const origin='http://127.0.0.1:'+server.address().port
  handler=createConsoleHandler({origin,health:()=>({phase:'ready'}),request:async(...args)=>{calls.push(args);return {entries:[]}}})
  try{
    const html=await(await fetch(origin)).text(),token=html.match(/name="console-token" content="([a-f0-9]{64})"/)[1],headers={'X-Console-Token':token}
    assert.match(html,/view-backups/);assert.match(await(await fetch(origin+'/console.js')).text(),/loadBackupCenter/)
    assert.deepEqual(await(await fetch(origin+'/health')).json(),{phase:'ready'})
    assert.equal((await fetch(origin+'/api/backups')).status,401)
    assert.equal((await fetch(origin+'/api/backups',{headers:{...headers,Origin:'https://evil.invalid'}})).status,403)
    assert.equal((await fetch(origin+'/api/backups?path=private',{headers})).status,400)
    assert.equal((await fetch(origin+'/api/backups/file',{headers})).status,404)
    assert.equal(calls.length,0)
    assert.equal((await fetch(origin+'/api/backups',{headers})).status,200)
    assert.deepEqual(calls[0],['/qq/backups',undefined,true])
    const body={operation:'restore',plan_token:'a'.repeat(32)},options={method:'POST',headers:{...headers,'Content-Type':'application/json'},body:JSON.stringify(body)}
    assert.equal((await fetch(origin+'/api/backups',options)).status,403)
    assert.equal((await fetch(origin+'/api/backups',{...options,headers:{...options.headers,Origin:origin}})).status,200)
    assert.deepEqual(calls.at(-1),['/qq/backups',body,true])
  }finally{server.closeAllConnections();await new Promise(resolve=>server.close(resolve))}
})
