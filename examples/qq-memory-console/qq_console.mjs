/** Local management surface. Browser credentials never authorize OneBot or the Host. */
import fs from 'node:fs'
import path from 'node:path'
import { randomBytes, timingSafeEqual } from 'node:crypto'
import { fileURLToPath } from 'node:url'

const assets = path.join(path.dirname(fileURLToPath(import.meta.url)), 'qq-console')
const files = { '/reflection.js':['reflection.js','text/javascript'], '/dispatch.js':['dispatch.js','text/javascript'], '/interests.js':['interests.js','text/javascript'], '/interaction.js':['interaction.js','text/javascript'], '/fun.js':['fun.js','text/javascript'], '/selected_features.js':['selected_features.js','text/javascript'], '/topic_archives.js':['topic_archives.js','text/javascript'], '/image_memory.js':['image_memory.js','text/javascript'], '/peer_proactive.js':['peer_proactive.js','text/javascript'], '/tools.js':['tools.js','text/javascript'], '/knowledge.js':['knowledge.js','text/javascript'], '/affect.js':['affect.js','text/javascript'], '/episodes.js':['episodes.js','text/javascript'], '/': ['index.html', 'text/html'], '/console.js': ['console.js', 'text/javascript'], '/console.css': ['console.css', 'text/css'],
  '/sticker_backup.js':['sticker_backup.js','text/javascript'], '/sticker_backup_file.mjs':['sticker_backup_file.mjs','text/javascript'],
  '/history_export.mjs': ['history_export.mjs', 'text/javascript'], '/groups.js':['groups.js','text/javascript'],
  '/cards.js':['cards.js','text/javascript'], '/character_card_file.mjs':['character_card_file.mjs','text/javascript'],
  '/group_memory.js':['group_memory.js','text/javascript'], '/memory_maintenance.js':['memory_maintenance.js','text/javascript'], '/peer_memory_maintenance.js':['peer_memory_maintenance.js','text/javascript'], '/reminders.js':['reminders.js','text/javascript'], '/reading.js':['reading.js','text/javascript'], '/video.js':['video.js','text/javascript'] }
const api = { '/api/reflection':'/qq/reflection', '/api/dispatch':'/qq/dispatch', '/api/heybox-session':'/qq/heybox-session', '/api/interests':'/qq/interests', '/api/interaction':'/qq/interaction','/api/group-interaction':'/qq/group/interaction', '/api/meme-studio':'/qq/meme-studio','/api/group-meme-studio':'/qq/group/meme-studio','/api/games':'/qq/games','/api/group-games':'/qq/group/games', '/api/model-usage':'/qq/model-usage','/api/plugins':'/qq/plugins','/api/group-plugins':'/qq/group/plugins', '/api/topic-archives':'/qq/topic-archives','/api/group-topic-archives':'/qq/group/topic-archives', '/api/image-memory':'/qq/image-memory','/api/group-image-memory':'/qq/group/image-memory', '/api/peer-proactive':'/qq/peer-proactive', '/api/tools':'/qq/tools','/api/group-tools':'/qq/group/tools', '/api/knowledge':'/qq/knowledge','/api/group-knowledge':'/qq/group/knowledge', '/api/affect':'/qq/affect','/api/group-affect':'/qq/group/affect', '/api/episodes':'/qq/episodes','/api/group-episodes':'/qq/group/episodes', '/api/backups':'/qq/backups', '/api/overview': '/qq/console', '/api/conversations': '/qq/conversations',
  '/api/turn-details':'/qq/turn-details', '/api/reflection-history':'/qq/reflection/history',
  '/api/shared-projects':'/qq/shared-projects',
  '/api/episode-moments':'/qq/episodes/moments',
  '/api/personal-projects':'/qq/episodes/personal-projects',
  '/api/queue-settings':'/qq/queue-settings', '/api/history': '/qq/history', '/api/memory': '/qq/memory', '/api/reminders':'/qq/reminders', '/api/settings': '/qq/settings', '/api/friends': '/qq/friends',
  '/api/stickers': '/qq/stickers', '/api/peer-memory': '/qq/peer-memory', '/api/topic': '/qq/topic', '/api/binding': '/qq/binding',
  '/api/memory-review': '/qq/memory-review', '/api/peer-memory-maintenance':'/qq/peer-memory/maintenance', '/api/peer-control': '/qq/peer-control', '/api/statistics': '/qq/statistics',
  '/api/groups':'/qq/groups', '/api/group-reminders':'/qq/group/reminders', '/api/group-overview':'/qq/group/console', '/api/group-settings':'/qq/group/settings', '/api/group-history':'/qq/group/history', '/api/group-profile':'/qq/group/profile', '/api/group-active-topic':'/qq/group/active-topic',
  '/api/character-cards':'/qq/character-cards', '/api/group-memory':'/qq/group/memory', '/api/group-memory-maintenance':'/qq/group/memory/maintenance', '/api/reading':'/qq/reading', '/api/reading-history':'/qq/reading/history', '/api/reading-preview':'/qq/reading/preview', '/api/video':'/qq/video', '/api/proactive':'/qq/proactive' }

export function createConsoleHandler({ health, request, friends = async () => { throw Error('QQ is offline') }, groups = async()=>{throw Error('QQ is offline')},
  queueStatus=()=>null, replyTiming=()=>null, turnTiming=()=>null, diagnostics=()=>[], botId = () => '', origin = 'http://127.0.0.1:18082' }) {
  const token = randomBytes(32).toString('hex')
  const json = (res, code, value) => { res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' }); res.end(JSON.stringify(value)) }
  return async (req, res) => {
    res.setHeader('Cache-Control', 'no-store')
    res.setHeader('X-Frame-Options', 'DENY')
    res.setHeader('X-Content-Type-Options', 'nosniff')
    res.setHeader('Referrer-Policy', 'no-referrer')
    res.setHeader('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
    if (!['127.0.0.1', '::1', '::ffff:127.0.0.1'].includes(req.socket.remoteAddress)
        || req.headers.host !== new URL(origin).host || (req.headers.origin && req.headers.origin !== origin)
        || req.headers['sec-fetch-site'] === 'cross-site') return json(res, 403, { error: '仅允许本机管理面板访问' })
    const url = new URL(req.url, origin)
    if (req.method === 'GET' && url.pathname === '/health') return json(res, 200, health())
    if (req.method === 'GET' && files[url.pathname]) {
      const [name, mime] = files[url.pathname]
      let body = fs.readFileSync(path.join(assets, name), 'utf8')
      if (name === 'index.html') body = body.replace('__CONSOLE_TOKEN__', token)
      res.writeHead(200, { 'Content-Type': mime + '; charset=utf-8' }); res.end(body); return
    }
    const supplied = String(req.headers['x-console-token'] || '')
    if (!/^[a-f0-9]{64}$/.test(supplied) || !timingSafeEqual(Buffer.from(supplied), Buffer.from(token)))
      return json(res, 401, { error: '管理连接已更新，请刷新本页面' })
    const route = api[url.pathname]
    if (!route || !['GET', 'POST'].includes(req.method)) return json(res, 404, { error: '没有这个管理接口' })
    const writable = ['/api/reading-preview','/api/reflection','/api/dispatch','/api/heybox-session','/api/interests','/api/interaction','/api/group-interaction','/api/meme-studio','/api/group-meme-studio','/api/games','/api/group-games','/api/plugins','/api/group-plugins','/api/topic-archives','/api/group-topic-archives','/api/image-memory','/api/group-image-memory','/api/peer-proactive','/api/tools','/api/group-tools','/api/knowledge','/api/group-knowledge','/api/affect','/api/group-affect','/api/episodes','/api/group-episodes','/api/backups', '/api/queue-settings', '/api/group-reminders', '/api/group-active-topic', '/api/settings', '/api/group-settings', '/api/group-profile', '/api/group-memory', '/api/group-memory-maintenance', '/api/reading', '/api/video', '/api/proactive', '/api/character-cards', '/api/memory', '/api/stickers', '/api/peer-memory', '/api/topic', '/api/binding', '/api/memory-review', '/api/reminders', '/api/peer-memory-maintenance', '/api/peer-control'].includes(url.pathname)
    if ((req.method === 'POST' && !writable) || (req.method === 'GET' && ['/api/reading-preview','/api/queue-settings', '/api/group-active-topic', '/api/settings', '/api/group-settings', '/api/topic'].includes(url.pathname)))
      return json(res, 405, { error: '不支持此操作' })
    try {
      let body, query = ''
      if (req.method === 'POST') {
        if (req.headers.origin !== origin || !String(req.headers['content-type']).startsWith('application/json'))
          return json(res, 403, { error: '请从本机面板保存设置' })
        const parts = []; let size = 0
        for await (const part of req) {
          size += part.length
          if (size > (url.pathname === '/api/stickers' ? 4 * 1024 * 1024 + 4096 : ['/api/plugins','/api/group-plugins'].includes(url.pathname)?120000:url.pathname === '/api/character-cards' ? 65536 : ['/api/topic-archives','/api/group-topic-archives','/api/image-memory','/api/group-image-memory'].includes(url.pathname) ? 16384 : ['/api/knowledge','/api/group-knowledge'].includes(url.pathname) ? 7200000 : 8192)) return json(res, 413, { error: '提交内容过长' })
          parts.push(part)
        }
        try { body = JSON.parse(Buffer.concat(parts).toString('utf8')) }
        catch { return json(res, 400, { error: '提交内容格式错误' }) }
        if (url.pathname === '/api/settings' && body?.allowed_users?.includes(botId()))
          return json(res, 400, { error: '白名单应填写与你聊天的日常账号，不能填写机器人自己的 QQ 号' })
        if (url.pathname === '/api/stickers' && ['backup_preview','backup_restore'].includes(body?.operation)) {
          if (!/^[1-9]\d{4,11}$/.test(botId() || '') || body.expected_bot_id !== botId() || Object.hasOwn(body,'bot_id'))
            return json(res,400,{error:'请先登录当前机器人 QQ；导入目标由本机连接确定'})
          const {expected_bot_id,...fields}=body
          body = {...fields,bot_id:botId()}
        }
      } else if (url.pathname==='/api/reflection-history') {
        const keys=[...url.searchParams.keys()]
        if (!url.searchParams.get('character_id') || new Set(keys).size!==keys.length || keys.some(key=>!['character_id','q','status','before'].includes(key)))
          return json(res,400,{error:'选读历史查询参数无效'})
        query='?'+url.searchParams.toString()
      } else if (url.pathname==='/api/turn-details') {
        const keys=['kind','bot_id','target_id','character_id','id']
        if(url.searchParams.size!==keys.length||keys.some(key=>url.searchParams.getAll(key).length!==1))
          return json(res,400,{error:'处理详情的会话范围无效'})
        query='?'+url.searchParams.toString()
      } else if (url.pathname==='/api/shared-projects') {
        const detail=url.searchParams.has('project_id'),version=url.searchParams.has('version')
        const fields=['bot_id','user_id',...(detail?['project_id']:[]),...(version?['version']:[])]
        if((version&&!detail)||url.searchParams.size!==fields.length||fields.some(key=>url.searchParams.getAll(key).length!==1))
          return json(res,400,{error:'共同项目必须属于当前好友会话'})
        query='?'+url.searchParams.toString()
      } else if (['/api/episode-moments','/api/personal-projects'].includes(url.pathname)) {
        const moments=url.pathname==='/api/episode-moments'
        const allowed=moments?['before','period','project_id']:['project','before','period']
        const fields=['bot_id','user_id',...allowed.filter(key=>url.searchParams.has(key))]
        if((!moments&&(url.searchParams.has('before')||url.searchParams.has('period'))&&!url.searchParams.has('project'))||
          url.searchParams.size!==fields.length||fields.some(key=>url.searchParams.getAll(key).length!==1))
          return json(res,400,{error:'共同经历必须属于一个好友会话'})
        query='?'+url.searchParams.toString()
      } else if (['/api/reflection','/api/dispatch','/api/interests','/api/interaction','/api/group-interaction','/api/meme-studio','/api/group-meme-studio','/api/games','/api/group-games','/api/model-usage','/api/plugins','/api/group-plugins','/api/topic-archives','/api/group-topic-archives','/api/image-memory','/api/group-image-memory','/api/peer-proactive','/api/tools','/api/group-tools','/api/knowledge','/api/group-knowledge','/api/affect','/api/group-affect','/api/episodes','/api/group-episodes','/api/group-reminders', '/api/history', '/api/group-history', '/api/group-profile', '/api/group-memory', '/api/group-memory-maintenance', '/api/reading', '/api/reading-history', '/api/video', '/api/proactive', '/api/statistics', '/api/peer-memory', '/api/binding', '/api/memory-review', '/api/reminders', '/api/peer-memory-maintenance', '/api/peer-control'].includes(url.pathname)) {
        const keys = ['/api/interaction','/api/group-interaction','/api/meme-studio','/api/group-meme-studio','/api/games','/api/group-games'].includes(url.pathname)?['bot_id',url.pathname.startsWith('/api/group-')?'group_id':'user_id']:url.pathname==='/api/model-usage'?['days','kind','target','feature']:['/api/plugins','/api/group-plugins'].includes(url.pathname)?['bot_id',url.pathname==='/api/group-plugins'?'group_id':'user_id']:['/api/topic-archives','/api/group-topic-archives'].includes(url.pathname) ? ['bot_id',url.pathname==='/api/group-topic-archives'?'group_id':'user_id'] : ['/api/image-memory','/api/group-image-memory'].includes(url.pathname) ? ['bot_id',url.pathname==='/api/group-image-memory'?'group_id':'user_id','q'] : url.pathname === '/api/history' ? ['bot_id', 'user_id', 'character_id', 'before', 'q', 'status', 'start', 'end']
          : url.pathname === '/api/group-history' ? ['bot_id','group_id','character_id','before','q','status'] : ['/api/group-memory','/api/group-memory-maintenance'].includes(url.pathname) ? ['bot_id','group_id','character_id'] : url.pathname === '/api/reading-history' ? ['character_id','q','scope','before'] : ['/api/reflection','/api/reading','/api/interests'].includes(url.pathname) ? ['character_id'] : url.pathname === '/api/video' ? ['character_id','q'] : url.pathname === '/api/proactive' ? ['bot_id'] : ['/api/group-image-memory','/api/group-tools','/api/group-knowledge','/api/group-affect','/api/group-episodes','/api/group-profile','/api/group-reminders'].includes(url.pathname) ? ['bot_id','group_id'] : url.pathname === '/api/statistics' ? ['bot_id', 'user_id', 'start', 'end'] : ['bot_id', 'user_id']
        if ([...url.searchParams.keys()].some(k => !keys.includes(k)))
          return json(res, 400, { error: '无效的搜索条件' })
        query = '?' + url.searchParams.toString()
      } else if (url.search) return json(res, 400, { error: '无效的请求参数' })
      const result = url.pathname === '/api/friends' ? await friends() : url.pathname === '/api/groups' ? await groups() : await request(route + query, body, true)
      if(url.pathname==='/api/turn-details')return json(res,200,{...result,gateway_timing:turnTiming(result.turn)})
      return json(res, 200, url.pathname === '/api/overview' ? { ...result, gateway: health(), queue:queueStatus(), reply_timing:replyTiming(), gateway_diagnostics:diagnostics() } : result)
    } catch (error) {
      if(url.pathname==='/api/turn-details'&&error.status===404)return json(res,404,{error:'记录不存在或不属于当前会话；请刷新会话记录。'})
      if(url.pathname==='/api/shared-projects'&&url.searchParams.has('project_id')&&error.status===404)
        return json(res,404,{error:'该共同项目在当前会话中不可用，请重新读取'})
      if(url.pathname==='/api/episode-moments'&&url.searchParams.has('before')&&error.status===404)
        return json(res,404,{error:'共同经历已变化，请从最新记录查看'})
      if (url.pathname === '/api/friends') return json(res, 503, { error: '无法读取 QQ 好友列表，请确认机器人 QQ 在线并稍后刷新' })
      if (url.pathname === '/api/groups') return json(res,503,{error:'无法读取群列表，请确认机器人 QQ 已登录并加入目标群'})
      const code = [400, 409, 413, 422, 502].includes(error.status) ? error.status : 503
      return json(res, code, { error: error.status === 404 ? '请重启 Amadeus 加载新版 QQ 管理接口；QQ 小号可以保持登录'
        : code !== 503 ? error.detail || '内容无效，请刷新后检查输入' : 'Amadeus 后台尚未就绪，请检查主程序与聊天连接' })
    }
  }
}
