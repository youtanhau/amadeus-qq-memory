'use strict'
// Backup controls are kept in this existing asset so the live prior gateway can
// show the not-loaded state before its static route map is refreshed.
const $ = id => document.getElementById(id)
const state = { view: 'overview', overview: null, settings: null, memory: null, review: null, memoryScope: 'shared', selected: null, binding: null, characters: [], page: null, turns: [], conversations: [], busy: false, topicBusy: false, conversationSignature: '', offline: false, expired: false, friends: null }
const titles = { dispatch:'私聊派发到群', extensions:'自动归档、文件与插件','model-usage':'调用与性能统计', 'topic-archives':'话题档案', 'image-memory':'图片内容记忆', 'peer-proactive':'主动私聊陪伴', tools:'工具与扩展', knowledge:'文件知识库', affect:'情绪与相处状态', episodes:'长期情景记忆', overview: '连接概览', chats: '会话记录', groups:'群聊', 'group-memory':'群友长期记忆', reading:'阅读与兴趣', reminders:'定时提醒', cards:'人物卡管理', usage: '回复统计', memory: '个人记忆', stickers: '美图与表情', backups:'备份与恢复', settings: '设置' }
const statuses = { generating: '正在生成', generated: '已生成，未发送', held: '暂存，等你说可以发', sending: '正在发送', sent: '已发送', failed: '回复失败', uncertain: '结果未确认', cancelled:'已取消，未发送',observed:'本地观察，未发送',silent:'模型决定不发言' }
state.usage = null; state.usagePeer = null; state.usageRequest = 0; state.historyRequest = 0
function text(id, value) { $(id).textContent = value }
function node(tag, cls, value) { const n = document.createElement(tag); if (cls) n.className = cls; if (value != null) n.textContent = value; return n }
function date(value) { return value ? new Date(value * 1000).toLocaleString('zh-CN') : '暂无' }
function turnFailureText(turn) {
  if(turn.state==='uncertain')return '此条结果未确认，请先检查 QQ 实际消息；不会自动重发。'
  if(turn.error==='APITimeoutError')return '聊天模型回复超时'+(turn.search_state?'；本条工具查询状态见上方。':'，未收到完整回复。')+'不会自动重试，可从 QQ 发一条新消息。'
  if(turn.error==='shared_project_changed')return '共同项目在发送前发生了变化，这条回复已取消。'
  if(turn.error==='APIConnectionError')return '聊天模型连接失败，请检查当前聊天连接与代理；不会自动重试。'
  return '处理失败，请检查聊天连接；需要重试时请从 QQ 发送一条新消息。'
}
function role(id) { return id === 'kurisu' ? '红莉栖' : state.characters.find(c => c.character_id === id)?.name || ({ 'lou-codevein2': '露', 'lou-red-codevein2': '红露' })[id] || id }
function error(message) { text('global-error', message); $('global-error').hidden = false }
function notify(message) { text('notice', message); $('notice').hidden = false; setTimeout(() => { $('notice').hidden = true }, 6000) }
async function api(route, body) {
  const r = await fetch('/api/' + route, { method: body ? 'POST' : 'GET', headers: {
    'X-Console-Token': document.querySelector('meta[name="console-token"]').content,
    ...(body ? { 'Content-Type': 'application/json' } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) })
  const value = await r.json(); if (r.status === 401) state.expired = true; if (!r.ok) throw Error(value.error || '读取失败'); return value
}
async function guard(work) { try { $('global-error').hidden = true; return await work() } catch (e) { error(e.message) } }
function renderOverview(data) {
  state.overview = data
  renderFeedbackLoading(false)
  $('sticker-backup-panel').hidden=!data.capabilities?.sticker_backup
  document.querySelector('[data-view="reminders"]').disabled = !data.capabilities?.reminders
  const g = data.gateway, stats = data.statistics, counts = stats.counts
  const name = data.character.short_name || data.character.display_name || data.character.character_id
  const connected = g.qqConnected && g.backendReady
  const anyEnabled = data.settings.enabled || g.groupEnabled
  $('history-status').disabled = !data.capabilities?.history_status
  $('local-command-guide').hidden = !data.capabilities?.local_commands
  $('self-memory-guide').hidden = !data.capabilities?.self_memory_commands
  $('binding-panel').hidden = !data.capabilities?.peer_binding || !state.selected
  renderTopic()
  const qqState=({protocol_offline:'QQ 协议未连接',identifying_account:'正在识别 QQ 账号',account_mismatch:'QQ 账号与绑定不符'})[g.qqConnectionState]||'QQ 协议未就绪'
  text('qq-status', g.qqConnected ? '已连接' : qqState); text('backend-status', g.backendReady ? '已就绪' : '等待启动')
  text('character', name); text('sent-total', counts.sent || 0); text('hero-title', name + '，在 QQ 上陪你聊天')
  text('connection-badge', !anyEnabled ? '私聊与群聊均未接收' : !connected ? '等待连接' : g.quiet ? '每日免打扰时段' : !data.settings.enabled ? '群聊已启用 · 私聊暂停' : '所有连接已就绪')
  text('side-state', !anyEnabled ? '已暂停' : !connected ? '等待连接' : g.quiet ? '免打扰中' : '连接正常')
  $('side-dot').classList.toggle('online', connected && anyEnabled && !g.quiet)
  text('phase', g.quiet && g.phase === 'ready' ? '免打扰中，新消息不触发模型' : g.phase === 'cooldown' ? '等待回复间隔 · 约 ' + Math.max(0, Math.ceil(g.cooldownUntil - Date.now() / 1000)) + ' 秒'
    : g.phase === 'collecting' ? '等待连发消息 · ' + (g.collectCount || 1) + ' 条 · 约 ' + Math.max(0, Math.ceil(g.collectUntil - Date.now() / 1000)) + ' 秒'
    : g.phase==='waiting_login'||g.phase==='ready'&&!g.qqConnected ? qqState : ({ ready: '等待新消息', loading_video: '正在获取 QQ 视频', generating: '正在生成回复／识别附件', sending: '正在发送文字', synthesizing_voice: '文字已发送，正在合成角色语音', sending_voice: '正在发送语音条', checking_reminders:'检查到点提醒', sending_reminder:'正在发送定时提醒' })[g.phase] || g.phase)
  text('queued', data.queue?data.queue.waiting:g.queued || 0); text('last-reply', g.lastReplyAt ? new Date(g.lastReplyAt).toLocaleString('zh-CN') : '尚无新回复')
  renderQueueDetails(data)
  renderReplyTiming(data.reply_timing)
  renderDiagnostics(data)
  text('last-error', [g.lastError,g.dropped?'本次运行因队列已满跳过 '+g.dropped+' 条消息；可降低观察档位。':''].filter(Boolean).join(' · ') || '无'); text('model', [data.model.provider, data.model.name].filter(Boolean).join(' · ') || '跟随 Amadeus')
  $('usage-controls').hidden = !data.capabilities?.statistics_report
  $('usage-backend-note').hidden = !!data.capabilities?.statistics_report
  for (const id of ['history-start','history-end']) $(id).disabled = !data.capabilities?.statistics_report
  if (!state.settings) {
    state.settings = data.settings; $('enabled').checked = data.settings.enabled; $('allowed-users').value = data.settings.allowed_users.join('\n')
    $('quote-replies').checked = data.settings.quote_replies ?? false
    $('context-turns').value = data.settings.context_turns ?? 6
    $('reply-interval').value = data.settings.reply_interval_seconds ?? 0
    $('merge-window').value = data.settings.merge_window_seconds ?? 2
    $('merge-window').disabled = !Object.hasOwn(data.settings, 'merge_window_seconds')
    $('receive-images').checked = data.settings.receive_images ?? true
    $('send-stickers').checked = data.settings.send_stickers ?? false
    $('sticker-online').checked = data.settings.sticker_online ?? false
    $('auto-collect-settings').hidden=!data.capabilities?.sticker_learning
    $('auto-collect-stickers').checked=data.settings.auto_collect_stickers===true
    $('receive-voice').checked = data.settings.receive_voice ?? false
    $('voice-reply').value = data.settings.voice_reply ?? 'never'
    // A live pre-update backend still owns the current settings contract.
    const voiceReady = Object.hasOwn(data.settings, 'receive_voice')
    $('receive-voice').disabled = !voiceReady; $('voice-reply').disabled = !voiceReady
    $('voice-backend-note').hidden = voiceReady
    $('auto-web-settings').hidden=!Object.hasOwn(data.settings,'auto_web');$('auto-web').checked=data.settings.auto_web===true
    $('web-search').checked = data.settings.web_search ?? false
    const webReady = Object.hasOwn(data.settings, 'web_search')
    $('web-search').disabled = !webReady; $('web-backend-note').hidden = webReady
    $('quiet-enabled').checked = data.settings.quiet_enabled ?? false
    $('quiet-start').value = data.settings.quiet_start ?? '23:00'; $('quiet-end').value = data.settings.quiet_end ?? '08:00'
    const quietReady = Object.hasOwn(data.settings, 'quiet_enabled')
    for (const id of ['quiet-enabled', 'quiet-start', 'quiet-end']) $(id).disabled = !quietReady
    $('quiet-backend-note').hidden = quietReady
    if (state.friends) renderFriends()
  }
}
function queueAge(seconds){
  if(seconds===null||!Number.isFinite(seconds))return '暂无时长'
  const whole=Math.max(0,Math.floor(seconds))
  return whole<60?whole+' 秒':whole<3600?Math.floor(whole/60)+' 分 '+whole%60+' 秒':Math.floor(whole/3600)+' 小时 '+Math.floor(whole%3600/60)+' 分'
}
function replySeconds(value){return Number.isFinite(value)?value.toFixed(1)+' 秒':'—'}
function renderReplyTiming(timing){
  const rows=$('reply-timing-rows');rows.replaceChildren()
  $('reply-timing-values').hidden=!timing
  $('reply-timing-history').hidden=!timing||!timing.samples.length
  text('reply-timing-summary','')
  if(!timing){text('reply-timing-status','当前网关尚未加载耗时分析；刷新页面不会重启聊天，加载新版网关后开始记录。');return}
  text('reply-timing-status',timing.completed_batches?`本次网关运行最近 ${timing.completed_batches}/${timing.capacity} 批；以下均值仅统计其中 ${timing.successful_dialogue_batches} 批成功投递的对话回复。`:'尚无完成批次。正常聊天后自动记录，不需要发送测试消息。')
  for(const key of ['queue','backend','delivery','total'])text('reply-timing-'+key,replySeconds(timing.mean[key+'_seconds']))
  text('reply-timing-summary',timing.successful_dialogue_batches?'对话总耗时中位数 '+replySeconds(timing.median_total_seconds)+' · 最长 '+replySeconds(timing.max_total_seconds):'暂未形成成功对话均值；本地指令和未发送批次单独列在明细中。')
  const outcomes={sent:'已发送',generated:'已生成未投递',observed:'本地观察',silent:'未发言',failed:'后台或认领失败',uncertain:'投递未确认',cooldown:'冷却跳过',group_paused:'群已暂停',cancelled:'已取消',not_sent:'未发送'}
  for(const item of timing.samples){
    const row=node('tr'),result=node('td','',outcomes[item.outcome]||'未发送')
    if(['failed','uncertain'].includes(item.outcome))result.className='status-attention'
    row.append(node('td','',date(item.ended_at)),node('td','',item.scope==='group'?'群聊':'私聊'),node('td','',({dialogue:'对话',command:'本地指令',observation:'本地观察'})[item.kind]||'未分类'),result,node('td','',item.originals),...['queue','backend','delivery','total'].map(key=>node('td','',replySeconds(item[key+'_seconds']))))
    rows.append(row)
  }
}
function renderQueueDetails(data){
  renderQueuePolicy(data)
  const queue=data.queue,body=$('queue-details-rows')
  body.replaceChildren()
  $('queue-details-table').hidden=!queue||!queue.sources.length
  $('queue-details-empty').hidden=!queue||queue.sources.length>0
  if(!queue){
    const total=Number.isFinite(data.gateway?.queued)?data.gateway.queued+' 条':'暂不可用'
    text('queue-details-summary','当前网关只提供原有等待总数：'+total)
    text('queue-details-status','排队详情代码已安装，当前网关尚未加载；来源和本机等待时长暂不可用。队列清空后可运行 outputs/Load-QQ-Queue-Details.cmd，入口会检查其他任务也已空闲。')
    return
  }
  text('queue-details-status','采样时间：'+date(queue.sampled_at)+'。等待时长从本机接收开始计算，包含合并等待和冷却；不是模型预计完成时间。'+(queue.persistence?.enabled?' 本地落盘：待处理 '+queue.persistence.waiting+' 条，重启恢复 '+queue.persistence.recovered+' 条，结果待核对 '+queue.persistence.uncertain+' 条（不自动重试）。':''))
  text('queue-details-summary',`等待 ${queue.waiting} 条原消息（私聊 ${queue.private_waiting} / 群聊 ${queue.group_waiting}） · 正在处理 ${queue.processing_batches} 批、${queue.processing} 条原消息 · 最早等待：${queue.waiting?queueAge(queue.oldest_wait_seconds):'无排队'} · 本次容量上限累计跳过 ${queue.capacity_dropped} 条`+(Number.isFinite(queue.expired_group_skipped)?` · 按群等待时限跳过 ${queue.expired_group_skipped} 条`:'')+(Number.isFinite(queue.superseded_group_skipped)?` · 跟进新消息跳过 ${queue.superseded_group_skipped} 条`:''))
  for(const source of queue.sources){
    const row=node('tr'),name=node('td')
    name.append(node('strong','',(source.kind==='group'?'群聊 ':'私聊 ')+source.target_id),node('small','muted','机器人 '+source.bot_id))
    row.append(name,node('td','',source.waiting),node('td','',source.processing),node('td','',source.kind==='group'?source.mentioned_waiting:'—'),node('td','',source.waiting?queueAge(source.oldest_wait_seconds):'无排队'))
    body.append(row)
  }
}
function renderQueuePolicy(data){
  const policy=data?.queue?.policy,ready=Boolean(policy&&data?.capabilities?.queue_policy)
  $('queue-policy-fields').disabled=!ready||Boolean(state.queuePolicySaving)
  if(!ready){state.queuePolicySnapshot=null;text('queue-policy-live','队列规则设置尚未加载；加载新版后可读取和保存，当前消息仍按原规则处理。');return}
  if(!state.queuePolicySnapshot){
    state.queuePolicySnapshot={...policy};$('queue-policy-priority').value=policy.priority;$('queue-policy-ttl').value=String(policy.group_idle_ttl_seconds);$('queue-policy-latest').checked=policy.follow_latest===true
  }
  text('queue-policy-live','网关当前读到：'+(policy.priority==='direct_first'?'私聊和队首呼叫（@或QQ昵称／群名片）优先':'按到达顺序')+'；跟进最新消息：'+(policy.follow_latest?'开启':'关闭')+'；群文字等待时限：'+(policy.group_idle_ttl_seconds?policy.group_idle_ttl_seconds+' 秒':'沿用原规则，不额外缩短')+'。')
}
async function refresh() {
  try {
    renderOverview(await api('overview'))
    if (state.offline) { $('global-error').hidden = true; state.offline = false }
  } catch (e) {
    state.offline = true; error(e.message); text('side-state', '等待连接'); $('side-dot').classList.remove('online')
    renderFeedbackLoading(true)
    $('queue-details-status').textContent='连接暂不可用，下方是上次读取的快照，排队数与时长可能已经变化。'
    text('reply-timing-status','连接暂不可用；下方保留上次读取的耗时快照，不代表当前连接状态。')
    text('group-budget-usage','连接暂不可用；请重新读取后查看当前共享预算用量。')
    $('queue-policy-fields').disabled=true
    text('queue-policy-live','连接暂不可用，待重新读取实际规则后再保存。')
    text('backend-status', '未就绪'); text('connection-badge', '等待后台连接'); return
  }
  if (state.view === 'chats') try { await conversations() } catch (e) { error(e.message) }
  if (state.view === 'groups') try { await refreshGroupActivity() } catch (e) { error(e.message) }
  if (state.view === 'reminders') try { await loadReminders() } catch (e) { error(e.message) }
  if (state.view === 'affect') try { await loadAffectScope(true) } catch (e) { error(e.message) }
  if (state.view === 'peer-proactive' && state.overview?.capabilities?.peer_proactive) try { await loadPeerProactiveScope(true) } catch (e) { error(e.message) }
}
async function selectView(view) {
  state.view = view; text('page-title', titles[view]); $('global-error').hidden = true
  document.querySelectorAll('.view').forEach(n => { n.hidden = n.id !== 'view-' + view })
  document.querySelectorAll('.nav').forEach(n => n.classList.toggle('active', n.dataset.view === view))
  await guard(async () => {
    if (view === 'chats') await conversations()
    if (view === 'memory') await loadMemory()
    if (view === 'stickers') await loadStickers()
    if (view === 'usage') await loadUsage()
    if (view === 'groups') await loadGroupConsole()
    if(view==='dispatch')await loadDispatch()
    if (view === 'group-memory') await loadGroupMemory()
    if (view === 'reading') await loadReading()
    if (view === 'reminders') await loadReminders()
    if (view === 'cards') await loadCards()
    if(view==='backups')await loadBackupCenter()
    if(view==='episodes')await loadEpisodes()
    if(view==='affect')await loadAffect()
    if(view==='knowledge')await loadKnowledge()
    if(view==='topic-archives')await loadTopicArchives()
    if(view==='image-memory')await loadImageMemory()
    if(view==='extensions')await loadExtensions()
    if(view==='model-usage')await loadModelUsage()
    if(view==='tools')await loadTools()
    if(view==='fun')await loadFun()
    if(view==='peer-proactive')await loadPeerProactive()
    if (view === 'settings') { state.settings = null; renderOverview(await api('overview')) }
  })
}
function sameConversation(a, b) { return a && b && ['bot_id', 'user_id', 'character_id'].every(k => a[k] === b[k]) }
function samePeer(a, b) { return a && b && a.bot_id === b.bot_id && a.user_id === b.user_id }
async function conversations() {
  const { conversations: items } = await api('conversations')
  if(state.selected?.fromStatistics && !items.some(c=>sameConversation(c,state.selected))) items.unshift(state.selected)
  state.conversations = items; renderConversations()
  if (state.selected) await loadHistory(false, true)
}
function renderConversations() {
  const filter=$('conversation-filter').value.trim().toLocaleLowerCase()
  const items=state.conversations.filter(c=>!filter || [c.user_id,c.bot_id,role(c.character_id),c.character_id,c.preview].join(' ').toLocaleLowerCase().includes(filter))
  text('conversation-count',filter?items.length+' / '+state.conversations.length:items.length)
  const signature = JSON.stringify([items, state.selected, filter])
  if (signature !== state.conversationSignature) {
  $('conversation-list').replaceChildren(...items.map(c => {
    const button = node('button', 'conversation' + (sameConversation(c, state.selected) ? ' selected' : ''))
    button.append(node('span', '', 'QQ ' + c.user_id + (c.peer_paused ? ' · 已单独暂停' : '')), node('span', 'preview', c.preview), node('small', '', role(c.character_id) + ' · ' + (c.fromStatistics ? '统计范围内 '+c.turns+' 批' : c.turns + ' 条 · ' + date(c.updated_at))))
    button.addEventListener('click', () => guard(() => openConversation(c)))
    return button
  }))
  if (!items.length) $('conversation-list').append(node('p', 'empty', filter ? '没有匹配的会话，请换 QQ 号、角色名或关键词。' : '收到第一条好友私聊后，会话会出现在这里。'))
  state.conversationSignature = signature
  }
}
async function openConversation(selected, range = null) {
  state.selected = selected; state.page = null; state.binding = null; renderTopic()
  $('search').value = ''; $('history-status').value = ''
  $('history-start').value = range?.start || ''; $('history-end').value = range?.end || ''
  await loadBinding(); await loadHistory(); renderConversations()
}
function localDay(value) {
  return value.getFullYear() + '-' + String(value.getMonth()+1).padStart(2,'0') + '-' + String(value.getDate()).padStart(2,'0')
}
function usagePreset(days) {
  const end = new Date(), start = new Date(end); start.setDate(start.getDate()-days+1)
  $('usage-start').value = localDay(start); $('usage-end').value = localDay(end)
}
async function loadUsage() {
  if (!state.overview?.capabilities?.statistics_report) return
  const request = ++state.usageRequest
  if (!$('usage-start').value && !$('usage-end').value) usagePreset(7)
  const params = new URLSearchParams({start:$('usage-start').value, end:$('usage-end').value, ...(state.usagePeer || {})})
  $('usage-results').hidden = true; text('usage-scope','正在读取统计…')
  try {
    const report = await api('statistics?' + params)
    if (request !== state.usageRequest) return
    state.usage = report; renderUsage(report); $('usage-results').hidden = false
  } catch (error) {
    if (request === state.usageRequest) { state.usage = null; text('usage-scope','统计读取失败，请检查日期后重新查询。'); throw error }
  }
}
function renderUsage(report) {
  const t = report.totals
  text('usage-received',t.turns); text('usage-generated',t.generated)
  text('usage-sent',t.sent); text('usage-attention',t.attention)
  text('usage-scope',report.range.start + ' 至 ' + report.range.end + ' · ' +
    (report.peer.user_id ? 'QQ ' + report.peer.user_id + ' · 机器人 ' + report.peer.bot_id : '全部好友与机器人'))
  text('usage-count-note','包含 ' + t.messages + ' 条原消息、' + t.commands + ' 次本地指令；当前待处理 ' + t.pending + ' 批。合并消息算一批，原消息数逐条计数。')
  $('usage-all').hidden = !report.peer.user_id
  $('daily').replaceChildren(...report.days.map(day => {
    const tr = node('tr'), label = node('td'), button = node('button','secondary',day.day)
    button.setAttribute('aria-label','只看 ' + day.day)
    button.addEventListener('click',()=>guard(async()=>{ $('usage-start').value=day.day; $('usage-end').value=day.day; await loadUsage() }))
    label.append(button); tr.append(label)
    for(const key of ['turns','messages','generated','sent','attention']) tr.append(node('td','',day[key]))
    return tr
  }))
  text('usage-peers-note',report.conversations_truncated ? '按处理批次显示前 200 个会话；上方总数和每日统计仍包含全部记录。' : '按处理批次排序。同一好友的不同角色分别列出。')
  $('usage-peers').replaceChildren(...report.conversations.map(c=>{
    const tr=node('tr'), who=node('td'); who.append(node('strong','','QQ ' + c.user_id),node('small','usage-peer-meta',role(c.character_id)+' · 机器人 '+c.bot_id)); tr.append(who)
    for(const key of ['turns','sent','attention']) tr.append(node('td','',c[key]))
    const actions=node('td'), filter=node('button','secondary','仅此好友'), details=node('button','secondary','查看记录')
    filter.setAttribute('aria-label','只看好友 '+c.user_id+' · 机器人 '+c.bot_id+' · '+role(c.character_id))
    details.setAttribute('aria-label','查看 '+c.user_id+' · '+role(c.character_id)+' 的记录')
    filter.addEventListener('click',()=>guard(async()=>{state.usagePeer={bot_id:c.bot_id,user_id:c.user_id};await loadUsage()}))
    details.addEventListener('click',()=>guard(async()=>{
      state.selected=null; $('conversation-filter').value=''; await selectView('chats')
      // The report can include a conversation older than the recent conversation list.
      let selected=state.conversations.find(row=>sameConversation(row,c))
      if(!selected){selected={...c,preview:'来自统计筛选',fromStatistics:true};state.conversations.unshift(selected)}
      await openConversation(selected, report.range)
    }))
    actions.className='usage-actions'; actions.append(filter,details); tr.append(actions); return tr
  }))
  if(!report.conversations.length){const tr=node('tr'), td=node('td','empty','这个范围没有处理记录');td.colSpan=5;tr.append(td);$('usage-peers').append(tr)}
}
function appendOriginalReply(item, turn) {
  if (!turn.original || turn.original.trim() === (turn.reply || '').trim()) return
  const details = node('details')
  details.append(node('summary', '', '查看回复原文'), node('p', '', turn.original))
  item.append(details)
}
function turnView(turn) {
  const item = node('article', 'turn'), meta = node('div', 'turn-meta')
  if(turn.restored_at)item.append(node('p','media-note','从备份补回的历史 · 不自动进入当前聊天上下文'))
  if (turn.turn_kind === 'command') meta.append(node('span', 'media-note', '本地指令 · 不调用模型'))
  meta.append(node('span', '', date(turn.created_at)), node('span', turn.state === 'sent' ? 'status-sent' : 'status-attention', statuses[turn.state] || turn.state)); item.append(meta)
  if (turn.messages?.length > 1) {
    meta.prepend(node('span', 'media-note', '合并 ' + turn.messages.length + ' 条 · 一次回复'))
    for (const message of turn.messages) item.append(node('div', 'message-label', '你 · ' + date(message.timestamp)), node('div', 'message user', message.text))
  } else item.append(node('div', 'message-label', '你'), node('div', 'message user', turn.text || (turn.forward_state ? '[QQ 合并转发]' : turn.record_state ? '[QQ 语音]' : '[图片]')))
  if (turn.forward_state) item.append(node('p','media-note',({
    ready:'已读合并转发；原记录仅临时用于这个私聊',unavailable:'QQ 未返回可读的合并转发',pending:'合并转发尚未取到内容'
  })[turn.forward_state] || 'QQ 合并转发'))
  if (turn.record_state) item.append(node('p', 'media-note', turn.transcript ? '语音转写：' + turn.transcript
    : turn.record_state === 'disabled' ? 'QQ 语音识别已关闭，已提示改发文字' : '本条语音未识别成功，已提示重发或改发文字'))
  if (turn.image_state) item.append(node('p', 'media-note', ({ ready: '已将当前图片提交给模型；原图不保存在聊天记录中', failed: '图片读取失败，已告知角色', disabled: '当前已关闭 QQ 图片识别' })[turn.image_state] || '图片消息') )
  if (turn.reply_to) item.append(node('blockquote', 'quoted-message', turn.quote
    ? '引用 ' + (turn.quote.speaker === 'assistant' ? role(turn.character_id) : '你') + '：' + turn.quote.text
    : '引用内容不在此好友与角色的本机记录内'))
  if (turn.reply) item.append(node('div', 'message-label', turn.turn_kind === 'command' ? '本地指令回复' : role(turn.character_id)), node('div', 'message assistant', turn.reply))
  appendOriginalReply(item, turn)
  if (turn.sticker_id) item.append(node('p', 'media-note', '角色选择了表情包；若发送前关闭功能或移出库，会仅发送文字。实际内容请查看 QQ。'))
  if (turn.media_error) item.append(node('p', 'status-attention', turn.media_error))
  if (turn.voice_state) item.append(node('p', turn.voice_state === 'sent' ? 'media-note' : 'status-attention',
    ({ preparing: '文字已发送，正在合成语音', generated: '语音已生成，等待发送', sending: '语音正在发送', sent: '日语角色语音已确认发送', failed: '文字已发送，角色语音未生成', uncertain: '文字已发送，语音结果未知，不自动重发' })[turn.voice_state] || turn.voice_state))
  if (turn.voice_error) item.append(node('p', 'status-attention', turn.voice_error))
  if (turn.search_state) item.append(node('p', 'media-note', (turn.search_state.startsWith('recall_')?'本地阅读回忆：':'资料查询：') +
    ({ready: '已取得本次资料；读取详情仅在后台显示', unavailable:'网页正文暂不可读', failed: '搜索失败，未取得资料', empty: '未取得可引用结果',
      disabled: '相应查询功能未开启', invalid: '工具参数未通过校验，不代表链接已失效', recall_ready:'已找到本会话可用的旧摘要，未联网', recall_empty:'未找到匹配的旧摘要，未联网', recall_invalid:'本地查询词无效，未联网', ...toolQueryStates})[turn.search_state] || turn.search_state))
  appendReadingDetails(item,turn)
  appendTurnDetails(item,turn,'private')
  if (turn.error) item.append(node('small', 'status-attention', turnFailureText(turn)))
  return item
}
function appendReadingDetails(item,turn){
  for(const source of turn.search_sources||[]){
    if(!source.reading_details&&typeof source.reading_note_saved!=='boolean')continue
    const details=node('details');details.append(node('summary','','查看读取详情（仅后台）'),node('pre','',source.reading_details||source.title+'\n'+source.url))
    if(typeof source.reading_note_saved==='boolean')details.append(node('p','muted',source.reading_note_saved?'阅读摘要已保存':'本次没有保存阅读摘要'))
    item.append(details)
  }
}
function appendTurnDetails(item,turn,kind){
  if(!state.overview?.capabilities?.turn_details)return
  const details=node('details','turn-processing'),summary=node('summary','','查看处理详情（仅后台）')
  const body=node('div','processing-body'),refresh=node('button','secondary','刷新处理详情')
  refresh.type='button';details.append(summary,body);item.append(details)
  let loading=false,loaded=false
  const load=async()=>{
    if(loading)return
    loading=true;refresh.disabled=true
    body.replaceChildren(node('p','muted','正在读取本条已有记录…'))
    try{
      const params=new URLSearchParams({kind,bot_id:turn.bot_id,target_id:kind==='group'?turn.group_id:turn.user_id,character_id:turn.character_id,id:turn.id})
      const data=await api('turn-details?'+params)
      renderTurnDetails(body,data);loaded=true
    }catch(error){body.replaceChildren(node('p','status-attention',error.message||'暂时无法读取本条处理详情'))}
    finally{loading=false;refresh.disabled=false;body.append(refresh)}
  }
  refresh.addEventListener('click',()=>void load())
  details.addEventListener('toggle',()=>{if(details.open&&!loaded)void load()})
}
const toolQueryStates = {local_ready:'已取得工具结果',local_empty:'工具没有找到匹配结果',local_invalid:'工具请求缺少有效信息',local_unavailable:'工具暂不可用',image_input_missing:'等待补图，本轮未搜索',
  compare_ready:'已取得对照资料',compare_partial:'只取得部分对照资料',compare_unavailable:'对照资料暂时无法读取',compare_missing:'等待补齐需要对照的链接'}
function renderTurnDetails(body,data){
  body.replaceChildren()
  const turn=data.turn,timing=data.gateway_timing,calls=data.model_calls
  body.append(node('p','muted','记录 '+turn.id+' · '+(statuses[turn.state]||turn.state)))
  if(data.reflection_application){
    const view=data.reflection_application
    body.append(node('p','media-note','她在这条回复里用了 '+date(view.created_at)+' 保存的看法（第 '+view.revision+' 版）。'))
  }
  if(timing){
    const list=node('dl','processing-times')
    for(const [label,key] of [['排队与合并等待','queue_seconds'],['后台请求等待','backend_seconds'],['文字／表情投递','delivery_seconds'],['收到消息至本批结束','total_seconds']])
      list.append(node('dt','',label),node('dd','',timing[key]===null?'未记录':replySeconds(timing[key])))
    body.append(list,node('p','muted','本次网关运行最近30批的内存记录；合并批次从最早保留消息计时，重启后不保留。总耗时不含后续独立语音。'))
  }else body.append(node('p','muted','排队、后台等待与投递耗时未记录，或已超出本次网关最近30批；不根据模型耗时反推。'))
  body.append(node('p','',`模型请求 ${calls.length} 次 · 已结束请求累计 ${replySeconds(data.model_elapsed_ms/1000)}${data.model_running?' · 仍有未结束记录，可能正在执行或曾被中断':''}`))
  if(!calls.length)body.append(node('p','muted','未找到关联的模型调用记录；本地指令／观察可能不调用模型，旧记录也可能尚无统计。'))
  const names={chat:'对话／工具选择',vision:'含图对话',tool_final:'查询规划／工具后回复',document:'文件对话',private_memory:'私聊记忆整理',group_memory:'群记忆整理'}
  const labels={returned:'已返回',failed:'失败',cancelled:'已取消',running:'未结束'}
  for(const call of calls)body.append(node('p','media-note',`${names[call.feature]||call.feature} · ${labels[call.status]||call.status} · ${call.status==='running'?'耗时尚未结算':replySeconds(call.elapsed_ms/1000)} · 输入 ${call.input_chars} 字符／输出 ${call.output_chars} 字符${call.visual_frames!=null?' · 提交连接 '+call.visual_frames+' 帧':call.visual?' · 带图片载荷，帧数未记录':''}`))
  const queries={ready:'已取得资料',pending:'执行中',unavailable:'正文暂不可读',failed:'读取失败',empty:'无匹配资料',disabled:'未开启',invalid:'参数未通过校验',recall_ready:'本地回忆命中',recall_empty:'本地回忆未命中',recall_invalid:'本地查询无效',...toolQueryStates}
  body.append(node('p','',`资料查询：${turn.search_state?(queries[turn.search_state]||turn.search_state):'无独立查询记录'}。`))
  const recall=data.search_steps?.reading_recall
  if(recall){
    const order={relevant:'按相关程度',earliest:'找最早的记录',latest:'找较近的记录',timeline:'对照最早和最近的记录'}
    const dateRange=recall.from_date||recall.through_date
      ? ` · ${recall.from_date||'不限起始日'} 至 ${recall.through_date||'不限截止日'}（含当日，北京时间）` : ''
    body.append(node('h4','','本地阅读回忆'),node('p','muted',`${order[recall.order]||order.relevant}${dateRange}${recall.detailed?' · 查看保存的依据':''}`))
    const eventLabels={opinion_change:' · 改变看法',opinion_formation:' · 最初的看法'}
    for(const record of recall.records||[])
      body.append(node('p','',`${record.date?record.date+' · ':''}${record.title}${eventLabels[record.kind]||''}`))
  }
  const providerNames={bilibili:'B 站站内搜索',exa:'Exa',web:'网页搜索（服务未记录）'}
  const searchProvider=record=>{
    const firstOutcome={empty:'无匹配',failed:'失败'}[record.bilibili_state]
    return [firstOutcome&&`B 站站内搜索（${firstOutcome}）`,providerNames[record.provider]].filter(Boolean).join(' → ')
  }
  const trace=data.search_steps
  if(trace?.steps){
    body.append(node('h4','','本条公共资料查证'),node('p','muted',`搜索 ${trace.queries||0}/${trace.max_queries||0} 次 · 阅读 ${trace.reads||0}/${trace.max_reads||0} 页 · ${replySeconds((trace.elapsed_ms||0)/1000)}；实际执行记录，未执行的步骤不计次数。`))
    for(const step of trace.steps){
      const isSearch=step.kind==='search',provider=isSearch?searchProvider(step):''
      const outcome=step.read_detail||(step.reason==='timeout'?'超时':isSearch&&step.state==='failed'?'搜索失败':queries[step.state]||step.state)
      body.append(node('p','',`${isSearch?'搜索':'阅读'}：${step.query||step.url||''}${step.domains?.length?' · 站点 '+step.domains.join('、'):''}${provider?' · '+provider:''} · ${outcome} · ${replySeconds((step.elapsed_ms||0)/1000)}`))
    }
    body.append(node('p','muted','停止原因：'+({finish:'资料已交给角色作答',clarify:'需要确认公共主题',disabled:'搜索未开启',budget:'已达到本条次数上限',time_limit:'已达到本条时间上限',scope_changed:'当前会话或权限已变化',reading_scope_changed:'阅读设置已变化',search_site_scope_changed:'后续查询超出了本条站点范围',duplicate_query:'与已执行查询重复',step_limit:'已达到规划步数上限'}[trace.stop_reason]||trace.stop_reason||'正在处理')))
    if(trace.last_plan?.query&&!trace.steps.some(s=>s.query===trace.last_plan.query))body.append(node('p','muted','未执行的查询提议：'+trace.last_plan.query))
  }else if(trace?.provider){
    body.append(node('p','','搜索服务：'+searchProvider(trace)))
  }
  renderProcessingDetails(body,data)
  if(turn.image_state)body.append(node('p','', '本条QQ图片附件：'+({ready:'准备完成',failed:'读取失败',disabled:'未开启'}[turn.image_state]||turn.image_state)))
  body.append(node('p','muted',`含图模型请求 ${data.visual_calls} 次；图片帧提交合计：${data.submitted_image_frames==null?'未记录':data.submitted_image_frames+' 帧（按请求累加）'}。这是提交给模型连接的载荷，不代表平台已接收或完成识别；网页图片范围见原“读取详情”。`))
  body.append(node('p',turn.state==='sent'?'status-sent':'muted',turn.state==='sent'&&turn.sent_message_id?'QQ文字投递已取得回执。':turn.state==='uncertain'?'发送结果未确认，不自动重发。':'本条尚无已确认的QQ文字投递；模型返回不代表消息已发送。'))
  body.append(node('p','muted',data.note))
}
function renderProcessingDetails(body,data){
  const names={fetch_ms:'网页访问',extract_ms:'静态正文提取',render_ms:'动态页面处理合计',navigation_ms:'其中：浏览器导航',dynamic_wait_ms:'其中：等待动态正文',lazy_images_ms:'其中：等待图片地址加载',render_extract_ms:'其中：动态正文提取',download_ms:'图片下载',decode_ms:'图片解码／缩放'}
  const totals=new Map(),add=(label,ms)=>{if(Number.isFinite(ms)&&ms>=0)totals.set(label,(totals.get(label)||0)+ms)}
  if(data.gateway_timing)add('排队与合并等待',data.gateway_timing.queue_seconds===null?null:data.gateway_timing.queue_seconds*1000)
  if(data.model_calls.some(call=>call.status!=='running'))add('已结束模型请求',data.model_elapsed_ms)
  const batches=[...(data.page_processing||[]).map(entry=>({label:'网页来源 '+entry.source,processing:entry.processing})),
    ...data.model_calls.filter(call=>Object.keys(call.image_processing||{}).length).map(call=>({label:'QQ图片准备 · 请求 '+(data.model_calls.indexOf(call)+1),processing:call.image_processing}))]
  for(const entry of batches){
    const facts=entry.processing
    body.append(node('h4','',entry.label))
    const list=node('dl','processing-times')
    for(const [key,label] of Object.entries(names))if(Number.isFinite(facts[key])){
      list.append(node('dt','',label),node('dd','',replySeconds(facts[key]/1000)))
      if(!['navigation_ms','dynamic_wait_ms','lazy_images_ms','render_extract_ms'].includes(key))add(label,facts[key])
    }
    if(list.children.length)body.append(list)
    if(Number.isInteger(facts.image_discovered))body.append(node('p','',`发现 ${facts.image_discovered} 张 · 下载成功 ${facts.image_downloaded} 张 · 准备完成 ${facts.image_prepared} 张`))
  }
  if(!batches.length)body.append(node('p','muted','本条网页读取／图片准备的独立耗时未记录；仅新版本实际执行过的环节会有数据。'))
  const longest=[...totals].filter(([,ms])=>ms>0).sort((a,b)=>b[1]-a[1])[0]
  body.append(node('p','muted',longest?`已记录环节中，累计耗时最多：${longest[0]}（${replySeconds(longest[1]/1000)}）。动态明细不与其合计重复相加；未结束或未记录的环节不参与比较。`:'暂无足够的已结束阶段数据可作耗时比较。'))
}
function allowedDraft() { return $('allowed-users').value.split(/[\s,，;；]+/).filter(Boolean) }
function renderFriends() {
  if (!state.friends) return
  const selected = new Set(allowedDraft()), q = $('friend-search').value.trim().toLowerCase()
  const friends = state.friends.friends.filter(f => [f.user_id, f.nickname, f.remark].some(v => v.toLowerCase().includes(q)))
  $('friend-list').replaceChildren(...friends.map(friend => {
    const label = node('label', 'friend-option'), check = node('input'); check.type = 'checkbox'; check.checked = selected.has(friend.user_id)
    const description = node('span'); description.append(node('strong', '', friend.remark || friend.nickname || 'QQ 好友'), node('small', '', friend.user_id + (friend.remark && friend.nickname ? ' · ' + friend.nickname : '')))
    check.addEventListener('change', () => {
      const values = new Set(allowedDraft())
      if (check.checked && !values.has(friend.user_id) && values.size >= 20) { check.checked = false; error('白名单最多 20 个账号，请先取消一些选择'); return }
      if (check.checked) values.add(friend.user_id); else values.delete(friend.user_id)
      $('allowed-users').value = [...values].join('\n')
    })
    label.append(check, description); return label
  }))
  if (!friends.length) $('friend-list').append(node('p', 'empty', '没有匹配的好友'))
  text('friend-note', '勾选只修改下方草稿，点击“保存设置”后生效。' + (state.friends.truncated ? '当前显示前 2000 个好友，其他账号可手动填写。' : ''))
}
async function loadHistory(older = false, silent = false) {
  const selected = state.selected; if (!selected || (silent && (state.page?.next || state.turns.length > 50 || $('search').value || $('history-status').value || $('history-start').value || $('history-end').value))) return
  const request = ++state.historyRequest
  const params = new URLSearchParams({ bot_id: selected.bot_id, user_id: selected.user_id, character_id: selected.character_id, q: $('search').value.trim() })
  if (state.overview?.capabilities?.history_status) params.set('status', $('history-status').value)
  if (state.overview?.capabilities?.statistics_report) { params.set('start',$('history-start').value); params.set('end',$('history-end').value) }
  const filter = params.toString()
  if (older && state.historyFilter !== filter) older = false
  if (!silent) { $('export-chat').disabled = true; $('more').hidden = true }
  if (older && state.page?.next) params.set('before', state.page.next)
  const page = await api('history?' + params)
  if (request !== state.historyRequest || !sameConversation(selected, state.selected)) return
  if (page.topic && state.page?.topic?.revision > page.topic.revision) page.topic = state.page.topic
  if (silent && JSON.stringify(page.turns) === JSON.stringify(state.turns)) { state.page = page; renderTopic(); return }
  state.turns = older ? [...state.turns, ...page.turns] : page.turns; state.page = page
  state.historyFilter = filter
  state.historyScope = (params.get('start') ? params.get('start') + ' 至 ' + params.get('end') : '全部日期') +
    '；发送状态：' + (params.get('status') === 'attention' ? '失败或结果未确认' : statuses[params.get('status')] || '全部状态')
  renderTopic()
  text('chat-title', '与 QQ ' + selected.user_id + ' 的私聊'); text('chat-subtitle', role(selected.character_id) + ' · 机器人 ' + selected.bot_id)
  $('messages').replaceChildren(...[...state.turns].reverse().map(turnView))
  if (!state.turns.length) $('messages').append(node('p', 'empty', '没有匹配的消息'))
  $('more').hidden = !page.next; $('export-chat').disabled = !state.turns.length
  if (!older && !silent) $('messages').scrollTop = $('messages').scrollHeight
}
function renderTopic() {
  const selected = state.selected, topic = state.page?.topic
  const ready = state.overview?.capabilities?.new_topic && selected && topic
  const effective = state.overview?.capabilities?.peer_binding ? state.binding?.effective_character : state.overview?.character
  const currentRole = selected?.character_id === effective?.character_id
  $('new-topic').disabled = !ready || !currentRole || state.topicBusy || state.overview?.busy
  text('topic-info', !selected ? '选择会话后，可以保留历史并开启新话题。'
    : !state.overview?.capabilities?.new_topic ? '请加载新版 Amadeus 后使用新话题功能。'
    : !currentRole ? '此记录与该好友的当前回复角色不同；请选择当前回复角色的记录，或先修改好友绑定。'
    : topic?.started_at ? '当前话题开始于 ' + date(topic.started_at) + '；此前记录仍可搜索、导出或明确引用。'
    : '尚未重置话题；旧消息仍按设置中的最近轮数进入上下文。')
}
async function loadBinding() {
  const selected = state.selected
  state.peerControl = null
  $('binding-panel').hidden = !selected || !state.overview?.capabilities?.peer_binding
  $('peer-control-panel').hidden = !selected || !state.overview?.capabilities?.peer_control
  if ($('binding-panel').hidden) return
  $('binding-role').disabled = true; $('save-binding').disabled = true
  $('peer-paused').disabled = true; $('save-peer-control').disabled = true
  const params = new URLSearchParams({bot_id:selected.bot_id,user_id:selected.user_id})
  const [result, control] = await Promise.all([api('binding?' + params),
    state.overview?.capabilities?.peer_control ? api('peer-control?' + params) : null])
  if (!samePeer(selected, state.selected)) return
  state.binding = result; state.characters = result.characters
  state.peerControl = control; renderPeerControl()
  renderBinding(); renderTopic()
}
function renderPeerControl() {
  const control = state.peerControl
  if (!control) return
  $('peer-paused').checked = control.paused
  $('peer-paused').disabled = false; $('save-peer-control').disabled = false
  text('peer-control-info', control.paused ? '此好友已单独暂停；新的后台请求不调用模型，其他好友不受此开关影响。'
    : state.overview?.settings?.enabled ? '此好友未单独暂停，仍遵守全局开关、白名单和免打扰。'
    : '此好友未单独暂停；QQ 自动回复总开关仍关闭，保存这里不会恢复全局收件。')
}
$('save-peer-control').addEventListener('click', () => { void guard(async () => {
  if (!state.peerControl || state.busy) return
  const selected = {...state.selected}, control = state.peerControl
  const paused = $('peer-paused').checked
  state.busy = true; $('peer-paused').disabled = true; $('save-peer-control').disabled = true
  try {
    const result = await api('peer-control', {bot_id:selected.bot_id,user_id:selected.user_id,paused,revision:control.revision})
    if (samePeer(selected,state.selected)) {state.peerControl=result;renderPeerControl();await conversations()}
    notify(paused ? '已暂停此好友的新回复，已经开始生成的回复仍会完成' : '已取消此好友的单独暂停；全局暂停与免打扰仍有效')
  } finally {
    state.busy=false
    if (samePeer(selected,state.selected)) {$('peer-paused').disabled=false;$('save-peer-control').disabled=false}
  }
}) })
function renderBinding() {
  const binding = state.binding; if (!binding) return
  const options = [new Option('跟随桌面角色（' + role(state.overview.character.character_id) + '）', '')]
  options.push(...binding.characters.map(c => new Option(role(c.character_id), c.character_id)))
  if (binding.character_id && !binding.characters.some(c => c.character_id === binding.character_id))
    options.push(new Option('不可用角色：' + binding.character_id, binding.character_id))
  $('binding-role').replaceChildren(...options); $('binding-role').value = binding.character_id
  $('binding-role').disabled = false; $('save-binding').disabled = false
  text('binding-info', binding.error || '此好友当前回复角色：' + role(binding.effective_character.character_id)
    + (binding.character_id ? '（独立绑定）' : '（跟随桌面）'))
}
$('save-binding').addEventListener('click', () => { void guard(async () => {
  if (!state.binding || state.busy) return
  const selected = {...state.selected}, binding = state.binding
  const character_id = $('binding-role').value
  state.busy = true; $('binding-role').disabled = true; $('save-binding').disabled = true
  try {
    const result = await api('binding', {bot_id:selected.bot_id,user_id:selected.user_id,character_id,revision:binding.revision})
    if (samePeer(selected, state.selected)) { state.binding = result; state.characters = result.characters; renderBinding(); renderTopic() }
    notify('已保存好友角色；下一条处理的 QQ 消息起生效，原记录与记忆保留，桌面角色不变。')
  } finally {
    state.busy = false
    if (samePeer(selected, state.selected)) { $('binding-role').disabled = false; $('save-binding').disabled = false }
  }
}) })
$('reload-binding').addEventListener('click', () => guard(loadBinding))
$('new-topic').addEventListener('click', () => { void guard(async () => {
  if ($('new-topic').disabled) return
  const selected = {...state.selected}, revision = state.page.topic.revision
  state.topicBusy = true; renderTopic()
  try {
    const topic = await api('topic', {bot_id:selected.bot_id,user_id:selected.user_id,character_id:selected.character_id,revision})
    if (sameConversation(selected, state.selected) && state.page) { state.page.topic = topic; renderTopic() }
    notify('已为 ' + role(selected.character_id) + ' 与 QQ ' + selected.user_id + ' 开启新话题；历史和已保存记忆均保留，不会向 QQ 发送消息。')
  } finally { state.topicBusy = false; renderTopic() }
}) })
function memoryTarget() {
  if (state.memoryScope === 'shared') return {route: 'memory', fields: {}}
  const [bot_id, user_id] = state.memoryScope.split(':')
  return {route: 'peer-memory', fields: {bot_id, user_id}}
}
function lockMemory(locked) {
  document.querySelectorAll('#view-memory input,#view-memory textarea,#view-memory button,#view-memory select').forEach(n => { n.disabled = locked })
  if (typeof peerMaintenanceControls === 'function') peerMaintenanceControls(locked)
}
async function loadMemory() {
  if (state.busy) return
  state.busy = true; state.memory = null; state.review = null; state.peerMaintenance = null; $('review-list').replaceChildren(); $('review-panel').hidden = true; lockMemory(true)
  try {
    const {conversations: items} = await api('conversations')
    const options = [new Option('角色共享记忆（与桌面同步）', 'shared')], seen = new Set()
    if (state.overview?.capabilities?.peer_memory) for (const c of items) {
      const key = c.bot_id + ':' + c.user_id
      if (!seen.has(key)) { seen.add(key); options.push(new Option('好友 QQ ' + c.user_id + ' · 机器人 ' + c.bot_id, key)) }
    }
    if (state.memoryScope !== 'shared' && !seen.has(state.memoryScope)) state.memoryScope = 'shared'
    $('memory-scope').replaceChildren(...options); $('memory-scope').value = state.memoryScope
    const target = memoryTarget(), query = target.route === 'peer-memory' ? '?' + new URLSearchParams(target.fields) : ''
    const [memory, review, maintenance] = await Promise.all([api(target.route + query),
      target.route === 'peer-memory' && state.overview?.capabilities?.memory_review ? api('memory-review' + query) : Promise.resolve(null),
      target.route === 'peer-memory' && state.overview?.capabilities?.peer_memory_maintenance ? api('peer-memory-maintenance' + query) : Promise.resolve(null)])
    state.memory = memory; state.review = review; state.peerMaintenance = maintenance; renderMemory()
  } finally { state.busy = false; lockMemory(false) }
}
function renderMemory() {
  const m = state.memory, peer = state.memoryScope !== 'shared'
  const history = peer&&state.peerMaintenance?.memory?.characterId===m.characterId
    ? new Map(state.peerMaintenance.memory.entries.map(entry=>[entry.id,entry])):new Map()
  text('memory-title', role(m.characterId) + (peer ? ' · 此好友的独立记忆' : ' · 角色共享记忆')); $('memory-enabled').checked = m.enabled
  text('memory-description', peer ? '仅在所选机器人与这位好友的私聊中使用；不同角色分别保存，不写入桌面主聊天。下方可开启自动记忆，并选择审核保存或自动保存。'
    : '与 Amadeus 主聊天共享，也会提供给 QQ 对话。只对某位好友有效的备注，请切换到对应好友独立记忆。')
  text('memory-limits', '已保存 ' + m.entries.length + ' / ' + m.limits.entries + ' 条。关闭总开关后，已保存的记忆仍会保留。可将重要条目固定，整理会跳过；仍可手动编辑或删除。')
  $('memory-list').replaceChildren(...m.entries.map(entry => {
    const box = node('div', 'memory-entry'), area = node('textarea'); area.value = entry.text; area.maxLength = m.limits.textChars; area.rows = 2; area.setAttribute('aria-label', '记忆内容')
    const actions = node('div', 'memory-actions'), label = node('label', 'toggle'), enabled = node('input'); enabled.type = 'checkbox'; enabled.checked = entry.enabled
    label.append(enabled, document.createTextNode('使用这条记忆')); actions.append(label)
    const save = node('button', 'secondary', '保存'), remove = node('button', 'secondary danger', '删除')
    save.addEventListener('click', () => memoryChange('save', { id: entry.id, text: area.value, enabled: enabled.checked }))
    remove.addEventListener('click', () => { if (confirm(peer ? '删除这位好友的这条独立记忆？' : '删除这条共享记忆？主聊天也会同步删除。')) void memoryChange('delete', { id: entry.id }) })
    const pin=node('button','secondary',entry.pinned?'取消固定':'固定记忆');pin.addEventListener('click',()=>memoryChange('pin',{id:entry.id,pinned:!entry.pinned}));pin.disabled=typeof entry.pinned!=='boolean'
    if(entry.pinned)box.append(node('strong','','已固定 · 自动整理跳过'))
    actions.append(save,remove,pin);box.append(area,actions)
    const source=history.get(entry.id)
    if(source?.text===entry.text&&(source.source_quote||source.sources?.length)){
      const details=node('details');details.append(node('summary','','记忆来源'))
      for(const origin of source.sources||[source]){
        if(origin.text!==entry.text)details.append(node('p','muted',origin.text))
        if(origin.source_quote)details.append(node('blockquote','quoted-message',origin.source_quote))
      }
      box.append(details)
    }
    return box
  }))
  if (!m.entries.length) $('memory-list').append(node('p', 'empty', '还没有保存记忆。可以在下方添加。'))
  renderReview()
  renderPeerMaintenance()
}
function renderReview() {
  const review = state.review
  $('review-panel').hidden = !review || state.memoryScope === 'shared'
  if ($('review-panel').hidden) return
  $('review-enabled').checked = review.enabled
  $('review-auto-save-field').hidden = typeof review.auto_save !== 'boolean'
  $('review-auto-save').value = review.auto_save ? 'automatic' : 'review'
  const full = state.memory.entries.length >= state.memory.limits.entries
  text('review-title', role(review.character_id) + ' · 此好友的自动记忆')
  text('review-status', '待确认 ' + review.candidates.length + ' / ' + review.pending_limit + ' 条 · '
    + (!review.enabled ? '自动记忆已关闭' : full ? '正式记忆已满，已有候选仍可用来更新旧记忆' : !review.auto_save && review.candidates.length >= review.pending_limit
      ? '待确认候选已满，暂不继续整理' : '本轮已积累 ' + review.progress + ' / ' + review.interval + ' 条合适的聊天')
    + ' · 保存方式：' + (review.auto_save ? '自动保存' : '审核后保存')
    + (review.last_attempt ? ' · 上次整理 ' + date(review.last_attempt) + '：' + ({started:'尚无结果',none:'没有新候选',invalid:'未获得可核对的建议',candidate:'已提出候选',auto_saved:'已自动保存',memory_changed:'记忆有新修改，本次未保存',full:'记忆已满，本次未保存'})[review.last_result] : ''))
  const drafts = new Map([...$('review-list').querySelectorAll('textarea')].map(area => [area.dataset.candidateId, area.value]))
  $('review-list').replaceChildren(...review.candidates.map(candidate => {
    const card = node('div', 'memory-entry'), area = node('textarea')
    area.value = drafts.get(candidate.id) ?? candidate.text; area.dataset.candidateId = candidate.id
    area.maxLength = 200; area.rows = 2; area.setAttribute('aria-label', '候选记忆内容')
    const quote = node('blockquote', 'quoted-message', candidate.source_quote)
    const actions = node('div', 'memory-actions'), accept = node('button', 'primary', '确认保存'), dismiss = node('button', 'secondary', '忽略')
    const destination = node('select')
    destination.setAttribute('aria-label','这条候选要保存到哪里')
    destination.append(new Option(full?'选择要更新的记忆':'另存为一条记忆', ''))
    for(const entry of state.memory.entries) destination.append(new Option('更新：'+entry.text,entry.id))
    if(state.memory.entries.length){
      destination.addEventListener('change',()=>{accept.textContent=destination.value?'更新这条记忆':'确认保存'})
      actions.append(destination)
    }
    accept.addEventListener('click', () => {
      if(full&&!destination.value){notify('记忆已满，先选要更新的那条。');destination.focus();return}
      return reviewChange('accept', {id:candidate.id,text:area.value,memory_revision:state.memory.revision,
        ...(destination.value?{entry_id:destination.value}:{})})
    })
    dismiss.addEventListener('click', () => reviewChange('dismiss', {id:candidate.id}))
    actions.append(accept, dismiss)
    card.append(area, node('small', 'muted', '依据你的原话 · ' + date(candidate.source_at)), quote, actions)
    return card
  }))
  if (!review.candidates.length) $('review-list').append(node('p', 'empty', '暂无待确认候选。开启后，只会从之后的聊天中偶尔提出建议。'))
  $('review-auto-saved').replaceChildren()
  if (Array.isArray(review.auto_saved) && review.auto_saved.length) {
    $('review-auto-saved').append(node('h3', '', '最近自动保存（最多 10 条）'))
    for (const entry of review.auto_saved) {
      const card = node('div', 'memory-entry'), live = state.memory.entries.find(note => note.id === entry.entry_id)
      const derived = (entry.derived_notes || []).some(source => state.memory.entries.some(note => note.id === source.id && note.text === source.text && note.updated_at === source.updated_at))
      const status = derived ? '已整理，来源保留在整理记录中' : !live ? '已删除，不再使用' : live.text !== entry.text ? '已编辑，以当前记忆为准'
        : live.enabled && state.memory.enabled ? '当前用于聊天' : '已保存，使用开关关闭'
      card.append(node('p', '', entry.text), node('p', 'muted', date(entry.created_at) + ' · ' + status),
        node('small', 'muted', '依据你的原话 · ' + date(entry.source_at)), node('blockquote', 'quoted-message', entry.source_quote))
      $('review-auto-saved').append(card)
    }
  }
}
async function reviewChange(operation, fields) {
  if (state.busy || !state.review || state.memoryScope === 'shared') return
  state.busy = true; lockMemory(true)
  try { await guard(async () => {
    const result = await api('memory-review', {...memoryTarget().fields,character_id:state.review.character_id,operation,...fields})
    if (operation === 'configure') { state.review = result; renderReview(); notify(result.enabled ? (result.auto_save ? '已开启自动保存；只保存之后聊天中有原话依据的新记忆，旧候选仍需审核' : '已开启自动记忆候选，正式记忆需你确认') : '已关闭自动记忆，已有记忆与待确认候选保留') }
    else {
      state.memory = result.memory; state.review = result.review
      if(operation==='accept'&&state.peerMaintenance){
        try{state.peerMaintenance=await api('peer-memory-maintenance?'+new URLSearchParams(memoryTarget().fields))}
        catch{state.peerMaintenance=null}
      }
      renderMemory()
      const saved=fields.entry_id?'已更新这条独立记忆':'已确认并保存到此好友的独立记忆'
      notify(operation === 'dismiss' ? '已忽略候选，聊天记录与正式记忆保留' : saved + (state.memory.enabled ? '' : '；记忆总开关仍关闭，开启后才用于聊天'))
    }
  }) } finally { state.busy = false; lockMemory(false); $('review-enabled').checked = state.review.enabled; $('review-auto-save').value = state.review.auto_save ? 'automatic' : 'review' }
}
function configureReview() {
  const fields = {enabled:$('review-enabled').checked,revision:state.review.revision}
  if (typeof state.review.auto_save === 'boolean') fields.auto_save = $('review-auto-save').value === 'automatic'
  return reviewChange('configure', fields)
}
$('review-enabled').addEventListener('change', configureReview)
$('review-auto-save').addEventListener('change', configureReview)
async function memoryChange(operation, values) {
  if (state.busy || !state.memory) return false
  state.busy = true
  lockMemory(true)
  let saved = false
  const target = memoryTarget()
  try { await guard(async () => { state.memory = await api(target.route, { ...target.fields, character_id: state.memory.characterId, revision: state.memory.revision, operation, ...values }); renderMemory(); notify(target.route === 'memory' ? '角色共享记忆已保存，与 Amadeus 同步生效' : '好友独立记忆已保存，仅用于此好友和当前角色'); saved = true }) }
  finally { state.busy = false; lockMemory(false) }
  $('memory-enabled').checked = state.memory.enabled
  return saved
}
document.querySelectorAll('[data-view]').forEach(n => n.addEventListener('click', () => selectView(n.dataset.view)))
document.querySelectorAll('[data-go]').forEach(n => n.addEventListener('click', () => selectView(n.dataset.go)))
$('refresh').addEventListener('click', () => { if (state.expired) { location.reload(); return } void guard(async () => { state.settings = null; renderOverview(await api('overview')); if (state.view === 'chats') { await conversations(); await loadHistory() } if (state.view === 'usage') await loadUsage(); if (state.view === 'groups') await loadGroupConsole(); if (state.view === 'cards') await loadCards(); if (state.view === 'group-memory') await loadGroupMemory(); if (state.view === 'reading') await loadReading(); if (state.view === 'memory') await loadMemory() }) })
$('search-form').addEventListener('submit', e => { e.preventDefault(); void guard(() => loadHistory()) })
$('conversation-filter').addEventListener('input',renderConversations)
$('history-status').addEventListener('change',()=>guard(()=>loadHistory()))
$('more').addEventListener('click', () => guard(() => loadHistory(true)))
$('export-chat').addEventListener('click', () => { void guard(async () => {
  if (!state.selected || !state.turns.length) return
  const payload = {conversation: {...state.selected}, exported_at: new Date().toISOString(), scope: '当前已加载并匹配搜索的记录；日期：'+state.historyScope, turns: [...state.turns].reverse()}
  const format=$('export-format').value
  const {historyExport}=await import('/history_export.mjs')
  const output=historyExport(payload,format), blob=new Blob([output.body],{type:output.mime})
  const a=node('a');a.href=URL.createObjectURL(blob);a.download='Amadeus-QQ-'+payload.conversation.user_id+'.'+output.extension
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  notify('已导出当前加载的 '+payload.turns.length+' 条记录；未自动读取其他历史或会话')
}) })
$('settings-form').addEventListener('submit', e => { e.preventDefault(); if (!state.settings || state.busy) return; state.busy = true; void guard(async () => {
  state.settings = await api('settings', { enabled: $('enabled').checked, allowed_users: allowedDraft(), revision: state.settings.revision,
    quote_replies: $('quote-replies').checked, context_turns: Number($('context-turns').value), reply_interval_seconds: Number($('reply-interval').value),
    ...(Object.hasOwn(state.settings, 'merge_window_seconds') ? { merge_window_seconds: Number($('merge-window').value) } : {}),
    receive_images: $('receive-images').checked, send_stickers: $('send-stickers').checked, sticker_online: $('sticker-online').checked,
    ...(Object.hasOwn(state.settings, 'receive_voice') ? { receive_voice: $('receive-voice').checked, voice_reply: $('voice-reply').value } : {}),
    ...(Object.hasOwn(state.settings,'auto_web')?{auto_web:$('auto-web').checked}:{}),
    ...(Object.hasOwn(state.settings,'auto_collect_stickers')?{auto_collect_stickers:$('auto-collect-stickers').checked}:{}),
    ...(Object.hasOwn(state.settings, 'web_search') ? { web_search: $('web-search').checked } : {}),
    ...(Object.hasOwn(state.settings, 'quiet_enabled') ? {quiet_enabled: $('quiet-enabled').checked, quiet_start: $('quiet-start').value, quiet_end: $('quiet-end').value} : {}) })
  notify('设置已保存并立即生效'); await refresh()
}).finally(() => { state.busy = false }) })
$('load-friends').addEventListener('click', () => guard(async () => {
  $('load-friends').disabled = true
  try { state.friends = await api('friends'); $('friends-panel').hidden = false; renderFriends() }
  finally { $('load-friends').disabled = false }
}))
$('friend-search').addEventListener('input', renderFriends)
$('allowed-users').addEventListener('input', renderFriends)
$('memory-enabled').addEventListener('change', () => memoryChange('configure', { enabled: $('memory-enabled').checked }))
$('memory-scope').addEventListener('change', () => { if (!state.busy) { state.memoryScope = $('memory-scope').value; void guard(loadMemory) } })
$('new-memory').addEventListener('submit', e => { e.preventDefault(); void memoryChange('save', { id: '', text: $('memory-text').value, enabled: true }).then(saved => { if (saved) $('memory-text').value = '' }) })

async function loadStickers() {
  state.stickerCatalog = await api('stickers')
  renderStickers()
}
function filteredStickers(catalog) {
  const query=$('sticker-local-query').value.trim().normalize('NFKC').toLowerCase()
  const kind=$('sticker-local-kind').value,status=$('sticker-local-status').value
  const category=$('sticker-local-category').value
  const filtered=Boolean(query||kind!=='all'||status!=='all'||category!=='all')
  const match=(asset,automatic)=>{
    if(category!=='all'&&(automatic?(asset.category||'sticker'):'sticker')!==category)return false
    if(status!=='all'&&Boolean(automatic?asset.enabled:asset.favorite)!==(status==='enabled'))return false
    return !query||['title','tags','use_when','avoid_when'].some(key=>String(asset[key]||'').normalize('NFKC').toLowerCase().includes(query))
  }
  const stats=catalog.selection_stats
  $('sticker-sort-field').hidden=!stats
  if(!stats)$('sticker-local-sort').value='default'
  const addStats=(asset,id)=>stats?{...asset,selection:stats[id]||{count:0,last_turn_at:0}}:asset
  const sort=(rows)=>{
    const mode=$('sticker-local-sort').value
    if(mode==='most')rows.sort((a,b)=>b.selection.count-a.selection.count)
    if(mode==='least')rows.sort((a,b)=>a.selection.count-b.selection.count)
    if(mode==='recent')rows.sort((a,b)=>b.selection.last_turn_at-a.selection.last_turn_at)
    return rows
  }
  const manual=sort(kind==='auto'?[]:catalog.items.filter(asset=>match(asset,false)).map(asset=>addStats(asset,asset.id)))
  const automatic=sort(kind==='manual'?[]:(catalog.learned?.entries||[]).filter(asset=>match(asset,true)).map(asset=>addStats(asset,asset.asset_id)))
  return {manual,automatic,kind,filtered}
}
function renderFeedbackLoading(offline=false){
  if(!state.stickerCatalog)return
  const ready=Boolean(state.stickerCatalog.feedback)&&Boolean(state.overview?.capabilities?.sticker_feedback)&&!offline
  $('sticker-feedback-panel').hidden=false
  $('sticker-feedback-admin').disabled=!ready
  $('sticker-feedback-save').disabled=!ready
  const notice=$('sticker-feedback-load-note')
  notice.hidden=ready
  if(ready)return
  if(offline){notice.textContent='后台连接暂不可用，反馈管理操作已停用。连接恢复后刷新表情库，重新确认实际加载状态。';return}
  const overview=state.overview,gateway=overview?.gateway
  if(overview?.capabilities?.sticker_feedback){notice.textContent='新版反馈后台已就绪，点击上方“刷新表情库”读取管理资料，无需再次重启。';return}
  if(!gateway?.backendReady||!gateway?.qqConnected){notice.textContent='反馈功能已安装，但当前连接尚未就绪，暂不能确认加载状态。连接恢复后刷新表情库。';return}
  const queued=Number.isFinite(gateway.queued)?gateway.queued:null
  const phase=({ready:'等待新消息',generating:'正在生成回复',sending:'正在发送回复',collecting:'正在合并连发消息',cooldown:'等待回复间隔'})[gateway.phase]||'正在处理消息'
  const queue=queued===null?'排队数量暂不可用':`等待 ${queued} 条消息`
  const next=gateway.phase==='ready'&&queued===0&&!gateway.readingBusy?'QQ 队列已清空，可运行':'请等队列处理结束后再运行'
  notice.textContent=`反馈功能已安装，当前后台尚未加载。QQ ${phase}，${queue}。${next} outputs/Load-QQ-Sticker-Feedback.cmd；入口还会检查主聊天、播放和 Work 是否空闲。本提示不会自动重启。`
}
function renderStickers() {
  const catalog=state.stickerCatalog
  if(!catalog)return
  renderFeedbackLoading(state.offline)
  if(catalog.feedback){
    state.stickerFeedback=catalog.feedback
    $('sticker-feedback-admin').value=catalog.feedback.admin
    const names=new Map([...catalog.items.map(item=>[item.id,item.title]),...(catalog.learned?.entries||[]).map(item=>[item.asset_id,item.title])])
    const rows=catalog.feedback.entries.map(item=>{
      const entry=node('div','memory-entry'),label=({disable:'停用',update:'使用条件',praise:'认可',classify_art:'改为美图',classify_sticker:'改为表情包',rejected:'未执行'})[item.operation]||item.operation
      entry.append(node('strong','',label+' · '+(item.applied?'已保存':'未执行')),node('p','',item.note||'本次反馈未应用'),node('small','muted',date(item.created_at)+' · '+(names.get(item.asset_id)||item.asset_id.slice(0,10)||'图片未确定')));return entry
    })
    $('sticker-feedback-history').replaceChildren(...rows)
  }else{
    state.stickerFeedback=null
    $('sticker-feedback-admin').value=''
    $('sticker-feedback-history').replaceChildren()
  }
  const {manual,automatic,kind,filtered}=filteredStickers(catalog)
  const total=catalog.items.length+(catalog.learned?.entries.length||0),shown=manual.length+automatic.length
  $('sticker-export').disabled=Boolean(state.stickerExport)||shown===0
  text('sticker-local-summary',`显示 ${shown} / ${total} 个收藏条目 · 手动共用 ${manual.length} · QQ 自动收藏 ${automatic.length}`)
  $('sticker-local-empty').hidden=!filtered||shown!==0
  $('shared-stickers-section').hidden=kind==='auto'||(filtered&&!manual.length)
  text('sticker-policy', '已收藏 ' + catalog.items.length + ' / 80 张 · QQ 角色表情：' + (catalog.enabled ? '开启' : '关闭') + ' · 联网找图：' + (catalog.online ? '开启' : '关闭'))
  $('sticker-list').replaceChildren(...manual.map(asset => stickerCard(asset)))
  if (!manual.length) $('sticker-list').append(node('p', 'empty', '表情库暂时为空，可在下方导入图片。'))
  $('learned-stickers-section').hidden=!catalog.learned||kind==='manual'||(filtered&&!automatic.length)
  if(catalog.learned){
    const rows=catalog.learned.entries
    text('learned-sticker-policy',`QQ 通用库已启用 ${rows.filter(row=>row.enabled).length} / ${catalog.learned.limit} 张 · 美图 ${rows.filter(row=>row.category==='art').length} 张，表情包 ${rows.filter(row=>row.category!=='art').length} 张。私聊和群聊共用；美图用于欣赏，不参与日常斗图。分类和使用条件来自同次正常识图，可在下方修改；不是 QQ 账号的收藏。`)
    $('learned-sticker-list').replaceChildren(...automatic.map(learnedStickerCard))
    if(!rows.length)$('learned-sticker-list').append(node('p','empty','还没有自动收藏。开启私聊或群聊自动收藏后，从新收到、实际交给角色识别的图片中学习；不会扫描旧消息。'))
  }
}
function stickerAlbumCard(asset,image,automatic){
  // Export only generic catalog metadata; never serialize source rows or HTML.
  const escape=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]))
  const detail=(label,value)=>value?`<p><b>${label}：</b>${escape(value)}</p>`:''
  return `<article><img src="${image}" alt="${escape(asset.title)}"><h2>${escape(asset.title)}</h2><p class="source">${automatic?'QQ 自动收藏':'手动共用收藏'} · ${asset.category==='art'?'美图':'表情包'} · ${automatic&&!asset.enabled?'停用':'启用'}</p>${detail('标签',asset.tags)}${detail('适合使用',asset.use_when)}${detail('避免使用',asset.avoid_when)}</article>`
}
async function exportStickerAlbum(){
  if(state.stickerExport||!state.stickerCatalog)return
  const {manual,automatic}=filteredStickers(state.stickerCatalog)
  // Snapshot saved metadata before awaiting images; later edits/filters affect the next export.
  const entries=[...manual.map(asset=>({asset:{...asset},automatic:false})),...automatic.map(asset=>({asset:{...asset},automatic:true}))]
  if(!entries.length)return
  const run={cancelled:false};state.stickerExport=run
  $('sticker-export').disabled=true;$('sticker-export-cancel').hidden=false
  const status=$('sticker-export-status');status.hidden=false
  const checkCancelled=()=>{if(run.cancelled)throw Error('已取消导出，没有生成文件。')}
  try{
    const images=new Map(),parts=[]
    let bytes=0
    for(const [index,{asset,automatic}] of entries.entries()){
      checkCancelled();status.textContent=`正在读取本机图片 ${index+1} / ${entries.length}…`
      const id=automatic?asset.asset_id:asset.id
      if(!images.has(id)){
        const result=await api('stickers',{operation:'image',id})
        checkCancelled()
        const image=result.image
        if(typeof image!=='string'||image.length>4*1024*1024+64||!/^data:image\/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(image))throw Error('图片格式无效，请刷新表情库后重试。')
        images.set(id,image)
      }
      const card=stickerAlbumCard(asset,images.get(id),automatic)
      bytes+=new Blob([card]).size
      if(bytes>32*1024*1024)throw Error('表情册超过 32 MB，请按名称或来源筛选后分批导出。')
      parts.push(card)
    }
    checkCancelled()
    const html=`<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"><title>Amadeus 离线表情册</title><style>body{margin:32px auto;padding:0 20px;max-width:1100px;font:16px/1.6 system-ui,sans-serif;background:#101722;color:#e3ecf7}header p,.source{color:#adc0d4}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:20px}article{padding:18px;background:#182435;border:1px solid #39495e;border-radius:12px;overflow-wrap:anywhere}img{display:block;width:100%;height:200px;object-fit:contain;background:#0b121d;border-radius:6px}h2{font-size:18px}p{white-space:pre-wrap}article p{font-size:14px}</style></head><body><header><h1>Amadeus 离线表情册</h1><p>导出时间：${new Date().toLocaleString('zh-CN')} · ${entries.length} 个收藏条目 / ${images.size} 张图片</p><p>包含导出开始时当前筛选的已保存资料与原始图片（包括已选中的停用条目）。图片已嵌入本文件，可离线浏览。本文件用于查阅，不会导入、覆盖或启用收藏。</p></header><main>${parts.join('')}</main></body></html>`
    const blob=new Blob([html],{type:'text/html;charset=utf-8'}),link=node('a')
    link.href=URL.createObjectURL(blob);link.download='Amadeus-表情册-'+new Date().toISOString().slice(0,10)+'.html'
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)
    status.textContent=`已生成 ${entries.length} 个收藏条目 / ${images.size} 张图片的离线表情册，请在浏览器下载位置查看。`
  }catch(error){status.textContent=run.cancelled?'已取消导出，没有生成文件。':'导出未完成，没有生成文件：'+error.message}
  finally{state.stickerExport=null;$('sticker-export-cancel').hidden=true;renderStickers()}
}
function stickerSelectionNote(asset){
  return node('small','muted',`选中 ${asset.selection.count} 次 · 最近选用对话：${date(asset.selection.last_turn_at)}`)
}
function learnedStickerCard(asset){
  const card=node('div','sticker-card'),preview=node('div','sticker-preview'),button=node('button','secondary','预览图片')
  button.addEventListener('click',()=>guard(async()=>{button.disabled=true;try{const result=await api('stickers',{operation:'image',id:asset.asset_id});const img=node('img');img.src=result.image;img.alt=asset.title;preview.replaceChildren(img)}finally{button.disabled=false}}))
  preview.append(button)
  const [bot]=asset.scope.split(':')
  card.append(node('strong','',asset.title),node('small','',`${asset.category==='art'?'美图':'表情包'} · QQ 通用 · 机器人 ${bot} · ${asset.enabled?'启用':'停用'}`),preview)
  if(asset.selection)card.append(stickerSelectionNote(asset))
  const fields={}
  if(state.stickerCatalog.learned?.categories){
    const wrap=node('label','media-field','收藏分类'),select=node('select');select.setAttribute('aria-label','收藏分类')
    for(const [value,label] of [['art','美图'],['sticker','表情包']]){const option=node('option','',label);option.value=value;select.append(option)}
    select.value=asset.category||'sticker';fields.category=select;wrap.append(select);card.append(wrap)
  }
  for(const [key,label,max] of [['title','名称',40],['tags','标签',80],['use_when','适合使用',120],['avoid_when','避免使用',120]]){
    const wrap=node('label','media-field',label),input=node('input');input.value=asset[key];input.maxLength=max;input.setAttribute('aria-label',label);fields[key]=input;wrap.append(input);card.append(wrap)
  }
  const actions=node('div','sticker-actions'),save=node('button','secondary','保存使用条件'),toggle=node('button','secondary',asset.enabled?'停用收藏':'重新启用')
  const update=async(enabled)=>{await api('stickers',{operation:'learned_update',asset_id:asset.asset_id,scope:asset.scope,revision:asset.revision,...Object.fromEntries(Object.entries(fields).map(([key,input])=>[key,input.value])),enabled});await loadStickers();notify(enabled?'已保存，私聊和群聊共用':'已在 QQ 通用库停用；再次收到相同图片也不会自动启用')}
  save.addEventListener('click',()=>guard(()=>update(Boolean(asset.enabled))))
  toggle.addEventListener('click',()=>guard(()=>update(!asset.enabled)))
  actions.append(save,toggle);card.append(actions);return card
}
function stickerCard(asset) {
  const card = node('div', 'sticker-card'), preview = node('div', 'sticker-preview'), button = node('button', 'secondary', '预览图片')
  button.addEventListener('click', () => guard(async () => {
    button.disabled = true
    try { const result = await api('stickers', { operation: 'image', id: asset.id }); const img = node('img'); img.src = result.image; img.alt = asset.title; preview.replaceChildren(img) }
    finally { button.disabled = false }
  }))
  preview.append(button)
  const title = node('input'); title.value = asset.title; title.maxLength = 100; title.setAttribute('aria-label', '表情包名称')
  const tags = node('input'); tags.value = asset.tags; tags.maxLength = 120; tags.setAttribute('aria-label', '表情包标签')
  const actions = node('div', 'sticker-actions'), save = node('button', 'secondary', asset.favorite ? '保存资料' : '加入表情库')
  save.addEventListener('click', () => guard(async () => { await api('stickers', { operation: 'update', id: asset.id, title: title.value, tags: tags.value, favorite: true }); asset.favorite = 1; save.textContent = '保存资料'; await loadStickers(); notify('已更新，与主聊天表情库同步') }))
  actions.append(save)
  if (asset.favorite) { const remove = node('button', 'secondary danger', '移出表情库'); remove.addEventListener('click', () => guard(async () => {
    if (!confirm('从共用表情库移除此收藏？主聊天也会同步移除。')) return
    await api('stickers', { operation: 'update', id: asset.id, title: title.value, tags: tags.value, favorite: false }); await loadStickers()
  })); actions.append(remove) }
  card.append(preview, title, tags, node('small', '', asset.width + ' × ' + asset.height + ' · ' + asset.mime), actions)
  if(asset.selection)card.insertBefore(stickerSelectionNote(asset),actions)
  return card
}
async function mediaTask(button, work) {
  if (state.busy) return
  state.busy = true; button.disabled = true
  try { await guard(work) } finally { state.busy = false; button.disabled = false }
}
$('reload-stickers').addEventListener('click', () => guard(loadStickers))
$('queue-policy-form').addEventListener('submit',event=>{event.preventDefault();void guard(async()=>{
  if(!state.queuePolicySnapshot||state.queuePolicySaving||state.offline)return
  const previous={...state.queuePolicySnapshot};state.queuePolicySaving=true;$('queue-policy-fields').disabled=true
  try{
    const result=await api('queue-settings',{priority:$('queue-policy-priority').value,group_idle_ttl_seconds:Number($('queue-policy-ttl').value),follow_latest:$('queue-policy-latest').checked,previous})
    state.queuePolicySnapshot={...result};$('queue-policy-priority').value=result.priority;$('queue-policy-ttl').value=String(result.group_idle_ttl_seconds);$('queue-policy-latest').checked=result.follow_latest===true
    notify('排队规则已保存，后续群消息按新规则处理。')
    try{renderOverview(await api('overview'))}catch(e){error('规则已保存，但读取网关快照失败：'+e.message)}
  }finally{state.queuePolicySaving=false;renderQueuePolicy(state.overview)}
})})
$('queue-policy-reload').addEventListener('click',()=>guard(async()=>{
  const overview=await api('overview');state.queuePolicySnapshot=null;renderOverview(overview)
}))
$('sticker-feedback-admin-form').addEventListener('submit',event=>{event.preventDefault();void guard(async()=>{
  if(!state.stickerFeedback||state.offline)return
  const admin=$('sticker-feedback-admin').value.trim()
  await api('stickers',{operation:'feedback_admin',admin,previous_admin:state.stickerFeedback.admin});await loadStickers();notify('已保存表情反馈管理账号')
})})

$('sticker-export').addEventListener('click',()=>guard(exportStickerAlbum))
$('sticker-export-cancel').addEventListener('click',()=>{if(state.stickerExport){state.stickerExport.cancelled=true;text('sticker-export-status','正在取消，等当前本机图片读取结束…')}})
$('sticker-filter-form').addEventListener('submit',event=>{event.preventDefault();renderStickers()})
$('sticker-local-query').addEventListener('input',renderStickers)
for(const id of ['sticker-local-kind','sticker-local-status','sticker-local-sort','sticker-local-category'])$(id).addEventListener('change',renderStickers)
$('sticker-local-clear').addEventListener('click',()=>{
  $('sticker-local-query').value='';$('sticker-local-kind').value='all';$('sticker-local-status').value='all';$('sticker-local-sort').value='default';$('sticker-local-category').value='all';renderStickers()
})
$('sticker-import').addEventListener('submit', e => {
  e.preventDefault(); void mediaTask(e.submitter, async () => {
    const file = $('sticker-file').files[0]; if (!file || file.size > 3 * 1024 * 1024) throw Error('请选择不超过 3 MB 的图片')
    const data = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.onerror = () => reject(Error('无法读取所选图片')); reader.readAsDataURL(file) })
    await api('stickers', { operation: 'import', data, title: $('sticker-title').value, tags: $('sticker-tags').value }); await loadStickers(); $('sticker-import').reset(); notify('表情包已导入；开启 QQ 角色表情后可在聊天中使用')
  })
})
$('sticker-search').addEventListener('submit', e => {
  e.preventDefault(); void mediaTask(e.submitter, async () => {
    const result = await api('stickers', { operation: 'search', query: $('sticker-query').value.trim() }); $('sticker-results').replaceChildren(...result.items.map(stickerCard)); notify('搜索完成，点击预览或加入表情库')
  })
})
void refresh(); setInterval(() => { if (!document.hidden && !state.busy) void refresh() }, 5000)

$('reload-peer-control').addEventListener('click', () => guard(loadBinding))
$('usage-filter').addEventListener('submit',e=>{e.preventDefault();void guard(loadUsage)})
document.querySelectorAll('[data-usage-days]').forEach(button=>button.addEventListener('click',()=>guard(async()=>{usagePreset(Number(button.dataset.usageDays));await loadUsage()})))
$('usage-all').addEventListener('click',()=>guard(async()=>{state.usagePeer=null;await loadUsage()}))
$('history-all-dates').addEventListener('click',()=>guard(async()=>{$('history-start').value='';$('history-end').value='';await loadHistory()}))


const backupState={entries:[],busy:false,available:false,plan:null,createKey:null,schedule:null,scheduleDraft:false,scheduleReady:false}
const rehearsalAnswerStore='qq-continuity-trials-v1'
function loadRehearsalAnswers(){
  try{
    const data=JSON.parse(sessionStorage.getItem(rehearsalAnswerStore)||'[]')
    return new Map(data.slice(-12).filter(entry=>Array.isArray(entry)&&typeof entry[0]==='string'&&
      Array.isArray(entry[1])&&entry[1].length<=2&&entry[1].every(result=>typeof result?.answer==='string')))
  }
  catch{return new Map()}
}
const rehearsalState={available:false,scopes:[],answers:loadRehearsalAnswers()}
function rememberRehearsalAnswers(key,answers){
  const records=rehearsalState.answers
  records.delete(key);records.set(key,answers)
  if(records.size>12)records.delete(records.keys().next().value)
  try{sessionStorage.setItem(rehearsalAnswerStore,JSON.stringify([...records]))}catch{}
}
const rehearsalCard=node('article','card');rehearsalCard.hidden=true
rehearsalCard.innerHTML=`<h2>角色连续性验收</h2>
<p class="muted">选一份备份和一个私聊。用本机聊天库的副本或空白副本恢复，再核对原话和结果。演练只读，不调用模型。</p>
<button type="button" class="secondary" id="rehearsal-scopes">读取备份里的私聊</button>
<label>私聊和角色<select id="rehearsal-selection" disabled></select></label>
<label>恢复场景<select id="rehearsal-mode"><option value="current">合并到本机资料</option><option value="empty">从空白聊天库恢复</option></select></label>
<button type="button" class="primary" id="rehearsal-run" disabled>演练这个会话</button>
<p id="rehearsal-status" role="status"></p><p id="rehearsal-card-status" class="muted"></p>
<p id="rehearsal-binding-status" class="muted"></p>
<div id="rehearsal-checks" class="memory-list"></div>`
$('view-backups').append(rehearsalCard)
const backupLabels={history:'QQ聊天与群资料库',preferences:'普通回复偏好','memory:shared':'共用个人记忆'}
function backupLabel(key){
  if(key.startsWith('version:')){const [,id,revision]=key.split(':');return '历史版本 · '+role(id)+' · '+revision.slice(0,12)}
  return backupLabels[key]||(key.startsWith('card:')?'人物卡 · '+role(key.slice(5)):key.startsWith('memory:peer:')?'好友独立记忆 · '+key.slice(12):key)
}
function backupControls(){
  const ready=backupState.available&&!backupState.busy
  $('backup-schedule-fields').disabled=!ready||!backupState.scheduleReady
  $('backup-create').disabled=!ready;$('backup-reload').disabled=backupState.busy
  $('backup-select').disabled=!ready||!backupState.entries.length
  $('backup-categories').disabled=!ready||!backupState.entries.length
  $('backup-preview').disabled=!ready||!backupState.entries.length
  $('backup-confirm').disabled=!ready||!backupState.plan?.has_changes
  $('backup-restore').disabled=!ready||!backupState.plan?.has_changes||!$('backup-confirm').checked
  $('rehearsal-scopes').disabled=!ready||!backupState.entries.length
  $('rehearsal-selection').disabled=!ready||!rehearsalState.scopes.length
  $('rehearsal-mode').disabled=!ready||!rehearsalState.scopes.length
  $('rehearsal-run').disabled=!ready||!rehearsalState.scopes.length
}
function clearRehearsal(){
  rehearsalState.scopes=[]
  $('rehearsal-selection').replaceChildren();$('rehearsal-checks').replaceChildren()
  text('rehearsal-status','');text('rehearsal-card-status','');text('rehearsal-binding-status','');backupControls()
}
function paintRehearsalAnswers(output,answers){
  output.replaceChildren(...answers.map(result=>{
    const answer=node('article','memory-entry')
    answer.append(node('strong','',result.model||result.provider),node('p','muted',result.question),
      node('blockquote','quoted-message',result.answer))
    if(result.quote)answer.append(node('p','muted','可在记录里核对的原话 · '+result.quote))
    return answer
  }))
  if(answers.length===2&&answers.every(result=>result.persona_revision)){
    const same=answers[0].persona_revision===answers[1].persona_revision
    output.append(node('p','muted',same?'两次试答使用同一版人设。':'这两次试答之间也换过人设。'))
  }
}
function rehearseAnswer(id,scope,kind,index,evidenceKey,output,status){
  if(backupState.busy)return
  const key=JSON.stringify([id,scope.bot_id,scope.user_id,scope.character_id,kind,evidenceKey])
  const previous=rehearsalState.answers.get(key)||[]
  backupState.busy=true;backupControls();status.textContent='当前模型正在试答…'
  void guard(async()=>{
    const answer=await api('backups',{operation:'rehearse_answer',id,scope,kind,index,evidence_key:evidenceKey})
    const answers=[answer,...previous].slice(0,2)
    rememberRehearsalAnswers(key,answers)
    paintRehearsalAnswers(output,answers)
    status.textContent=''
  }).finally(()=>{backupState.busy=false;backupControls();if(status.textContent==='当前模型正在试答…')status.textContent='本次未得到试答。'})
}
function showRehearsalEvidence(parent,item,notes){
  if(item.user_words)parent.append(node('blockquote','quoted-message','你当时说 · '+item.user_words))
  if(item.earlier_reply)parent.append(node('blockquote','quoted-message','她之前说 · '+item.earlier_reply))
  if(item.before)parent.append(node('p','','之前 · '+item.before))
  if(item.after)parent.append(node('p','','后来 · '+item.after))
  for(const key of ['reason','preference','progress']){
    if(item[key])parent.append(node('p','',item[key]))
  }
  if(notes&&item.memory_words){
    parent.append(node('p','',item.memory_words))
    const attributes=[item.pinned?'已置顶':'',item.note_enabled?'':'这条记忆已停用'].filter(Boolean)
    if(attributes.length)parent.append(node('p','muted',attributes.join(' · ')))
  }
  if(item.next_step)parent.append(node('p','','约好的下一步 · '+item.next_step))
  if(item.written)parent.append(node('p','','她写下的结论 · '+item.written))
  if(item.delivered)parent.append(node('p','','她发过的话 · '+item.delivered))
  if(Number.isInteger(item.entry_count))parent.append(node('p','muted',item.entry_count+' 条成果'))
  for(const entry of item.recent_entries||[])parent.append(node('blockquote','quoted-message',entry))
}
function renderRehearsal(report){
  const summary={no_history:'这份备份没有 QQ 聊天库。',no_local_history:'本机聊天库尚未建立，请先启动 QQ 角色后台。'}
  if(report.state!=='ready'){text('rehearsal-status',summary[report.state]||'本次验收未完成。');return}
  const roleCard=report.role_card
  if(roleCard){
    const changes={persona:'人设正文',voice_lines:'角色语气词条',names:'名称与显示名'}
    const cardStatus={bundled:'这是应用自带的人物卡。',not_archived:'这份备份里没有保存这张人物卡。',
      invalid_backup:'这份备份里的人物卡无法读取。',invalid_here:'本机这张人物卡无法读取。',
      missing_here:'本机缺少这张人物卡，可以在恢复预览中选人物卡补回。',aligned:'备份与本机的人物卡一致。',
      different:'人物卡有变化 · '+(roleCard.changes||[]).map(key=>changes[key]).filter(Boolean).join('、')}
    text('rehearsal-card-status',cardStatus[roleCard.state]||'')
  }
  const conversation=report.current_conversation
  const canUseRole=!conversation||(conversation.allowlisted&&conversation.role===report.scope.character_id)
  if(conversation){
    const status=['本机私聊角色 · '+role(conversation.role)]
    if(conversation.role!==report.scope.character_id)status.push('备份角色 · '+role(report.scope.character_id))
    if(!conversation.allowlisted)status.push('好友未加入白名单')
    if(!conversation.enabled||conversation.paused)status.push('当前私聊回复已停用')
    text('rehearsal-binding-status',status.join('  ·  '))
  }
  const memory=report.memory
  text('rehearsal-status',report.mode==='empty'
    ? '已按换机后的空白聊天库验收。恢复时保留原始资料，回忆开关需在新环境按需开启。'
    : memory.enabled&&memory.capture
    ? '临时副本的情景回忆和经历摘要已开启。'
    : '临时副本的回忆开关还未开启，资料是否存在见下方。')
  const labels={clarification:'你纠正过的意思',decision:'你们定下的决定',shared_project:'共同项目与成果',
    interaction_preference:'你们的相处偏好',opinion_change:'她改过的看法',character_project:'她自己的项目与结论',
    private_note:'这位好友的独立记忆'}
  const outcomes={matched:'依据一致',different:'当前资料与备份不同',missing:'缺少资料或依据',removed:'保留了删除决定'}
  $('rehearsal-checks').replaceChildren(...report.checks.map(check=>{
    const card=node('article','memory-entry')
    const counts=`一致 ${check.matched} / ${check.expected} · 不同 ${check.different} · 缺少 ${check.missing}`
    card.append(node('strong','',labels[check.kind]||check.kind),
      node('p','muted',check.expected?counts+(check.removed?` · 保留删除 ${check.removed}`:''):'这份备份里没有这一类已确认的记录。'))
    const paused=check.kind==='interaction_preference'&&report.interaction_enabled===false
    if(check.expected&&paused)card.append(node('p','muted','相处偏好当前已停用。'))
    const notes=check.kind==='private_note'
    if(notes&&check.expected&&!report.private_notes_enabled)card.append(node('p','muted','独立记忆当前已停用。'))
    if(notes&&check.source_quotes?.expected)card.append(node('p','muted',
      `保留原话依据 ${check.source_quotes.matched} / ${check.source_quotes.expected}`))
    for(const [index,example] of check.examples.entries()){
      const item=example.evidence,details=node('details')
      details.append(node('summary','',item.title+' · '+outcomes[example.status]))
      if(example.current){
        for(const [label,evidence] of [['备份里的记录',item],['本机现有记录',example.current]]){
          const box=node('article','memory-entry');box.append(node('strong','',label))
          showRehearsalEvidence(box,evidence,notes);details.append(box)
        }
      }else showRehearsalEvidence(details,item,notes)
      const canTry=notes?report.private_notes_enabled&&item.note_enabled:memory.enabled&&memory.capture&&!paused
      if(example.status==='matched'&&example.evidence_key&&canTry&&canUseRole){
        const id=$('backup-select').value,scope=report.scope
        const key=JSON.stringify([id,scope.bot_id,scope.user_id,scope.character_id,check.kind,example.evidence_key])
        const button=node('button','secondary','用当前模型试答一次');button.type='button'
        const status=node('p','muted','用一次聊天调用。最近两次结果保留在当前标签页，换模型后可刷新比较。')
        const output=node('div','memory-list')
        paintRehearsalAnswers(output,rehearsalState.answers.get(key)||[])
        button.addEventListener('click',()=>rehearseAnswer(id,scope,check.kind,index,example.evidence_key,output,status))
        details.append(button,status,output)
      }
      card.append(details)
    }
    return card
  }))
}
function runRehearsal(selection){
  if(backupState.busy||!rehearsalState.available||!$('backup-select').value)return
  backupState.busy=true;backupControls();$('rehearsal-checks').replaceChildren();text('rehearsal-card-status','');text('rehearsal-binding-status','')
  text('rehearsal-status',selection?'正在临时副本中验收…':'正在读取这份备份的私聊…')
  void guard(async()=>{
    const mode=$('rehearsal-mode').value
    const payload=await api('backups',{operation:'rehearse',id:$('backup-select').value,scope:selection,
      ...(selection&&mode==='empty'?{mode}:{})})
    if(selection){renderRehearsal(payload);return}
    rehearsalState.scopes=payload.scopes
    $('rehearsal-selection').replaceChildren(...payload.scopes.map((item,index)=>{
      const option=node('option','',role(item.character_id)+' · 好友 '+item.user_id+' · 机器人 '+item.bot_id)
      option.value=String(index);return option
    }))
    $('rehearsal-selection').value=payload.scopes.length?'0':''
    text('rehearsal-status',payload.scopes.length?'':'备份中没有确认送达过的私聊。')
  }).finally(()=>{backupState.busy=false;backupControls()})
}
$('rehearsal-scopes').addEventListener('click',()=>{clearRehearsal();runRehearsal(null)})
for(const id of ['rehearsal-selection','rehearsal-mode'])
  $(id).addEventListener('change',()=>{$('rehearsal-checks').replaceChildren();text('rehearsal-status','');text('rehearsal-card-status','');text('rehearsal-binding-status','')})
$('rehearsal-run').addEventListener('click',()=>{
  const selected=rehearsalState.scopes[Number($('rehearsal-selection').value)]
  if(selected)runRehearsal({bot_id:selected.bot_id,user_id:selected.user_id,character_id:selected.character_id})
})
function clearBackupPlan(){backupState.plan=null;$('backup-confirm').checked=false;$('backup-preview-card').hidden=true;backupControls()}
function backupEntries(target,entries){
  $(target).replaceChildren(...entries.map(entry=>{
    const item=node('div','memory-entry');item.append(node('strong','',backupLabel(entry.key)),node('p','muted',`补回 ${entry.new} · 保留已有 ${entry.kept} · 跳过 ${entry.skipped}`))
    if(entry.note)item.append(node('p','muted',entry.note))
    const memoryLabels = {qq_episode_summaries:'经历摘要',qq_episode_followups:'待续事项记录',qq_episode_exclusions:'回忆排除记录',qq_reflection_notes:'观点与修订记录',qq_interaction_preferences:'相处偏好',qq_interaction_members:'相处偏好记录版本',qq_image_memories:'图片文字记忆',qq_image_memory_settings:'图片记忆记录版本',qq_topic_archives:'话题档案',qq_reading_subscriptions:'兴趣订阅',qq_interest_items:'角色发现的兴趣',qq_reading_runs:'阅读记录',qq_video_memories:'视频观看记录',qq_shared_project_events:'共同项目与成果',qq_character_projects:'角色自己的项目与结论'}
    for(const row of entry.tables||[]){
      if(row.table==='memory_note_deletions'&&row.new)item.append(node('p','muted',`带回 ${row.new} 条个人记忆的删除记录`))
      if(row.table==='qq_peer_memory_origins'&&row.new)item.append(node('p','muted',`带回 ${row.new} 条好友记忆的出处`))
      if(memoryLabels[row.table]&&(row.new||row.kept||row.skipped)){
        item.append(node('p','muted',`${memoryLabels[row.table]} · 补回 ${row.new} · 保留已有 ${row.kept} · 跳过 ${row.skipped}`))
        if(row.needs_history)item.append(node('p','muted',`${row.needs_history} 条${memoryLabels[row.table]}需要对应的聊天记录。可同时选择恢复聊天记录后重新预览。`))
        if(row.table==='qq_image_memories'&&row.new)item.append(node('p','muted','恢复后可在「图片记忆」里开启回忆。'))
        if(row.table==='qq_topic_archives'&&row.new)item.append(node('p','muted','恢复后可在「话题档案」里选择要接着聊的话题。'))
        if(row.table==='qq_reading_subscriptions'&&row.new)item.append(node('p','muted','补回的订阅处于暂停状态，可在「阅读与兴趣」里按需启用。'))
      }
    }
    if(entry.key.startsWith('version:')&&entry.captured_at)item.append(node('p','muted','留存于 '+date(entry.captured_at)+' · '+entry.name))
    const names={quote_replies:'私聊引用',context_turns:'私聊上下文',reply_interval_seconds:'私聊回复间隔',merge_window_seconds:'私聊合并等待',group_quote_replies:'群聊引用',group_context_turns:'群聊上下文',group_reply_interval_seconds:'群聊冷却',group_merge_window_seconds:'群聊合并等待'}
    for(const change of entry.changes||[])item.append(node('p','muted',(names[change.field]||change.field)+'：'+String(change.current)+' → '+String(change.backup)))
    return item
  }))
}
function backupSelection(){
  const entry=backupState.entries.find(row=>row.id===$('backup-select').value)
  text('backup-summary',entry?`${entry.resources.length} 个资料文件 · ${(entry.bytes/1024).toFixed(1)} KB · ${entry.purpose==='before_restore'?'恢复前自动备份':entry.purpose==='scheduled'?'定期备份':'手动备份'} · `+(entry.card_versions?'已收录 '+entry.resources.filter(r=>r.key.startsWith('version:')).length+' 个历史版本':'旧备份未收录人物卡历史版本'):'当前没有可用备份。')
}
async function loadBackupCenter(){
  if(backupState.busy)return
  backupState.available=!!state.overview?.capabilities?.backup_center
  if(!backupState.available){text('backup-status','备份页面代码已安装，当前后台尚未加载此功能。');backupControls();return}
  const data=await api('backups'),previous=$('backup-select').value
  rehearsalState.available=data.continuity_rehearsal_available===true
  rehearsalCard.hidden=!rehearsalState.available
  clearRehearsal()
  text('backup-version-support',data.card_versions_available?'新建备份同时保存人物卡历史版本；旧备份没有的历史不会自动补入。校验失败会停止本次备份，请保留并检查提示的原文件。':'当前后台尚未加载历史版本备份；此时创建的备份只保存现行人物卡。')
  backupState.scheduleReady=data.scheduled_backup_available===true
  if(data.schedule){if(!backupState.scheduleDraft){backupState.schedule=data.schedule;$('backup-schedule-enabled').checked=data.schedule.enabled;$('backup-schedule-days').value=String(data.schedule.interval_days)}
    text('backup-schedule-status',(data.schedule.enabled?'已启用；下次 '+date(data.schedule.next_at):'定期备份关闭')+' · 上次：'+({never:'尚未执行',running:'执行中或上次未确认',completed:'完成',failed:'失败'})[data.schedule.last_state]+(data.schedule.last_backup?' · '+data.schedule.last_backup:'')+(data.schedule.last_error?' · '+data.schedule.last_error:'')+'。只在程序运行且空闲时检查，失败后等下个周期；不会删除旧备份。'+(backupState.scheduleDraft?' 当前有未保存的设置。':''))}
  backupState.entries=data.entries;clearBackupPlan()
  text('backup-directory','本机目录：'+data.directory)
  text('backup-status',data.entries.length+' / '+data.limits.backups+' 份备份'+(data.unreadable?'；另有 '+data.unreadable+' 份清单不可读，未用于恢复。':''))
  $('backup-select').replaceChildren(...data.entries.map(entry=>{const option=node('option','',date(entry.created_at)+' · '+(entry.purpose==='before_restore'?'恢复前':entry.purpose==='scheduled'?'定期':'手动')+' · '+entry.id);option.value=entry.id;return option}))
  if(data.entries.some(row=>row.id===previous))$('backup-select').value=previous
  backupSelection();backupControls()
}
$('backup-select').addEventListener('change',()=>{clearBackupPlan();clearRehearsal();backupSelection()})
$('backup-categories').addEventListener('change',clearBackupPlan)
$('backup-confirm').addEventListener('change',backupControls)
$('backup-reload').addEventListener('click',()=>guard(loadBackupCenter))
$('backup-create').addEventListener('click',()=>{
  if(backupState.busy||!backupState.available)return
  backupState.busy=true;backupControls();text('backup-status','正在创建本机一致快照…')
  backupState.createKey??=crypto.randomUUID().replaceAll('-','')
  void guard(async()=>{
    const result=await api('backups',{operation:'create',request_key:backupState.createKey});backupState.createKey=null
    text('backup-result-status','已创建备份 '+result.id+'；原资料未修改。');$('backup-result-card').hidden=false;$('backup-result-entries').replaceChildren()
  }).finally(async()=>{backupState.busy=false;backupControls();await guard(loadBackupCenter)})
})
$('backup-preview-form').addEventListener('submit',event=>{
  event.preventDefault();if(backupState.busy||!backupState.available)return
  const categories=[...$('backup-categories').querySelectorAll('input:checked')].map(input=>input.value)
  if(!categories.length){error('请至少选择一类资料');return}
  clearBackupPlan();backupState.busy=true;backupControls()
  void guard(async()=>{
    backupState.plan=await api('backups',{operation:'preview',id:$('backup-select').value,categories})
    backupEntries('backup-preview-entries',backupState.plan.entries);$('backup-preview-card').hidden=false
    text('backup-preview-note',backupState.plan.has_changes?'核对下方补回数量与偏好变化；有效至 '+date(backupState.plan.expires_at):'没有需要补回或更新的资料，当前版本会保留。')
  }).finally(()=>{backupState.busy=false;backupControls()})
})
$('backup-restore').addEventListener('click',()=>{
  if(backupState.busy||!backupState.plan?.has_changes||!$('backup-confirm').checked)return
  const token=backupState.plan.plan_token;backupState.busy=true;backupState.plan=null;backupControls()
  void guard(async()=>{
    const result=await api('backups',{operation:'restore',plan_token:token})
    $('backup-result-card').hidden=false
    text('backup-result-status',({completed:'缺失资料已补回；已有资料保留。',partial:'本次部分完成，请核对下方结果。',no_changes:'当前已无缺失资料。'})[result.state]+(result.before_backup?' 恢复前备份：'+result.before_backup:'')+(result.failed_key?' 失败项目：'+backupLabel(result.failed_key):'')+(result.error?' '+result.error:'')+(result.warning?' '+result.warning:''))
    backupEntries('backup-result-entries',result.entries);$('backup-preview-card').hidden=true;$('backup-confirm').checked=false
  }).finally(async()=>{backupState.busy=false;backupControls();await guard(loadBackupCenter)})
})

function installConfigGuide(){
  const panel=$('view-settings'),card=node('article','card'),details=node('details')
  card.id='configuration-guide'
  details.append(node('summary','','功能设置在哪里？查看入口与依赖'))
  details.append(node('p','muted','这里说明现有设置的用途与范围；不会开启功能或修改设置。实际开关和当前状态以对应页面为准。'))
  const entries=[
    ['消息排队与合并','概览','overview','查看队列、合并等待和群聊跟进最新消息。处理顺序与模型生成速度是不同环节。','本地调度不调用模型；实际回复仍使用原聊天额度。'],
    ['私聊角色与暂停','会话记录','chats','选择具体好友，在原会话内查看角色绑定、暂停和个人记忆。不同角色与好友分别管理。','依赖QQ连接和角色后台；本地查看／保存设置不调用模型。'],
    ['群聊触发与昵称呼叫','群聊','groups','先选群范围，再设置参与方式、观察预算、原生@、关键词和各群资料；昵称／群名片来自QQ身份。','QQ资料需要连接可用；群消息触发模型后可能使用聊天额度，即使角色选择沉默。'],
    ['读链接、视频与兴趣','阅读与兴趣','reading','按角色设置链接阅读、视频策略、兴趣订阅；小黑盒验证也在这里。好友主动分享另在“主动私聊”设置。','需要网络及相应浏览器／音视频组件；生成感想、看图与整理记忆可能调用模型。'],
    ['情景记忆与联想','情景记忆','episodes','选择原好友或群与角色，检查摘要、来源、联想和纠正；这与共用个人记忆、阅读日记是不同范围。','本地查询不调用聊天模型；自动整理是否调用，以原设置和调用记录为准。'],
    ['本地工具与插件','功能增强','extensions','配置现有文件、自动归档和插件；其他本地工具在“工具与扩展”。当前插件清单不能直接安装AstrBot的Python插件。','查表、换算本身不调用模型；HTTP工具需要网络，角色选工具及组织回复仍可能调用模型。'],
    ['单条故障与耗时','会话记录','chats','私聊或群聊记录下展开“处理详情”；全局汇总在概览与调用统计。重启后最近30批的网关耗时不保留。','只读取本机已有记录，不调用模型、不重新发送QQ消息。']
  ]
  for(const [title,label,view,description,dependency] of entries){
    const row=node('article','configuration-entry'),button=node('button','secondary','打开'+label)
    button.type='button';button.addEventListener('click',()=>void selectView(view))
    row.append(node('h3','',title),node('p','',description),node('p','muted',dependency),button);details.append(row)
  }
  card.append(details);panel.prepend(card)
}
installConfigGuide()

function renderDiagnostics(data){
  const rows=[...(data.diagnostics||[]),...(data.gateway_diagnostics||[])].sort((a,b)=>b.created_at-a.created_at).slice(0,30)
  $('diagnostic-entries').replaceChildren(...rows.map(entry=>{
    const card=node('article','memory-entry');card.append(node('strong','',entry.title+(entry.count>1?' · '+entry.count+'次':'')),node('small','muted',date(entry.created_at)+' · '+(entry.scope==='group'?'群 '+entry.group_id:entry.scope==='system'?'系统':'私聊 '+entry.user_id)+(entry.message_id?' · 原消息 #'+entry.message_id:'')),node('p','',entry.advice));return card
  }))
  text('diagnostic-status',rows.length?'最近最多30项：本地台账记录与本次网关运行记录合并显示；同一失败可能同时有处理和投递记录。':'当前最近记录中没有故障。')
}

for(const id of ['backup-schedule-enabled','backup-schedule-days'])$(id).addEventListener('change',()=>{backupState.scheduleDraft=true})
$('backup-schedule-reload').addEventListener('click',()=>{backupState.scheduleDraft=false;void guard(loadBackupCenter)})
$('backup-schedule-save').addEventListener('click',()=>{if(backupState.busy||!backupState.schedule)return;backupState.busy=true;backupControls();void guard(async()=>{await api('backups',{operation:'schedule',enabled:$('backup-schedule-enabled').checked,interval_days:Number($('backup-schedule-days').value),revision:backupState.schedule.revision});backupState.scheduleDraft=false;notify('定期备份设置已保存；首次在一个周期后检查')}).finally(async()=>{backupState.busy=false;await guard(loadBackupCenter)})})
