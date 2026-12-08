import assert from 'node:assert/strict'
import http from 'node:http'
import { once } from 'node:events'
import { createConsoleHandler } from './qq_console.mjs'

const [backend, bot, peer, role, backup] = process.argv.slice(2)
const endpoint = new URL(backend)
assert.equal(endpoint.protocol, 'http:')
assert.equal(endpoint.hostname, '127.0.0.1')

let handler
const server = http.createServer((req, res) => handler(req, res))
server.listen(0, '127.0.0.1')
await once(server, 'listening')
const origin = `http://127.0.0.1:${server.address().port}`
handler = createConsoleHandler({
  origin,
  health: () => ({ phase: 'ready' }),
  request: async (route, body, admin) => {
    assert.equal(admin, true)
    const headers = { Authorization: `Bearer ${process.env.QQ_MEMORY_DEMO_TOKEN}` }
    if (body !== undefined) headers['Content-Type'] = 'application/json'
    const response = await fetch(new URL(route, endpoint), {
      method: body === undefined ? 'GET' : 'POST',
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const data = await response.json()
    if (!response.ok) throw Object.assign(new Error('Preview backend rejected the call'), {
      status: response.status, detail: data.detail,
    })
    return data
  },
})

try {
  const html = await (await fetch(origin)).text()
  assert.match(html, /view-backups/)
  assert.equal((await fetch(origin + '/episodes.js')).status, 200)
  const token = html.match(/name="console-token" content="([a-f0-9]{64})"/)[1]
  const headers = { 'X-Console-Token': token }
  const scoped = '/api/personal-projects?' + new URLSearchParams({ bot_id: bot, user_id: peer })
  assert.equal((await fetch(origin + scoped)).status, 401)
  const projectsResponse = await fetch(origin + scoped, { headers })
  assert.equal(projectsResponse.status, 200)
  const projects = await projectsResponse.json()
  assert.equal(projects.character_id, role)
  assert.equal(projects.projects.length, 1)
  assert.equal(projects.projects[0].shared_words, '先看清收势，再找机会反击。')

  const listing = await (await fetch(origin + '/api/backups', { headers })).json()
  assert(listing.entries.some(entry => entry.id === backup))
  const rehearsalResponse = await fetch(origin + '/api/backups', {
    method: 'POST',
    headers: { ...headers, Origin: origin, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      operation: 'rehearse', id: backup, mode: 'empty',
      scope: { bot_id: bot, user_id: peer, character_id: role },
    }),
  })
  assert.equal(rehearsalResponse.status, 200)
  const rehearsal = await rehearsalResponse.json()
  const projectsCheck = rehearsal.checks.find(item => item.kind === 'character_project')
  assert.equal(projectsCheck.expected, 1)
  assert.equal(projectsCheck.matched, 1)
  assert.equal(projectsCheck.examples[0].evidence.delivered, '先看清收势，再找机会反击。')
  console.log('QQ memory console, backend, and backup rehearsal passed')
} finally {
  server.closeAllConnections()
  await new Promise(resolve => server.close(resolve))
}
