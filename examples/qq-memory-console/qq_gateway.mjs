import { QQReplyTiming } from './qq_reply_timing.mjs'
import { QQInbox } from './qq_inbox.mjs'
import { collectBurst, BURST, opportunisticText } from './qq_burst.mjs'
import { QQBotNames,nameCalled } from './qq_bot_names.mjs'
import { shareCardParts } from './qq_share_cards.mjs'
import { replyParts } from './qq_reply_parts.mjs'
/** QQ-agent OneBot transport with Amadeus as the sole conversation owner. */
import fs from 'node:fs'
import { createHash } from 'node:crypto'
import http from 'node:http'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { OneBotClient } from './onebot.mjs'
import { createConsoleHandler } from './qq_console.mjs'

const qqImageHosts = new Set(['multimedia.nt.qq.com.cn', 'gchat.qpic.cn', 'c2cpicdw.qpic.cn', 'p.qpic.cn'])
// Match the Host's QQ video allowlist, which also accepts QQ's video CDN.
const qqVideoHosts = new Set([...qqImageHosts, 'vd5.l.qq.com', 'vd6.l.qq.com'])

function imageUrl(value, hosts = qqImageHosts) {
  if (typeof value !== 'string' || value.length > 8192) return null
  try {
    const u = new URL(value)
    return u.protocol === 'https:' && hosts.has(u.hostname) && !u.username && !u.password && !u.port ? value : null
  } catch { return null }
}

function videoFields(parts, recover) {
  const videos = parts.filter(part => part.type === 'video')
  if (!videos.length) return {}
  if (videos.length !== 1 || parts.some(part => ['image','record','file'].includes(part?.type))) return null
  const url = videos[0].data?.url
  const usable = imageUrl(url, qqVideoHosts)
  if (usable) return {video_url:usable}
  if (recover && (url == null || url === '')) return {video_needs_url:true}
  return null
}


function nativeFile(parts){
 const files=parts.filter(p=>p.type==='file');if(!files.length)return null
 if(files.length!==1||parts.some(p=>!['file','text','at'].includes(p.type)))throw Error('invalid_file_mix')
 const d=files[0].data||{},id=String(d.file_id??d.id??''),name=d.name??d.file,size=Number(d.file_size??d.size??0),hash=String(d.file_hash??d.fileHash??'')
 const busid=d.busid??d.bus_id
 if(!/^[A-Za-z0-9/{][A-Za-z0-9{}_.=/~-]{0,255}$/.test(id)||id.includes('..')||typeof name!=='string'||!/^([^\\/:*?"<>|\x00-\x1f]{1,140})\.(pdf|docx|txt|md)$/i.test(name)||!Number.isInteger(size)||size<0||size>5*1024*1024||!/^[A-Za-z0-9]*$/.test(hash)||hash.length>128||(busid!==undefined&&(!Number.isInteger(busid)||busid<0||busid>2147483647)))throw Error('invalid_file')
 return {id,name,size,hash,...(busid!==undefined?{busid}:{})}
}

// Upload notices have no native message ID. A stable local negative ID is ledger-only.
export function groupUploadEvent(event,selfId,allowed,now=Date.now()/1000){
 if(event?.post_type!=='notice'||event.notice_type!=='group_upload'||!event.file)return null
 let info;try{info=nativeFile([{type:'file',data:event.file}])}catch{return null}
 const fingerprint=JSON.stringify([String(event.self_id),String(event.group_id),String(event.user_id),info.id,event.time])
 const mid='-'+(BigInt('0x'+createHash('sha256').update(fingerprint).digest('hex').slice(0,15))+1n).toString()
 const value=groupEvent({...event,post_type:'message',message_type:'group',sub_type:'normal',message_id:mid,message:[{type:'file',data:event.file}]},selfId,allowed,now)
 return value?{...value,file_notice:true}:null
}

export function textEvent(event, selfId, allowed, now = Date.now() / 1000, recoverVideo = false) {
  if (event?.post_type !== 'message' || event.message_type !== 'private' || event.sub_type !== 'friend') return null
  const sender = String(event.user_id ?? ''), bot = String(event.self_id ?? '')
  if (!selfId || bot !== selfId || sender === bot || !allowed.includes(sender)) return null
  if (event.sender?.user_id != null && String(event.sender.user_id) !== sender) return null
  if (!Number.isInteger(event.time) || event.time < now - 300 || event.time > now + 30) return null
  const mid = String(event.message_id ?? '')
  if (!/^-?\d{1,20}$/.test(mid) || !Array.isArray(event.message)) return null
  const parts=shareCardParts(event.message)
  if (!parts||parts.some(part => !['text', 'reply', 'image', 'record', 'video','file','forward'].includes(part?.type))) return null
  const forwards=parts.filter(part=>part.type==='forward')
  if (forwards.length && (forwards.length!==1 || !/^-?[1-9]\d{0,19}$/.test(mid)
      || parts.some(part=>!['text','forward'].includes(part.type)))) return null
  let document;try{document=nativeFile(parts)}catch{return null}
  const text = parts.filter(part => part.type === 'text').map(part => part.data?.text ?? '').join('').trim()
  const images = parts.filter(part => part.type === 'image')
  if (images.length > 3) return null
  const imageUrls = images.map(part=>imageUrl(part.data?.url)), image=imageUrls[0]
  const records = parts.filter(part => part.type === 'record')
  const video = videoFields(parts,recoverVideo)
  if (!video) return null
  if (video.video_needs_url && !/^-?[1-9]\d{0,19}$/.test(mid)) return null
  if (records.length > 1 || (records.length && images.length)) return null
  const record = records.length ? records[0].data?.file : ''
  if (records.length && (typeof record !== 'string' || !/^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$/.test(record) || record.includes('..'))) return null
  if (imageUrls.some(url=>!url) || (!text && !image && !record && !Object.keys(video).length && !document && !forwards.length) || text.length > 2000) return null
  const replies = parts.filter(part => part.type === 'reply')
  if (replies.length > 1) return null
  const replyTo = replies.length ? String(replies[0].data?.id ?? '') : ''
  if (replies.length && !/^-?[1-9]\d{0,19}$/.test(replyTo)) return null
  return { bot_id: bot, user_id: sender, message_id: BigInt(mid).toString(), timestamp: event.time, text,
    ...(document?{file_info:document}:{}), ...(replyTo ? { reply_to: replyTo } : {}), ...(imageUrls.length>1?{image_urls:imageUrls}:image?{image_url:image}:{}), ...(record ? { record_file: record } : {}), ...video, ...(forwards.length?{forward:true}:{}) }
}

export async function qqFriends(onebot) {
  if (!onebot.connected || !onebot.selfId) throw Error('QQ is offline')
  const rows = await onebot.call('get_friend_list')
  if (!Array.isArray(rows)) throw Error('Invalid QQ friend list')
  const seen = new Set(), friends = []
  for (const row of rows) {
    const id = String(row?.user_id ?? '')
    if (!/^[1-9]\d{4,11}$/.test(id) || id === onebot.selfId || seen.has(id)) continue
    seen.add(id)
    friends.push({ user_id: id, nickname: String(row.nickname ?? '').slice(0, 100), remark: String(row.remark ?? '').slice(0, 100) })
    if (friends.length === 2000) break
  }
  return { friends, truncated: rows.length > 2000 }
}

export function groupEvent(event,selfId,allowed,now=Date.now()/1000,observeUnmentioned=false,names=[],recoverVideo=false) {
  if(event?.post_type!=='message'||event.message_type!=='group'||event.sub_type!=='normal'||event.anonymous) return null
  const bot=String(event.self_id??''),group=String(event.group_id??''),sender=String(event.user_id??'')
  if(!selfId||bot!==selfId||sender===bot||![bot,group,sender].every(v=>/^[1-9]\d{4,11}$/.test(v))||!allowed.includes(group)) return null
  if(event.sender?.user_id!=null&&String(event.sender.user_id)!==sender) return null
  if(!Number.isInteger(event.time)||event.time<now-300||event.time>now+30||!Array.isArray(event.message)) return null
  const parts=shareCardParts(event.message),mid=String(event.message_id??'')
  if(!parts)return null
  if(!/^-?[1-9]\d{0,19}$/.test(mid)||parts.some(p=>!['text','at','reply','image','video','file'].includes(p?.type))) return null
  const mentioned=parts.some(p=>p.type==='at'&&String(p.data?.qq)===bot)
  let document;try{document=nativeFile(parts)}catch{return null}
  if(parts.some(p=>p.type==='at'&&!/^(all|[1-9]\d{4,11})$/.test(String(p.data?.qq??'')))) return null
  const text=parts.map(p=>p.type==='text'?(typeof p.data?.text==='string'?p.data.text:''):
    p.type==='at'&&String(p.data.qq)!==bot?' [提及 '+String(p.data.qq)+'] ':'').join('').trim()
  const quotes=parts.filter(p=>p.type==='reply'),quote=quotes.length?String(quotes[0].data?.id??''):''
  if(!mentioned&&!observeUnmentioned&&!document&&!quote) return null
  const images=parts.filter(p=>p.type==='image'),imageUrls=images.map(p=>imageUrl(p.data?.url)),image=imageUrls[0]
  const video=videoFields(parts,recoverVideo)
  if(!video) return null
  if(images.length>3||imageUrls.some(url=>!url)||(!mentioned&&!text&&!image&&!Object.keys(video).length&&!document)||text.length>2000||quotes.length>1||(quote&&!/^-?[1-9]\d{0,19}$/.test(quote))||(quotes.length&&!quote)) return null
  return {bot_id:bot,group_id:group,user_id:sender,message_id:BigInt(mid).toString(),timestamp:event.time,text,mentioned,...(nameCalled(text,names)?{called_by_name:true}:{}),...(document?{file_info:document}:{}),...(quote?{reply_to:quote}:{}),...(imageUrls.length>1?{image_urls:imageUrls}:image?{image_url:image}:{}),...video}
}

export async function qqGroups(onebot) {
  if(!onebot.connected||!onebot.selfId) throw Error('QQ is offline')
  const rows=await onebot.call('get_group_list')
  if(!Array.isArray(rows)) throw Error('Invalid group list')
  const seen=new Set(),groups=[]
  for(const row of rows){const id=String(row?.group_id??'');if(!/^[1-9]\d{4,11}$/.test(id)||seen.has(id))continue
    seen.add(id);groups.push({group_id:id,name:String(row.group_name??'').slice(0,100)});if(groups.length===2000)break}
  return {groups,truncated:rows.length>2000}
}

const peerKey = v => v.group_id ? 'group:'+v.bot_id+':'+v.group_id : v.bot_id+':'+v.user_id
const messageKey = v => peerKey(v)+':'+v.message_id
const GROUP_REPLY_PRIORITY_SECONDS = 300
const GROUP_REPLY_PRIORITY_LIMIT = 256
const PORTRAIT_RECEIPT_PENDING = 'QQ 已回执，后台恢复后会补记送达记录。'
const PORTRAIT_RECEIPT_REJECTED = 'QQ 已回执，但本地没有接受这张图的送达记录。'
const admitted = (v,p) => v.group_id ? p.group_enabled===true&&(p.allowed_groups||[]).includes(v.group_id)
  &&(v.file_info||v.mentioned||v.reply_to||(p.group_response_tier??1)>=2||p.group_active_topic_enabled===true) : p.enabled!==false&&p.allowed_users.includes(v.user_id)

async function refreshVideoUrl(onebot, value) {
  const messageId = Number(value.message_id)
  if (!Number.isSafeInteger(messageId) || messageId === 0 || !onebot.connected || onebot.selfId !== value.bot_id) return null
  try {
    const message = await onebot.call('get_msg', {message_id:messageId}, 5000)
    const id = String(message?.message_id ?? message?.real_id ?? '')
    const sender = String(message?.user_id ?? message?.sender?.user_id ?? '')
    if (id !== value.message_id || sender !== value.user_id
        || message.message_type !== (value.group_id?'group':'private')
        || (value.group_id && String(message.group_id ?? '') !== value.group_id)
        || !Array.isArray(message.message)) return null
    return videoFields(message.message,false)?.video_url ?? null
  } catch { return null }
}

export function queuePolicy(config){
  const priority=config.queue_priority===undefined?'fifo':config.queue_priority,group_idle_ttl_seconds=config.queue_group_idle_ttl_seconds===undefined?0:config.queue_group_idle_ttl_seconds
  const follow_latest=config.queue_group_follow_latest===undefined?false:config.queue_group_follow_latest
  if(!['fifo','direct_first'].includes(priority)||!Number.isInteger(group_idle_ttl_seconds)||![0,30,60,120,180].includes(group_idle_ttl_seconds)||typeof follow_latest!=='boolean')throw Error('invalid_queue_policy')
  return {priority,group_idle_ttl_seconds,follow_latest}
}

export class QQGateway {
  constructor({ onebot, config, request, policy = () => config, clock = () => Date.now() / 1000, monotonic = () => performance.now()/1000,
    wait = ms => new Promise(resolve => setTimeout(resolve, ms)), inbox = null,botNames=null }) {
    this.onebot = onebot; this.config = config; this.request = request; this.clock = clock; this.policy = policy
    this.queue = []; this.running = false
    this.activeReplies = new Map(); this.backgroundReplies = new Set(); this.replyLimit = 1; this.wakeDrain = null
    this.backgroundPortraits = false
    this.portraitReceiptsInFlight = new Set()
    this.arrivals = new WeakMap(); this.pending = new Map()
    this.groupReplyReceipts = new Map()
    this.monotonic=monotonic;this.timingArrivals=new WeakMap();this.replyTiming=new QQReplyTiming()
    this.priorityStreak=0;this.expiredMessages=new Map();this.failures=[]
    this.wait = wait; this.lastReplied = new Map();this.inbox=inbox;this.recoveryBot="";this.botNames=botNames
    this.state = { service: 'amadeus-qq-gateway', phase: 'waiting_login', received: 0, sent: 0, skipped: 0, dropped:0,expiredGroup:0,lastError: '', lastReplyAt: '' }
  }
  recordFailure(error,value={},sending=false,stage=this.state.phase){
    const status=Number(error?.status)||0,code=sending?'send_uncertain':status===429?'rate_limited':status===401||status===403?'authorization':error?.name==='TimeoutError'||error?.name==='AbortError'?'model_timeout':status>=500?'backend_unavailable':'model_failed'
    const facts={send_uncertain:['QQ发送结果未确认','先在QQ核对是否已收到，不自动重发。'],rate_limited:['服务限流或额度受限','检查模型服务提示，稍后再试；不自动重试。'],authorization:['本机连接认证失败','从统一启动面板检查连接，保持凭据私密。'],model_timeout:['处理超时','检查代理和模型连接；已开始的请求可能仍使用额度。'],backend_unavailable:['角色后台不可用','检查Amadeus与聊天连接状态，后台就绪后再提问。'],model_failed:['本次处理失败','查看对应会话和本机日志，系统不自动重试。']}
    const [title,advice]=facts[code],last=this.failures.at(-1),scope=value.group_id?'group':value.user_id?'private':'system'
    if(last&&last.code===code&&last.message_id===(value.message_id||'')&&last.group_id===(value.group_id||'')&&last.user_id===(value.user_id||'')){last.count++;last.created_at=this.clock();return}
    this.failures.push({code,title,advice,scope,created_at:this.clock(),count:1,bot_id:value.bot_id||'',user_id:value.user_id||'',group_id:value.group_id||'',message_id:value.message_id||'',stage})
    if(this.failures.length>30)this.failures.shift()
  }
  queueStatus() {
    // Derive from the existing ledger of admitted objects; no duplicate queue state.
    const sampled_at=this.clock()
    const waiting=[...this.queue],processing=[]
    let processingBatches=0
    for (const work of [...this.activeReplies.values(), ...this.backgroundReplies]) {
      const parts = work.parts.filter(value => this.pending.has(messageKey(value)))
      if (['collecting', 'cooldown'].includes(work.phase)) waiting.push(...parts)
      else if (parts.length) { processing.push(...parts); processingBatches++ }
    }
    const sources=new Map()
    const add=(value,stage)=>{
      const key=peerKey(value)
      if(!sources.has(key))sources.set(key,{kind:value.group_id?'group':'private',bot_id:value.bot_id,
        target_id:value.group_id||value.user_id,waiting:0,processing:0,mentioned_waiting:0,oldest_wait_seconds:null})
      const row=sources.get(key);row[stage]++
      if(stage==='waiting'){
        if(value.group_id&&value.mentioned)row.mentioned_waiting++
        const arrival=this.arrivals.get(value)
        if(Number.isFinite(arrival))row.oldest_wait_seconds=Math.max(row.oldest_wait_seconds??0,Math.max(0,sampled_at-arrival))
      }
    }
    waiting.forEach(value=>add(value,'waiting'));processing.forEach(value=>add(value,'processing'))
    const rows=[...sources.values()]
    const ages=rows.filter(row=>row.waiting&&row.oldest_wait_seconds!==null).map(row=>row.oldest_wait_seconds)
    return {sampled_at,waiting:waiting.length,processing:processing.length,processing_batches:processingBatches,
      private_waiting:waiting.filter(value=>!value.group_id).length,group_waiting:waiting.filter(value=>value.group_id).length,
      oldest_wait_seconds:ages.length?Math.max(...ages):null,capacity_dropped:this.state.dropped,expired_group_skipped:this.state.expiredGroup,superseded_group_skipped:this.state.supersededGroup||0,policy:queuePolicy(this.policy()),
      persistence:this.inbox?.snapshot()||{enabled:false},capacity:{private:128,group:256},batch:BURST,
      sources:rows.sort((a,b)=>b.waiting-a.waiting||(b.oldest_wait_seconds??0)-(a.oldest_wait_seconds??0))}
  }
  idleGroupExpired(value,policy=queuePolicy(this.policy()),now=this.clock()){
    const arrival=this.arrivals.get(value),limit=policy.group_idle_ttl_seconds
    return Boolean(limit&&opportunisticText(value,this.policy())&&Number.isFinite(arrival)&&now-arrival>=limit)
  }
  newerGroupMessages(parts){
    if(!queuePolicy(this.policy()).follow_latest||!parts.every(value=>opportunisticText(value,this.policy())))return []
    const key=peerKey(parts[0]),result=[];let bytes=0
    for(const next of [...this.queue].reverse()){
      if(peerKey(next)!==key||next.video_needs_url||!admitted(next,this.policy()))continue
      const size=Buffer.byteLength(JSON.stringify(next))
      if(bytes+size>32768)continue
      result.unshift(next);bytes+=size;if(result.length===40)break
    }
    return result
  }
  async supersedeReply(parts,result,route){
    if(result.kind==='command')return false
    const newer=this.newerGroupMessages(parts);if(!newer.length)return false
    const response=await this.request(route,{id:result.id,state:'observed',newer_messages:newer})
    if(!response.changed)return false
    this.state.supersededGroup=(this.state.supersededGroup||0)+parts.length;this.state.skipped+=parts.length
    return true
  }
  skipExpired(value){
    const key=messageKey(value)
    if(!this.expiredMessages.has(key)){
      // Preserve this decision through duplicate delivery within the original intake window.
      this.expiredMessages.set(key,value.timestamp+300);this.state.expiredGroup++;this.state.skipped++
    }
    this.pending.delete(key)
    this.inbox?.finish([value])
  }
  pruneExpiredWaiting(policy=queuePolicy(this.policy())){
    const now=this.clock()
    for(const [key,until] of this.expiredMessages)if(until<now)this.expiredMessages.delete(key)
    if(!policy.group_idle_ttl_seconds)return
    for(let index=0;index<this.queue.length;){
      if(this.idleGroupExpired(this.queue[index],policy,now))this.skipExpired(this.queue.splice(index,1)[0])
      else index++
    }
  }
  rememberGroupReplies(target, ids){
    const now=this.clock()
    for(const message_id of ids){
      if(!/^-?[1-9]\d{0,19}$/.test(message_id))continue
      const key=messageKey({...target,message_id})
      this.groupReplyReceipts.delete(key)
      this.groupReplyReceipts.set(key,now+GROUP_REPLY_PRIORITY_SECONDS)
    }
    while(this.groupReplyReceipts.size>GROUP_REPLY_PRIORITY_LIMIT)
      this.groupReplyReceipts.delete(this.groupReplyReceipts.keys().next().value)
  }
  isDirect(value, now){
    if(!value.group_id||value.mentioned||value.called_by_name)return true
    if(!value.reply_to||value.text.startsWith('/'))return false
    return (this.groupReplyReceipts.get(messageKey({...value,message_id:value.reply_to}))??0)>now
  }
  takeNext(){
    const policy=queuePolicy(this.policy());this.pruneExpiredWaiting(policy)
    const first=this.queue.findIndex(value=>!this.activeReplies.has(peerKey(value)))
    if(first<0)return null
    if(policy.priority==='fifo'){this.priorityStreak=0;return this.queue.splice(first,1)[0]}
    const seen=new Set(),now=this.clock()
    const index=this.queue.findIndex(value=>{
      const key=peerKey(value);if(seen.has(key)||this.activeReplies.has(key))return false
      seen.add(key);return this.isDirect(value,now)
    })
    if(index<=first||this.priorityStreak>=3){this.priorityStreak=0;return this.queue.splice(first,1)[0]}
    this.priorityStreak++;return this.queue.splice(index,1)[0]
  }
  collectIndex(value){return queuePolicy(this.policy()).priority==='direct_first'?this.queue.findIndex(next=>peerKey(next)===peerKey(value)):0}
  retainUnexpired(parts){
    const policy=queuePolicy(this.policy()),now=this.clock()
    return parts.filter(value=>{if(!this.idleGroupExpired(value,policy,now))return true;this.skipExpired(value);return false})
  }
  async receive(event) {
    try{this.restoreWaiting()}catch{this.state.lastError='待处理消息落盘失败或恢复失败，本条未提交模型。';this.state.dropped++;return}
    if(this.botNames&&event?.message_type==='group'&&String(event.self_id)===this.onebot.selfId){
      const ensure=this.botNames.ensure(String(event.group_id))
      if(event.message?.some(part=>part?.type==='at'&&String(part.data?.qq)===this.onebot.selfId))void ensure.catch(()=>{})
      else await ensure
    }
    const config = this.policy()
    const value = event?.notice_type==='group_upload' ? (config.group_enabled===true?groupUploadEvent(event,this.onebot.selfId,config.allowed_groups||[],this.clock()):null) : event?.message_type==='group' ? (config.group_enabled===true?groupEvent(event,this.onebot.selfId,config.allowed_groups||[],this.clock(),(config.group_response_tier??1)>=2||config.group_active_topic_enabled===true,this.botNames?.names(String(event.group_id))||[],true):null)
      : config.enabled === false ? null : textEvent(event, this.onebot.selfId, config.allowed_users, this.clock(),true)
    if (!value) { this.state.skipped++; return }
    this.pruneExpiredWaiting(queuePolicy(config))
    const key = messageKey(value)
    if(this.expiredMessages.has(key)){this.state.skipped++;return}
    if (this.pending.has(key)) {
      if (['user_id','text','reply_to','image_url','image_urls','video_url','video_needs_url','record_file','file_info','forward','mentioned'].some(k => JSON.stringify(this.pending.get(key)[k]) !== JSON.stringify(value[k]))) this.state.lastError = '同一 QQ 消息编号的内容冲突，本次未重复处理。'
      this.state.skipped++; return
    }
    if (this.queue.filter(v=>Boolean(v.group_id)===Boolean(value.group_id)).length >= (value.group_id?256:128)) { this.state.dropped++;this.state.skipped++;this.state.lastError = '待处理消息已满，本条已跳过，不会补发。'; return }
    if(this.inbox){try{if(!this.inbox.enqueue(value,this.clock())){this.state.skipped++;return}}catch{this.state.lastError='待处理消息落盘失败，本条未提交模型；请检查磁盘和队列文件。';this.state.dropped++;return}}
    this.arrivals.set(value, this.clock());this.timingArrivals.set(value,this.monotonic()); this.pending.set(key, value)
    this.queue.push(value); this.state.received++
    if (this.running) this.wakeDrain?.()
    else await this.drain()
  }
  async collect(value,parts,progress){return collectBurst(this,value,parts,progress)}
  restoreWaiting(){
    const bot=this.onebot.selfId
    if(!this.inbox||!bot||this.recoveryBot===bot)return
    const valid=(v,now)=>{
      const parts=[{type:'text',data:{text:v.text}}]
      if(v.mentioned)parts.push({type:'at',data:{qq:bot}})
      if(v.reply_to)parts.push({type:'reply',data:{id:v.reply_to}})
      for(const url of v.image_urls||[v.image_url].filter(Boolean))parts.push({type:'image',data:{url}})
      if(v.record_file)parts.push({type:'record',data:{file:v.record_file}})
      if(v.video_url)parts.push({type:'video',data:{url:v.video_url}})
      if(v.video_needs_url===true)parts.push({type:'video',data:{}})
      if(v.forward===true)parts.push({type:'forward',data:{}})
      if(v.file_info)return false
      const event={post_type:'message',message_type:v.group_id?'group':'private',sub_type:v.group_id?'normal':'friend',self_id:v.bot_id,user_id:v.user_id,group_id:v.group_id,message_id:v.message_id,time:v.timestamp,message:parts}
      const current=this.policy(),parsed=v.group_id?groupEvent(event,bot,current.allowed_groups||[],now,(current.group_response_tier??1)>=2||current.group_active_topic_enabled===true,[],true):textEvent(event,bot,current.allowed_users,now,true)
      const original={...v},identity={...parsed};delete original.called_by_name;delete identity.called_by_name
      return parsed&&(!('called_by_name' in v)||typeof v.called_by_name==='boolean')&&admitted(parsed,current)&&JSON.stringify(identity)===JSON.stringify(original)
    }
    const recovered=this.inbox.recover(bot,valid,this.clock());this.recoveryBot=bot
    for(const entry of recovered){
      const value=entry.value,key=messageKey(value);if(this.pending.has(key))continue
      this.arrivals.set(value,entry.arrival);this.timingArrivals.set(value,this.monotonic()-Math.max(0,this.clock()-entry.arrival));this.pending.set(key,value);this.queue.push(value)
    }
  }
  async recoverWaiting(){
    this.restoreWaiting()
    const receipts = this.recoverPortraitReceipts()
    if(this.running)this.wakeDrain?.()
    else if(this.queue.length)await this.drain()
    await receipts
  }
  async postPortraitReceipt(bot, receipt) {
    const key=bot+':'+receipt.id
    this.portraitReceiptsInFlight.add(key)
    try {
      const acknowledged=await this.request('/qq/delivery',{...receipt,state:'sent'})
      if(typeof acknowledged?.changed!=='boolean')throw Error('missing_portrait_receipt_ack')
      if(!acknowledged.changed&&typeof acknowledged.receipt_recorded!=='boolean')throw Error('portrait_receipt_pending')
      this.inbox?.finishPortraitReceipt(bot,receipt.id)
      return acknowledged.receipt_recorded ?? acknowledged.changed
    } finally {
      this.portraitReceiptsInFlight.delete(key)
    }
  }
  async recoverPortraitReceipts() {
    const bot=this.onebot.selfId
    if(!this.inbox||!bot||!this.onebot.connected)return
    for(const {bot_id,...receipt} of this.inbox.pendingPortraitReceipts(bot)){
      if(!this.onebot.connected||this.onebot.selfId!==bot)break
      if(this.portraitReceiptsInFlight.has(bot_id+':'+receipt.id))continue
      try{
        const recorded=await this.postPortraitReceipt(bot_id,receipt)
        if(!recorded&&this.state.lastError===PORTRAIT_RECEIPT_PENDING)this.state.lastError=PORTRAIT_RECEIPT_REJECTED
      }catch{break}
    }
    if(!this.inbox.pendingPortraitReceipts(bot).length&&this.state.lastError===PORTRAIT_RECEIPT_PENDING)this.state.lastError=''
  }
  async waitToReply(value, progress) {
    const key = peerKey(value)
    while (true) {
      const policy = this.policy()
      if (!admitted(value,policy)
          || value.timestamp < this.clock() - 300 || value.bot_id !== this.onebot.selfId) return false
      // The Host owns durable per-group timing, including explicit zero and inheritance.
      if(value.group_id){progress({cooldownUntil:0});return true}
      const until = (this.lastReplied.get(key) ?? -Infinity) + (policy.reply_interval_seconds || 0)
      const remaining = until - this.clock()
      if (remaining <= 0) { progress({cooldownUntil:0}); return true }
      progress({phase:'cooldown',cooldownUntil:until})
      await this.wait(Math.min(remaining * 1000, 1000))
    }
  }
  async sendVoice(result, value, progress) {
    if (result.kind === 'command') return
    const policy = this.policy()
    if (!['received', 'always'].includes(policy.voice_reply) || (policy.voice_reply === 'received' && !value.record_file)) return
    let sending = false
    try {
      progress({phase:'synthesizing_voice'})
      const reply = await this.request('/qq/voice', { id: result.id })
      if (!reply.audio) { if (reply.error) this.state.lastError = reply.error; return }
      if (typeof reply.audio !== 'string' || reply.audio.length > 8 * 1024 * 1024 || !/^[A-Za-z0-9+/]+=*$/.test(reply.audio))
        throw Error('invalid_voice_payload')
      if (!this.policy().allowed_users.includes(value.user_id) || this.policy().voice_reply === 'never') return
      const claim = await this.request('/qq/voice/delivery', { id: result.id, state: 'sending' })
      if (!claim.changed) return
      sending = true; progress({phase:'sending_voice'})
      // QQ voice is its own native message. Text/sticker already has a separate receipt.
      const receipt = await this.onebot.sendSegments('private', value.user_id, [{ type: 'record', data: { file: 'base64://' + reply.audio } }])
      if (receipt?.message_id == null) throw Error('missing_voice_receipt')
      await this.request('/qq/voice/delivery', { id: result.id, state: 'sent', message_id: String(receipt.message_id) })
    } catch {
      if (sending) try { await this.request('/qq/voice/delivery', { id: result.id, state: 'uncertain' }) } catch {}
      this.state.lastError = sending ? '文字已发送，语音发送结果未确认，不自动重发。' : '文字已发送，角色语音生成失败，请检查语音后台。'
    }
  }
  async reminderTick() {
    const policy = this.policy()
    if (this.running || this.queue.length || !this.onebot.connected || !this.onebot.selfId || (policy.enabled === false && !policy.group_enabled)) return
    this.running = true
    let reminder = null, claimed = false
    try {
      this.state.phase = 'checking_reminders'
      reminder = await this.request('/qq/reminders/next', {bot_id:this.onebot.selfId})
      if (reminder.state !== 'ready') return
      if (reminder.bot_id !== this.onebot.selfId || !/^[1-9]\d{4,11}$/.test(reminder.user_id)
          || !/^r_[a-f0-9]{16}$/.test(reminder.id) || !/^[a-f0-9]{32}$/.test(reminder.claim_token)
          || typeof reminder.reply !== 'string' || !reminder.reply || reminder.reply.length > 500) throw Error('invalid_reminder')
      const group = reminder.kind === 'group'
      if ((reminder.kind && !['private','group'].includes(reminder.kind)) || (group && !/^[1-9]\d{4,11}$/.test(reminder.group_id))
          || (!group && reminder.group_id)) throw Error('invalid_reminder_scope')
      const current = this.policy()
      if (group ? !current.group_enabled || !current.allowed_groups?.includes(reminder.group_id)
          : current.enabled === false || !current.allowed_users.includes(reminder.user_id)) return
      const fields = {bot_id:this.onebot.selfId,id:reminder.id,claim_token:reminder.claim_token}
      claimed = true
      const claim = await this.request('/qq/reminders/delivery', {...fields,state:'sending'})
      if (!claim.changed) return
      if (claim.user_id !== reminder.user_id || claim.reply !== reminder.reply || claim.group_id !== reminder.group_id
          || (claim.kind === 'group') !== group) throw Error('reminder_scope_changed')
      this.state.phase = 'sending_reminder'
      const segments = [{type:'text',data:{text:claim.reply}}]
      if(group)segments.unshift({type:'at',data:{qq:claim.user_id}},{type:'text',data:{text:' '}})
      const receipt = await this.onebot.sendSegments(group?'group':'private',group?claim.group_id:claim.user_id,segments)
      if (receipt?.message_id == null) throw Error('missing_send_receipt')
      await this.request('/qq/reminders/delivery',{...fields,state:'sent',message_id:String(receipt.message_id)})
      this.state.reminderSent = (this.state.reminderSent || 0) + 1
      this.state.lastReplyAt = new Date().toISOString()
      if(!group)this.lastReplied.set(reminder.bot_id+':'+reminder.user_id,this.clock())
    } catch {
      if (claimed) try { await this.request('/qq/reminders/delivery',{bot_id:reminder.bot_id,id:reminder.id,claim_token:reminder.claim_token,state:'uncertain'}) } catch {}
      this.state.lastError = claimed ? '提醒发送未确认，不自动重发；可在定时提醒页核对。' : '提醒检查未完成，尚未尝试发送。'
    } finally {
      this.running = false; this.state.phase = this.onebot.connected ? 'ready' : 'waiting_login'
      if (this.queue.length) void this.drain().catch(() => { this.state.lastError='处理排队消息失败' })
    }
  }
  async dispatchGroup(result,value) {
    if(!/^d_[a-f0-9]{32}$/.test(result.dispatch_id))throw Error('invalid_dispatch_id')
    let claim=null,attempted=false
    try {
      claim=await this.request('/qq/dispatch/claim',{uid:result.dispatch_id,turn_id:result.id})
      if(!claim.changed){if(typeof claim.reply!=='string'||!claim.reply)throw Error('missing_dispatch_receipt');result.reply=claim.reply;return}
      const current=this.policy()
      if(claim.id!==result.dispatch_id||claim.turn_id!==result.id||claim.bot_id!==value.bot_id
        ||!current.group_enabled||!current.allowed_groups?.includes(claim.group_id)
        ||current.enabled===false||!current.allowed_users.includes(value.user_id)
        ||!/^\d{5,12}$/.test(claim.group_id)||typeof claim.text!=='string'||!claim.text||claim.text.length>2000
        ||!Array.isArray(claim.mentions)||claim.mentions.length>1||claim.mentions.some(id=>!/^\d{5,12}$/.test(id))
        ||!/^[a-f0-9]{32}$/.test(claim.claim_token))throw Error('invalid_dispatch_payload')
      const segments=claim.mentions.flatMap(id=>[{type:'at',data:{qq:id}},{type:'text',data:{text:' '}}])
      segments.push({type:'text',data:{text:claim.text}})
      attempted=true
      const receipt=await this.onebot.sendSegments('group',claim.group_id,segments)
      if(receipt?.message_id==null)throw Error('missing_dispatch_send_receipt')
      const final=await this.request('/qq/dispatch/delivery',{uid:claim.id,token:claim.claim_token,state:'sent',message_id:String(receipt.message_id)})
      if(typeof final.reply!=='string'||!final.reply)throw Error('missing_dispatch_private_receipt')
      result.reply=final.reply
    }catch(error){
      if(!claim?.changed||!claim.claim_token)throw error
      const final=await this.request('/qq/dispatch/delivery',{uid:claim.id,token:claim.claim_token,state:attempted?'uncertain':'cancelled'})
      if(typeof final.reply!=='string'||!final.reply)throw error
      result.reply=final.reply
    }
  }
  setReplyLimit(limit) {
    this.replyLimit = limit === 2 ? 2 : 1
    this.wakeDrain?.()
  }

  publishReplyState() {
    const work = this.activeReplies.values().next().value ?? this.backgroundReplies.values().next().value
    this.state.phase = work?.phase ?? (this.onebot.connected ? 'ready' : 'waiting_login')
    this.state.cooldownUntil = work?.cooldownUntil ?? 0
    this.state.collectUntil = work?.collectUntil ?? 0
    this.state.collectCount = work?.collectCount ?? 0
  }

  detachReply(work) {
    const key = peerKey(work.parts[0])
    if (work.detached || this.activeReplies.get(key) !== work) return
    work.detached = true
    this.activeReplies.delete(key)
    this.backgroundReplies.add(work)
    this.publishReplyState()
    this.wakeDrain?.()
  }

  resumeReplyDelivery(work) {
    const key = peerKey(work.parts[0])
    return new Promise(resume => {
      // Messages already waiting when the image became ready can still ask to stop it.
      work.delivery = {key, resume, earlier: new Set(this.queue.filter(value => peerKey(value) === key))}
      this.wakeDrain?.()
    })
  }

  resumeReadyDelivery() {
    if (this.activeReplies.size >= this.replyLimit) return false
    const work = [...this.backgroundReplies].find(({delivery}) => delivery
      && !this.activeReplies.has(delivery.key)
      && !this.queue.some(value => delivery.earlier.has(value)))
    if (!work) return false
    const {key, resume} = work.delivery
    delete work.delivery
    this.backgroundReplies.delete(work)
    this.activeReplies.set(key, work)
    this.publishReplyState()
    resume()
    return true
  }

  async drain() {
    if (this.running) return
    this.running = true
    try {
      while (true) {
        if (this.resumeReadyDelivery()) continue
        // Let the first burst collect before releasing another conversation.
        const active = this.activeReplies
        const canStart = active.size < this.replyLimit
          && [...active.values()].every(work => work.phase !== 'collecting')
        const value = canStart ? this.takeNext() : null
        if (value) {
          const key = peerKey(value)
          const work = {parts:[value],phase:'collecting',cooldownUntil:0,collectUntil:0,collectCount:0}
          active.set(key, work)
          this.publishReplyState()
          void this.processReply(work).catch(error => {
            this.recordFailure(error,value,false,work.phase)
            this.state.lastError = '本条回复处理未完成，请检查本地 QQ 队列。'
          }).finally(() => {
            if (active.get(key) === work) active.delete(key)
            this.backgroundReplies.delete(work)
            this.publishReplyState()
            this.wakeDrain?.()
          })
          continue
        }
        if (!active.size && !this.backgroundReplies.size) break
        await new Promise(resolve => { this.wakeDrain = resolve })
        this.wakeDrain = null
      }
    } finally {
      this.running = false
      this.wakeDrain = null
      this.publishReplyState()
    }
  }

  async processReply(work) {
    let value = work.parts[0]
    const progress = changes => {
      Object.assign(work, changes)
      this.publishReplyState()
      this.wakeDrain?.()
    }
    const replyRoute=value.group_id?'/qq/group/reply':'/qq/reply', deliveryRoute=value.group_id?'/qq/group/delivery':'/qq/delivery'
    let result, sending = false, parts = work.parts, acceptsPartialDelivery = false
    let portraitReceipt = null, receiptSaved = false
    const messageIds = [], messageParts = []
    let timing=null
    try {
      await this.collect(value, parts, progress)
      work.parts=parts=this.retainUnexpired(parts)
      if(!parts.length)return
      value=parts[0]
      progress({collectUntil:0,collectCount:0})
      if (!await this.waitToReply(value, progress)) return
      work.parts=parts=this.retainUnexpired(parts)
      if(!parts.length)return
      value=parts[0]
      let payload=parts.length>1?{messages:parts}:value
      if (value.video_needs_url) {
        progress({phase:'loading_video'})
        const url=await refreshVideoUrl(this.onebot,value)
        if (!url || !this.onebot.connected || value.bot_id!==this.onebot.selfId
            || !admitted(value,this.policy()) || value.timestamp<this.clock()-300) {
          this.state.skipped++
          if (!url) this.state.lastError='这条 QQ 视频暂时取不到播放地址，未交给角色分析。'
          return
        }
        const {video_needs_url,...event}=value
        payload={...event,video_url:url}
      }
      timing={scope:value.group_id?'group':'private',kind:'unknown',outcome:'not_sent',originals:parts.length,arrived:null,backend_start:this.monotonic(),backend_end:null,delivery_start:null,end:null,ended_at:null}
      timing.identity={scope:timing.scope,bot_id:value.bot_id,target_id:value.group_id||value.user_id,message_id:value.message_id,turn_id:''}
      const arrivals=parts.map(part=>this.timingArrivals.get(part)).filter(Number.isFinite);if(arrivals.length)timing.arrived=Math.min(...arrivals)
      progress({phase:'generating'}); this.state.lastError = ''
      this.inbox?.start(parts)
      const newer=this.newerGroupMessages(parts)
      if(newer.length)payload={...payload,newer_messages:newer}
      result = !value.group_id && this.backgroundPortraits
        ? await this.request('/qq/reply/stream', payload, false, () => this.detachReply(work))
        : await this.request(replyRoute,payload)
      timing.identity.turn_id=result.id||''
      timing.backend_end=this.monotonic();timing.kind=result.kind==='command'?'command':result.state==='observed'?'observation':'dialogue';timing.outcome=result.state
      if(result.state==='observed'&&result.reason==='superseded'){
        this.state.supersededGroup=(this.state.supersededGroup||0)+parts.length;this.state.skipped+=parts.length
      }
      if(value.group_id&&value.mentioned&&result.state==='cooldown') this.state.lastError='群聊仍在冷却，本次 @ 已跳过；冷却结束后可重新提问。'
      if(value.group_id&&['group_paused','cancelled'].includes(result.state)) this.state.lastError='此群已单独暂停或本条已取消，不会补发；恢复后请重新 @ 提问。'
      if (result.state !== 'generated' || !result.reply) return
      if (work.detached) await this.resumeReplyDelivery(work)
      if (!(value.group_id?admitted(value,this.policy()):this.policy().allowed_users.includes(value.user_id))) return
      if(value.group_id&&await this.supersedeReply(parts,result,deliveryRoute)){timing.outcome='observed';return}
      if(!value.group_id&&result.dispatch_id)await this.dispatchGroup(result,value)
      timing.delivery_start=this.monotonic()
      const claim = await this.request(deliveryRoute, { id: result.id, state: 'sending' })
      if (!claim.changed) return
      acceptsPartialDelivery = claim.accepts_partial_delivery === true
      sending = true; progress({phase:'sending'})
      if(value.group_id&&await this.supersedeReply(parts,result,deliveryRoute)){sending=false;timing.outcome='observed';return}
      // Segments keep model-produced CQ strings inert. Recipient comes only from the admitted event.
      const images = []
      const hasRequestedArt = Array.isArray(claim.images) && claim.images.length > 0
      if (value.group_id ? this.policy().group_send_stickers : this.policy().send_stickers) {
        const pictures = hasRequestedArt ? claim.images.slice(0, 3) : [claim.sticker]
        for (const picture of new Set(pictures)) {
          if (typeof picture === 'string' && /^data:image\/(gif|png|jpeg|webp);base64,[A-Za-z0-9+/]+=*$/.test(picture)
              && picture.length <= 4 * 1024 * 1024 + 64)
            images.push({ type: 'image', data: { file: 'base64://' + picture.split(',')[1] } })
        }
      }
      const quote = value.group_id ? this.policy().group_quote_replies??true : this.policy().quote_replies
      let body = result.reply
      if (claim.portrait && !images.length) body = claim.portrait_fallback || '图画出来了，但这次没能附上。'
      else if (claim.portrait && work.detached && !quote) body = '你刚才让我画的那张，给你。'
      const dialogue = result.kind !== 'command' && !claim.portrait && !hasRequestedArt
      const chunks = (dialogue ? replyParts(body, { breakAfter: claim.message_breaks }) : [body])
        .map(text => [{ type: 'text', data: { text } }])
      if (!dialogue) chunks[0].push(...images)
      const quoteId = claim.file_notice||value.file_notice ? '' : claim.quote_message_id ?? value.message_id
      if (quote && /^-?[1-9]\d{0,19}$/.test(quoteId))
        chunks[0].unshift({ type: 'reply', data: { id: quoteId } })
      const send = async segments => {
        const policy = this.policy()
        const allowed = value.group_id ? admitted(value,policy) : policy.allowed_users.includes(value.user_id)
        if (!this.onebot.connected || this.onebot.selfId !== value.bot_id || !allowed) throw Error('recipient_changed')
        const receipt = await this.onebot.sendSegments(value.group_id?'group':'private', value.group_id||value.user_id, segments)
        if (!/^-?[1-9]\d{0,19}$/.test(String(receipt?.message_id))) throw Error('missing_send_receipt')
        messageIds.push(String(receipt.message_id))
        messageParts.push(segments.find(segment => segment.type === 'text')?.data.text ?? null)
      }
      for (const chunk of chunks) await send(chunk)
      let stickerUncertain = false
      if (dialogue && images.length) {
        try { await send(images) } catch {
          // An optional sticker cannot invalidate text that QQ has already confirmed.
          stickerUncertain = true
        }
      }
      const receipts = messageIds.length > 1 ? { message_ids: messageIds.slice(1) } : {}
      if (messageIds.length > 1 && claim.accepts_message_parts === true) receipts.message_parts = messageParts
      if (claim.portrait && claim.accepts_portrait_receipt === true) {
        portraitReceipt = {id:result.id,message_id:messageIds[0],portrait_image:images.length>0}
        if(this.inbox)try{
          this.inbox.recordPortraitReceipt({bot_id:value.bot_id,...portraitReceipt})
          receiptSaved=true
        }catch{}
        if(!await this.postPortraitReceipt(value.bot_id,portraitReceipt)){
          this.state.lastError=PORTRAIT_RECEIPT_REJECTED
        }
      } else {
        const recorded=await this.request(deliveryRoute, {id:result.id,state:'sent',message_id:messageIds[0],...receipts})
        if(value.group_id&&result.kind!=='command'&&recorded.changed===true)this.rememberGroupReplies(value,messageIds)
      }
      this.state.sent++; this.state.lastReplyAt = new Date().toISOString()
      timing.end=this.monotonic();timing.ended_at=this.clock();timing.outcome='sent'
      if(!value.group_id)this.lastReplied.set(peerKey(value), this.clock())
      if(!value.group_id) await this.sendVoice(result, value, progress)
      if(stickerUncertain && !this.state.lastError) this.state.lastError='文字已发送，表情包的发送结果未确认。'
    } catch (error) {
      if(portraitReceipt){
        this.state.sent++;this.state.lastReplyAt=new Date().toISOString()
        this.lastReplied.set(peerKey(value),this.clock())
        timing.end=this.monotonic();timing.ended_at=this.clock();timing.outcome='sent'
        this.state.lastError=receiptSaved?PORTRAIT_RECEIPT_PENDING:'QQ 已回执，本地暂未能写入送达记录。'
        return
      }
      this.recordFailure(error,value,sending,work.phase)
      if(timing){timing.end=this.monotonic();timing.ended_at=this.clock();timing.backend_end??=timing.end;timing.outcome=sending?'uncertain':'failed'}
      // Never resend an uncertain message or retry an uncertain model request.
      if (sending) try {
        const confirmed = acceptsPartialDelivery && messageIds.length ? {
          message_id: messageIds[0], message_ids: messageIds.slice(1), message_parts: messageParts,
        } : {}
        await this.request(deliveryRoute, { id: result.id, state: 'uncertain', ...confirmed })
      } catch {}
      this.state.lastError = sending
        ? (messageIds.length ? '已有部分消息送达，其余内容的发送结果未确认。' : '发送结果未确认，本条不会自动重发。')
        : '本条回复失败，未自动重试；请检查 Amadeus 与聊天连接。'
    } finally {
      if(timing){timing.end??=this.monotonic();timing.ended_at??=this.clock();this.replyTiming.finish(timing)}
      try { this.inbox?.finish(parts) }
      finally { for (const part of parts) this.pending.delete(messageKey(part)) }
    }
  }

}

export async function proactiveOpportunity({onebot,request,policy,idle,activity=()=>null,channel='group',onGroupDelivery}) {
  const targets={group:{flag:'group_enabled',list:'allowed_groups',target:'group_id',route:'/qq/proactive'},private:{flag:'enabled',list:'allowed_users',target:'user_id',route:'/qq/peer-proactive'}}
  const target=targets[channel];if(!target)throw Error('invalid_proactive_channel')
  const bot = onebot.selfId, startedAtActivity = activity()
  if(!idle()||!onebot.connected||!bot||!policy()[target.flag])return 'paused'
  const stillEligible = result => {
    const current = policy()
    return idle() && activity() === startedAtActivity && onebot.connected && onebot.selfId === bot
      && current[target.flag] && current[target.list]?.includes(result[target.target])
  }
  let result,claimed=false,sending=false
  try {
    result=await request(target.route+'/tick',{bot_id:bot})
    if(result.state!=='generated')return result.state
    if(!stillEligible(result)) {
      await request(target.route+'/delivery',{id:result.id,state:'cancelled'});return 'cancelled'
    }
    claimed=(await request(target.route+'/delivery',{id:result.id,state:'sending'})).changed===true
    if(!claimed||!stillEligible(result))return 'cancelled'
    sending=true
    const receipt=await onebot.sendSegments(channel,result[target.target],[{type:'text',data:{text:result.reply}}])
    if(receipt?.message_id==null)throw Error('missing_receipt')
    const confirmed=await request(target.route+'/delivery',{id:result.id,state:'sent',message_id:String(receipt.message_id)})
    if(confirmed.changed===true&&channel==='group')onGroupDelivery?.({bot_id:bot,group_id:result.group_id},[String(receipt.message_id)])
    return confirmed.changed===true?'sent':'uncertain'
  } catch {
    if(sending)try{await request(target.route+'/delivery',{id:result.id,state:'uncertain'})}catch{}
    return sending?'uncertain':'failed'
  } finally {
    // The claim alone does not mean the gateway handed the message to QQ.
    if(claimed&&!sending)try{await request(target.route+'/delivery',{id:result.id,state:'not_attempted'})}catch{}
  }
}

export async function proactiveIdleOpportunities(options) {
  const state=await proactiveOpportunity(options)
  return ['idle','paused','budget'].includes(state)&&options.idle()
    ? proactiveOpportunity({...options,channel:'private'}) : state
}

export async function readReplyStream(response, onBackground) {
  let pending = '', detached = false
  for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
    pending += chunk
    let boundary
    while ((boundary = pending.indexOf('\n')) >= 0) {
      if (boundary > 65536) throw Error('Amadeus QQ reply stream is too large')
      const item = JSON.parse(pending.slice(0, boundary))
      pending = pending.slice(boundary + 1)
      if (item.event === 'background_portrait' && !detached) {
        detached = true
        onBackground()
      } else if (item.result && typeof item.result === 'object') {
        return item.result
      } else if (item.error) {
        const error = new Error('Amadeus QQ reply failed')
        error.status = item.error.status
        error.detail = item.error.detail
        throw error
      } else throw Error('Invalid Amadeus QQ reply stream')
    }
    if (pending.length > 65536) throw Error('Amadeus QQ reply stream is too large')
  }
  throw Error('Amadeus QQ reply stream ended before the result')
}

function localPort(value, name) {
  if (!Number.isInteger(value) || value < 1 || value > 65535) throw new Error(`端口设置无效 ${name}`)
  return value
}

export async function main(configPath) {
  if (!configPath) throw new Error('请使用 tools/qq_memory.py start 启动 QQ 通道')
  const policy = () => JSON.parse(fs.readFileSync(configPath, 'utf8').replace(/^\uFEFF/, ''))
  const config = policy()
  if (!/^[1-9]\d{4,11}$/.test(config.expected_bot_id)) throw new Error('本项目机器人 QQ 账号绑定无效')
  if (typeof config.enabled !== 'boolean' || !Array.isArray(config.allowed_users) || !config.allowed_users.length
      || ![config.token, config.console_token, config.onebot_token].every(token => /^[a-f0-9]{64}$/.test(token)))
    throw new Error('QQ 通道配置尚未完成')
  const backend = `http://127.0.0.1:${localPort(config.backend_port, 'backend_port')}`
  const consolePort = localPort(config.console_port, 'console_port')
  const origin = `http://127.0.0.1:${consolePort}`
  async function request(route, body, administration = false, onBackground) {
    const response = await fetch(backend + route, { method: body ? 'POST' : 'GET',
      headers: { Authorization: 'Bearer ' + (administration ? config.console_token : config.token), ...(body ? { 'Content-Type': 'application/json' } : {}) },
      ...(body ? { body: JSON.stringify(body) } : {}), signal: AbortSignal.timeout(
        administration && route === '/qq/peer-proactive' && body?.operation === 'watch_preview' ? 165_000
        : route === '/qq/reading/preview' ? 65_000 : ['/qq/reflection/tick','/qq/knowledge','/qq/group/knowledge','/qq/episodes','/qq/group/episodes','/qq/episodes/tick','/qq/group/episodes/tick','/qq/reply','/qq/reply/stream','/qq/group/reply', '/qq/voice', '/qq/reading/tick','/qq/proactive/tick','/qq/peer-proactive/tick','/qq/group/memory/maintenance/tick','/qq/group/memory/maintenance','/qq/peer-memory/maintenance','/qq/peer-memory/maintenance/tick'].includes(route) ? 300_000 : ['/qq/stickers','/qq/backups','/qq/backups/tick'].includes(route) && body ? 140_000 : 5000) })
    if (!response.ok) {
      const error = new Error(`Amadeus QQ HTTP ${response.status}`); error.status = response.status
      try { const value = await response.json(); if (typeof value.detail === 'string') error.detail = value.detail } catch {}
      throw error
    }
    return typeof onBackground === 'function' ? readReplyStream(response, onBackground) : response.json()
  }
  let gateway
  const onebot = new OneBotClient({
    wsUrl: `ws://127.0.0.1:${localPort(config.onebot_ws_port, 'onebot_ws_port')}`,
    httpUrl: `http://127.0.0.1:${localPort(config.onebot_http_port, 'onebot_http_port')}`,
    accessToken: config.onebot_token, expectedSelfId: config.expected_bot_id,
    onEvent: event => { void gateway.receive(event).catch(() => { gateway.state.lastError = '读取本地 QQ 设置失败，请检查配置文件' }) }
  })
  const botNames=new QQBotNames(onebot,policy)
  gateway = new QQGateway({ onebot, config, request, policy,botNames, inbox:new QQInbox(path.join(path.dirname(configPath),'inbox.json')) })
  let backendState = null
  const refresh = async () => {
    void botNames.refresh()
    try { backendState = await request('/qq/status') }
    catch { backendState = null }
    gateway.setReplyLimit(backendState?.parallel_replies)
    gateway.backgroundPortraits = backendState?.background_portraits === true
    if(backendState?.ready&&onebot.connected)void gateway.recoverWaiting().catch(()=>{gateway.state.lastError='恢复待处理消息失败，请检查本地队列文件。'})
  }
  let readingBusy = false, readingState = 'idle'
  const readingTick = async () => {
    if (readingBusy || gateway.running || gateway.queue.length || !onebot.connected || !onebot.selfId || !backendState?.ready || backendState.busy || backendState.quiet) return
    const current = policy()
    if (!current.enabled && !current.group_enabled) return
    readingBusy = true
    try {
      const indexed=await request('/qq/episodes/tick',{bot_id:onebot.selfId})
      if(!gateway.running&&!gateway.queue.length&&['idle','paused'].includes(indexed.state))await request('/qq/group/episodes/tick',{bot_id:onebot.selfId})
      if(gateway.running||gateway.queue.length)return
      readingState = (await request('/qq/reading/tick', {})).state
      if(!gateway.running&&!gateway.queue.length)await request('/qq/reflection/tick',{})
      if(['idle','budget'].includes(readingState)&&!gateway.running&&!gateway.queue.length){
        const maintenance=await request('/qq/group/memory/maintenance/tick',{bot_id:onebot.selfId})
        if(['idle','paused'].includes(maintenance.state)&&!gateway.running&&!gateway.queue.length){
          const peerMaintenance=await request('/qq/peer-memory/maintenance/tick',{bot_id:onebot.selfId})
          if(['idle','paused'].includes(peerMaintenance.state)&&!gateway.running&&!gateway.queue.length){
            await proactiveIdleOpportunities({onebot,request,policy,idle:()=>!gateway.running&&!gateway.queue.length,
              activity:()=>gateway.state.received,onGroupDelivery:(target,ids)=>gateway.rememberGroupReplies(target,ids)})
          }
        }
      }
    }
    catch { readingState = 'unavailable' }
    finally { readingBusy = false }
  }
  const health = () => ({ ...gateway.state, consoleVersion: 111, savedArtDelivery: true, portraitAttachmentCheck: true, shareCards: {heybox_news:true,bilibili_miniapp:true,qq_forward:true}, readingBusy, readingState, botId:onebot.selfId||'', quiet: backendState?.quiet === true, groupEnabled:policy().group_enabled===true,
    qqConnectionState:!onebot.connected?'protocol_offline':onebot.selfInfo&&config.expected_bot_id&&String(onebot.selfInfo.user_id)!==config.expected_bot_id?'account_mismatch':!onebot.selfId?'identifying_account':'ready',
    expectedBotId:config.expected_bot_id||'',
    queued: gateway.queue.length + (gateway.state.phase === 'cooldown' ? 1 : gateway.state.phase === 'collecting' ? gateway.state.collectCount : 0),
    enabled: policy().enabled, qqConnected: onebot.connected && Boolean(onebot.selfId),
    backendReady: backendState?.ready === true, character: backendState?.character?.short_name || '' })
  const server = http.createServer(createConsoleHandler({ origin, health, request, queueStatus:()=>gateway.queueStatus(), replyTiming:()=>gateway.replyTiming.snapshot(),turnTiming:turn=>gateway.replyTiming.forTurn(turn),diagnostics:()=>gateway.failures, botId: () => onebot.selfId,
    friends: () => qqFriends(onebot), groups:()=>qqGroups(onebot) }))
  server.requestTimeout = 15_000
  server.headersTimeout = 10_000
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(consolePort, '127.0.0.1', resolve) })
  await refresh()
  let backupBusy=false
  const backupTick=async()=>{
    if(backupBusy||!backendState?.ready||gateway.running||gateway.queue.length||readingBusy)return
    backupBusy=true
    try{await request('/qq/backups/tick',{})}catch(error){gateway.recordFailure(error)}finally{backupBusy=false}
  }
  const timer = setInterval(() => { void refresh() }, 5000)
  const readingTimer = setInterval(() => { void (async()=>{await backupTick();await readingTick()})() }, 60000)
  const reminderTimer = setInterval(() => { if(backendState?.ready && !backendState.quiet)void gateway.reminderTick() },20000)
  onebot.onStatus(() => { if (!gateway.running) gateway.state.phase = onebot.connected ? 'ready' : 'waiting_login' })
  await onebot.connect()
  const close = () => { clearInterval(timer); clearInterval(readingTimer); clearInterval(reminderTimer); onebot.close(); server.close(); process.exit(0) }
  process.on('SIGINT', close); process.on('SIGTERM', close)
  console.log(`QQ 控制台已启动 ${origin}`)
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv[2]).catch(error => { console.error('QQ 网关启动失败', error.message); process.exitCode = 1 })
}
