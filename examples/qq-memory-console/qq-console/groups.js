'use strict'
const groupState={settings:null,roster:null,selected:null,page:null,turns:[],busy:false,request:0}
Object.assign(groupState,{profile:null,profileRequest:0,profileBusy:false,profileTargets:'',historySearch:false,historyBusy:false,historyFilter:'',historyScope:'',historyConversation:null})
const groupIds=()=>$('allowed-groups').value.split(/[\s,，;；]+/).filter(Boolean)
const groupTriggers={superseded:'已有更新消息，跳过旧插话',document:'文件阅读',mention:'原生 @',role_reply:'引用角色已送达的群消息',name:'文字呼叫QQ昵称／本群名片',active_topic:'活跃话题跟进',keyword:'关键词触发',random:'概率触发',all:'全量观察',not_triggered:'未达到触发条件',cooldown:'群冷却，仅本地记录',budget:'自动观察预算已用尽，仅本地记录',ignored_member:'按成员名单跳过，未调用模型'}
function budgetControls(){
  $('group-budget-fields').disabled=!groupState.budgetReady
  for(const id of ['group-budget-hourly','group-budget-daily'])$(id).disabled=!groupState.budgetReady||!$('group-budget-enabled').checked
}
$('group-budget-enabled').addEventListener('change',budgetControls)
function renderObservationBudget(value){
  if(!value){text('group-budget-usage','选择已保存的群后，可读取当前机器人的全部群共享用量。');return}
  const used=`本小时 ${value.hour_used}/${value.hour_limit} 批，剩余 ${value.hour_remaining}；今日 ${value.day_used}/${value.day_limit} 批，剩余 ${value.day_remaining}。`
  text('group-budget-usage',(value.enabled?'预算已开启 · ':'预算关闭，不限制自动观察 · ')+used+(value.blocked_until?' 当前自动观察已暂停至北京时间 '+date(value.blocked_until)+'；明确 @ 和私聊不受此预算限制。':' 北京时间下次整点恢复小时计数，零点恢复日计数。'))
}
function participationControls(){
  const tier=Number($('group-response-tier').value)
  $('group-response-keywords').disabled=tier===1||tier===4
  $('group-response-probability').disabled=tier!==3
  $('group-merge-window').disabled=tier===1
  text('group-participation-note',tier===1?'处理明确 @ 和对她已送达群消息的引用。启用活跃期后，还可以跟进这个群的当前话题。':'未 @ 的消息可作为群聊上下文；触发模型后由角色判断是否接话，不保证每条发言。'+(tier===4?'全量观察会明显增加聊天额度使用；直接提及机器人QQ昵称或本群名片的消息会优先保留。':''))
}
$('group-response-tier').addEventListener('change',participationControls)
function groupName(id){return groupState.roster?.groups.find(g=>g.group_id===id)?.name||'群 '+id}
async function loadGroupConsole(reset=false){
  $('group-backend-note').hidden=!!state.overview?.capabilities?.group_chat
  $('group-content').hidden=!state.overview?.capabilities?.group_chat
  if($('group-content').hidden)return
  const data=await api('group-overview')
  groupState.budgetReady=!!data.capabilities?.observation_budget
  text('group-budget-note',groupState.budgetReady?'默认关闭。所有白名单群共用当前机器人的小时和每日批次额度；保存后生效。':'预算代码已安装，后台尚未加载；原群聊规则继续生效。')
  $('group-command-guide').hidden=!data.capabilities?.local_commands
  $('group-topic-info').hidden=!data.capabilities?.local_commands
  groupState.historySearch=!!data.capabilities?.history_search
  $('group-history-tools').hidden=!groupState.historySearch
  for(const id of ['group-history-query','group-history-status','group-history-submit','group-history-clear'])$(id).disabled=!groupState.historySearch||!groupState.selected
  $('group-media-settings').hidden=!data.capabilities?.images
  $('group-participation-settings').hidden=!data.capabilities?.natural_participation
  if(!groupState.settings||reset){
    groupState.settings=data.settings
    $('group-budget-enabled').checked=data.settings.group_observation_budget_enabled===true
    $('group-budget-hourly').value=data.settings.group_observation_hourly_limit??20
    $('group-budget-daily').value=data.settings.group_observation_daily_limit??100
    if('group_active_topic_enabled' in data.settings){$('group-active-topic-enabled').checked=data.settings.group_active_topic_enabled;$('group-active-topic-minutes').value=data.settings.group_active_topic_minutes}
    if('group_auto_web' in data.settings)$('group-auto-web').checked=data.settings.group_auto_web
    if('group_web_search' in data.settings)$('group-web-search').checked=data.settings.group_web_search
    $('group-enabled').checked=data.settings.group_enabled
    $('allowed-groups').value=data.settings.allowed_groups.join('\n')
    $('group-context').value=data.settings.group_context_turns
    $('group-interval').value=data.settings.group_reply_interval_seconds
    $('group-quote').checked=data.settings.group_quote_replies
    $('group-images').checked=data.settings.group_receive_images===true
    $('group-stickers').checked=data.settings.group_send_stickers===true
    $('group-auto-collect-stickers').checked=data.settings.group_auto_collect_stickers===true
    if(data.capabilities?.natural_participation){
      $('group-response-tier').value=data.settings.group_response_tier
      $('group-response-keywords').value=data.settings.group_response_keywords.join('\n')
      $('group-response-probability').value=data.settings.group_response_probability
      $('group-participation').value=data.settings.group_participation
      $('group-merge-window').value=data.settings.group_merge_window_seconds
      participationControls()
    }
    if(groupState.roster)renderGroups()
  }
  text('group-status',(data.settings.group_enabled?'已启用 '+data.settings.allowed_groups.length+' 个群':'群聊未开启')+' · 默认角色：'+role(data.character.character_id)+'；各群可在下方独立设置')
  budgetControls()
  $('group-active-topic-settings').hidden=!data.capabilities?.active_topics
  $('group-auto-web-settings').hidden=!data.capabilities?.auto_web
  $('group-auto-collect-settings').hidden=!data.capabilities?.sticker_learning
  $('group-web-search-settings').hidden=!data.capabilities?.web_search
  $('group-profile-card').hidden=!data.capabilities?.group_profiles
  if(data.capabilities?.group_profiles){
    const bot=state.overview?.gateway?.botId||'',signature=JSON.stringify([bot,data.settings.allowed_groups])
    if(signature!==groupState.profileTargets){
      groupState.profileTargets=signature
      const previous=$('group-profile-target').value
      $('group-profile-target').replaceChildren(...data.settings.allowed_groups.map(id=>{const option=node('option','',groupName(id)+' · '+id);option.value=id;return option}))
      if(data.settings.allowed_groups.includes(previous))$('group-profile-target').value=previous
      await loadGroupProfile()
    }else await refreshGroupActivity()
  }
  text('group-counts','已记录 '+Object.values(data.counts).reduce((a,b)=>a+b,0)+' 个批次 · 已发送 '+(data.counts.sent||0)+' 条 · 本地观察 '+(data.counts.observed||0)+' 次 · 模型选择沉默 '+(data.counts.silent||0)+' 次 · 失败或未确认 '+((data.counts.failed||0)+(data.counts.uncertain||0))+' 条')
  $('group-conversations').replaceChildren(...data.conversations.map(c=>{
    const button=node('button','conversation'+(groupState.selected&&['bot_id','group_id','character_id'].every(k=>groupState.selected[k]===c[k])?' selected':''))
    button.append(node('span','',groupName(c.group_id)),node('small','',c.group_id+' · '+role(c.character_id)+' · '+c.turns+' 条'))
    button.addEventListener('click',()=>guard(async()=>{groupState.selected=c;groupState.page=null;await loadGroupHistory();await loadGroupConsole()}));return button
  }))
  if(!data.conversations.length)$('group-conversations').append(node('p','empty','启用目标群后，符合当前触发档位的群聊记录会显示在这里。'))
}
function renderGroups(){
  const chosen=new Set(groupIds()),query=$('group-search').value.trim().toLowerCase()
  const matches=groupState.roster.groups.filter(g=>[g.group_id,g.name].some(v=>v.toLowerCase().includes(query)))
  $('group-list').replaceChildren(...matches.map(g=>{
    const label=node('label','friend-option'),check=node('input');check.type='checkbox';check.checked=chosen.has(g.group_id)
    const description=node('span');description.append(node('strong','',g.name||'未命名群'),node('small','',g.group_id))
    check.addEventListener('change',()=>{
      const ids=new Set(groupIds());if(check.checked&&ids.size>=20&&!ids.has(g.group_id)){check.checked=false;error('最多启用 20 个群');return}
      if(check.checked)ids.add(g.group_id);else ids.delete(g.group_id)
      $('allowed-groups').value=[...ids].join('\n')
    });label.append(check,description);return label
  }))
  text('group-list-note',groupState.roster.truncated?'仅显示前 2000 个群，也可手动填写群号。':matches.length?'勾选后点击“保存群聊设置”生效。':'没有匹配的群；请确认机器人已加入目标群，或清空搜索后刷新。')
}
async function loadGroupHistory(older=false){
  const selected=groupState.selected;if(!selected)return
  const request=++groupState.request,params=new URLSearchParams({bot_id:selected.bot_id,group_id:selected.group_id,character_id:selected.character_id})
  if(groupState.historySearch){params.set('q',$('group-history-query').value.trim());params.set('status',$('group-history-status').value)}
  const filter=params.toString()
  if(older&&groupState.historyFilter!==filter)older=false
  groupState.historyBusy=true;$('group-export').disabled=true;$('group-more').hidden=true
  if(older&&groupState.page?.next)params.set('before',groupState.page.next)
  let page
  try{page=await api('group-history?'+params)}finally{if(request===groupState.request)groupState.historyBusy=false}
  if(request!==groupState.request)return
  groupState.turns=older?[...groupState.turns,...page.turns]:page.turns;groupState.page=page
  groupState.historyFilter=filter;groupState.historyConversation={...selected}
  groupState.historyScope='关键词：'+(params.get('q')||'未筛选')+'；发送状态：'+(params.get('status')==='attention'?'失败或结果未确认':statuses[params.get('status')]||'全部状态')
  text('group-chat-title',groupName(selected.group_id)+' · '+role(selected.character_id))
  text('group-chat-scope','群 '+selected.group_id+' · 机器人 '+selected.bot_id+' · 仅本群、本角色已记录的消息与发言决定')
  text('group-topic-info',page.topic?.revision?'当前话题从 '+date(page.topic.started_at)+' 开始；这里只影响本群、本角色后续闲聊，完整历史和明确引用保留。':'当前为初始话题；本地指令不会进入角色闲聊上下文，完整历史保留。')
  text('group-history-summary','已加载 '+groupState.turns.length+' 条 · '+groupState.historyScope+'。仅导出这些记录；需要更多时先加载更早群记录。搜索和导出不调用模型。')
  $('group-messages').replaceChildren(...[...groupState.turns].reverse().map(turn=>{
    const card=node('article','turn'),meta=node('div','turn-meta')
    meta.append(node('span','',date(turn.created_at)),node('span',turn.state==='sent'?'status-sent':'status-attention',statuses[turn.state]||turn.state));card.append(meta)
    if(turn.restored_at)card.append(node('p','media-note','从备份补回的历史 · 不自动进入当前聊天上下文'))
    if(turn.turn_kind==='command')card.append(node('p','media-note','群本地指令 · 不调用模型，不进入闲聊上下文'))
    if(turn.messages?.length>1){
      card.append(node('p','media-note','合并 '+turn.messages.length+' 条成员消息，一次处理'))
      for(const message of turn.messages)card.append(node('div','message-label','群成员 QQ '+message.user_id+' · #'+message.message_id+(message.mentioned?' · @ 角色':'')),node('div','message user',message.text||'[仅 @ 角色]'))
    }else card.append(node('div','message-label','群成员 QQ '+turn.user_id),node('div','message user',turn.text||((turn.image_state||turn.image_key)?'[图片]':'[仅 @ 角色]')))
    if(turn.trigger_reason)card.append(node('p','media-note','触发方式：'+(groupTriggers[turn.trigger_reason]||turn.trigger_reason)))
    if(turn.state==='observed')card.append(node('p','media-note',turn.trigger_reason==='ignored_member'?'按成员名单跳过，仅保留本机记录；不进入自动观察上下文，移出名单后也不补发。':turn.trigger_reason==='superseded'?'已有更新群消息，本条没有发出；可能在模型生成前跳过，也可能已生成后取消，调用情况见处理详情。':'仅本地记录，未调用模型；符合当前群设置的消息可作为后续本群同角色的近期上下文。'))
    if(turn.state==='silent')card.append(node('p','media-note','模型已阅读并选择不插话，本次没有向 QQ 发送消息。'))
    if(turn.image_state)card.append(node('p','media-note',({ready:'已将当前图片提交给模型；聊天记录不保存原图',failed:'图片读取失败，已告知角色',disabled:'群图片识别已关闭，未下载图片'})[turn.image_state]||'图片附件'))
    if((turn.search_sources||[]).some(source=>source.reading_details||typeof source.reading_note_saved==='boolean'))appendReadingDetails(card,turn)
    if(turn.search_state)card.append(node('p','media-note',(turn.search_state.startsWith('recall_')?'本地阅读回忆：':'群资料查询：')+(({ready:'已取得 '+(turn.search_sources||[]).length+' 个来源',unavailable:'网页正文暂不可读',failed:'联网失败，未自动重试',empty:'没有取得可引用的来源',disabled:'相应查询功能未开启',invalid:'工具参数未通过校验，不代表链接已失效',recall_ready:'已找到本群可用的旧摘要，未联网',recall_empty:'未找到匹配的旧摘要，未联网',recall_invalid:'本地查询词无效，未联网',...toolQueryStates})[turn.search_state]||turn.search_state)))
    if(turn.reply_to)card.append(node('p','muted','引用群消息：'+turn.reply_to+'；仅能使用本群同角色的已记录内容。'))
    if(turn.reply)card.append(node('div','message-label',turn.turn_kind==='command'?'群本地指令':role(turn.character_id)),node('div','message assistant',turn.reply))
    if(turn.sticker_id)card.append(node('p','media-note','已选择收藏表情；发送时会再次检查开关和收藏状态'))
    if(turn.media_error)card.append(node('p','status-attention',turn.media_error))
    appendOriginalReply(card,turn)
    if(turn.state==='cancelled')card.append(node('small','media-note',turn.error==='ignored_members_changed'?'因群成员忽略名单变化已取消，不会补发；此前开始的模型请求可能已使用额度。':'因群设置变化已取消，恢复后不会补发；此前开始的模型请求可能已使用额度。'))
    if(['failed','uncertain'].includes(turn.state))card.append(node('small','status-attention',turnFailureText(turn)))
    appendTurnDetails(card,turn,'group')
    return card
  }))
  if(!groupState.turns.length)$('group-messages').append(node('p','empty','没有匹配的群聊记录'))
  $('group-more').hidden=!page.next;$('group-export').disabled=!groupState.turns.length
}
$('group-history-tools').addEventListener('submit',event=>{event.preventDefault();void guard(()=>loadGroupHistory())})
$('group-history-status').addEventListener('change',()=>guard(()=>loadGroupHistory()))
$('group-history-clear').addEventListener('click',()=>guard(async()=>{$('group-history-query').value='';$('group-history-status').value='';await loadGroupHistory()}))
$('group-export').addEventListener('click',()=>{void guard(async()=>{
  if(groupState.historyBusy||!groupState.historyConversation||!groupState.turns.length)return
  const payload={conversation:{...groupState.historyConversation},exported_at:new Date().toISOString(),scope:'当前已加载并匹配筛选的群记录；'+groupState.historyScope,turns:[...groupState.turns].reverse()}
  const format=$('group-export-format').value,{historyExport}=await import('/history_export.mjs')
  const output=historyExport(payload,format),blob=new Blob([output.body],{type:output.mime})
  const a=node('a');a.href=URL.createObjectURL(blob);a.download='Amadeus-QQ-Group-'+payload.conversation.group_id+'-'+payload.conversation.character_id+'.'+output.extension
  a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  notify('已导出此群、此角色当前加载的 '+payload.turns.length+' 条记录；没有自动读取其他历史')
})})
$('group-settings-form').addEventListener('submit',event=>{
  event.preventDefault();if(!groupState.settings||groupState.busy)return
  groupState.busy=true;$('save-group-settings').disabled=true
  void guard(async()=>{
    groupState.settings=await api('group-settings',{group_enabled:$('group-enabled').checked,allowed_groups:groupIds(),
      group_context_turns:Number($('group-context').value),group_reply_interval_seconds:Number($('group-interval').value),
      group_quote_replies:$('group-quote').checked,revision:groupState.settings.revision,
      ...('group_response_tier' in groupState.settings?{
        group_response_tier:Number($('group-response-tier').value),group_response_keywords:$('group-response-keywords').value.split('\n').map(v=>v.trim()).filter(Boolean),
        group_response_probability:Number($('group-response-probability').value),group_participation:$('group-participation').value,
        group_merge_window_seconds:Number($('group-merge-window').value)}:{}),
      ...('group_active_topic_enabled' in groupState.settings?{group_active_topic_enabled:$('group-active-topic-enabled').checked,group_active_topic_minutes:Number($('group-active-topic-minutes').value)}:{}),
      ...('group_auto_web' in groupState.settings?{group_auto_web:$('group-auto-web').checked}:{}),
      ...('group_observation_budget_enabled' in groupState.settings?{group_observation_budget_enabled:$('group-budget-enabled').checked,group_observation_hourly_limit:Number($('group-budget-hourly').value),group_observation_daily_limit:Number($('group-budget-daily').value)}:{}),
      ...('group_auto_collect_stickers' in groupState.settings?{group_auto_collect_stickers:$('group-auto-collect-stickers').checked}:{}),
      ...('group_web_search' in groupState.settings?{group_web_search:$('group-web-search').checked}:{}),
      ...('group_receive_images' in groupState.settings?{group_receive_images:$('group-images').checked,group_send_stickers:$('group-stickers').checked}:{})})
    await loadGroupConsole(true);await refreshGroupActivity();await refresh();notify('群聊设置已保存，独立于私聊开关生效')
  }).finally(()=>{groupState.busy=false;$('save-group-settings').disabled=false})
})
$('reload-group-settings').addEventListener('click',()=>guard(()=>loadGroupConsole(true)))
$('load-groups').addEventListener('click',()=>guard(async()=>{
  $('load-groups').disabled=true
  try{groupState.roster=await api('groups');$('group-roster').hidden=false;renderGroups()}
  finally{$('load-groups').disabled=false}
}))
$('group-search').addEventListener('input',()=>{if(groupState.roster)renderGroups()})
$('allowed-groups').addEventListener('input',()=>{if(groupState.roster)renderGroups()})
$('group-more').addEventListener('click',()=>guard(()=>loadGroupHistory(true)))
$('reload-group-history').addEventListener('click',()=>guard(()=>loadGroupHistory()))

function profileControls(disabled){
  $('group-active-topic-end').disabled=disabled||!groupState.profile?.active_topic?.active
  $('group-profile-ignored').disabled=disabled||!Array.isArray(groupState.profile?.ignored_members)
  for(const id of ['group-profile-role','group-profile-paused','save-group-profile'])$(id).disabled=disabled
  const timing=!!groupState.profile?.effective_settings
  for(const id of ['group-context-inherit','group-interval-inherit'])$(id).disabled=disabled||!timing
  $('group-profile-context').disabled=disabled||!timing||$('group-context-inherit').checked
  $('group-profile-interval').disabled=disabled||!timing||$('group-interval-inherit').checked
}
function showGroupProfile(value){
  groupState.profile=value
  const options=[{character_id:'',name:'跟随 Amadeus 桌面角色'},...value.characters]
  if(value.character_id&&!options.some(c=>c.character_id===value.character_id))options.push({character_id:value.character_id,name:value.character_id+'（当前不可用）'})
  $('group-profile-role').replaceChildren(...options.map(c=>{const option=node('option','',c.name);option.value=c.character_id;return option}))
  $('group-profile-role').value=value.character_id;$('group-profile-paused').checked=value.paused
  $('group-profile-ignored').value=(value.ignored_members||[]).join('\n')
  text('group-ignored-note',Array.isArray(value.ignored_members)?'已保存 '+value.ignored_members.length+' / 50 个成员。默认留空；填写后点击下方“保存此群设置”，清空并保存可取消忽略。':'名单页面已安装，当前后台尚未加载；此项不能保存，原群设置仍可使用。')
  $('group-profile-timing').hidden=!value.effective_settings
  if(value.effective_settings){
    $('group-context-inherit').checked=value.context_turns===null;$('group-interval-inherit').checked=value.reply_interval_seconds===null
    $('group-profile-context').value=value.effective_settings.group_context_turns
    $('group-profile-interval').value=value.effective_settings.group_reply_interval_seconds
    text('group-profile-timing-status','当前生效：上下文 '+value.effective_settings.group_context_turns+' 轮（'+(value.context_turns===null?'跟随默认':'此群独立')+'） · 冷却 '+value.effective_settings.group_reply_interval_seconds+' 秒（'+(value.reply_interval_seconds===null?'跟随默认':'此群独立')+'）')
  }
  text('group-profile-status',(value.paused?'此群已单独暂停':'此群未单独暂停')+' · '+(value.error||'回复角色：'+role(value.effective_character.character_id)+(value.character_id?'（独立绑定）':'（跟随桌面）')))
  renderGroupActivity(value.active_topic)
  renderObservationBudget(value.observation_budget)
  profileControls(false)
}
function renderGroupActivity(activity){
  $('group-active-topic-status').hidden=!activity
  text('group-active-topic-status',activity?.active?'当前跟进：'+activity.topic+' · 到期 '+date(activity.until):'当前没有活跃话题。结束跟进不会清除历史或长期记忆。')
  $('group-active-topic-end').hidden=!activity
  $('group-active-topic-end').disabled=!activity?.active
}
async function refreshGroupActivity(){
  const profile=groupState.profile,request=groupState.profileRequest
  if(!profile||(!profile.active_topic&&!profile.observation_budget)||groupState.profileBusy)return
  const value=await api('group-profile?'+new URLSearchParams({bot_id:profile.bot_id,group_id:profile.group_id}))
  if(request!==groupState.profileRequest||profile!==groupState.profile)return
  applyGroupActivity(profile,value)
}
function applyGroupActivity(profile,value){
  profile.observation_budget=value.observation_budget;renderObservationBudget(value.observation_budget)
  if(value.revision!==profile.revision||value.effective_character?.character_id!==profile.effective_character?.character_id){
    profile.active_topic=null;renderGroupActivity(null);$('group-active-topic-status').hidden=false
    text('group-active-topic-status','此群设置已变化，请点击“重新读取此群设置”。');return
  }
  profile.active_topic=value.active_topic;renderGroupActivity(value.active_topic)
}
async function loadGroupProfile(){
  if(groupState.profileBusy)return
  const request=++groupState.profileRequest,bot=state.overview?.gateway?.botId,group=$('group-profile-target').value
  groupState.profile=null;profileControls(true)
  renderObservationBudget(null)
  if(!bot||!group){text('group-profile-status',!bot?'请保持机器人 QQ 在线后刷新页面':'请先在上方群白名单中保存目标群');return}
  text('group-profile-status','正在读取此群的角色与暂停设置…')
  const value=await api('group-profile?'+new URLSearchParams({bot_id:bot,group_id:group}))
  if(request!==groupState.profileRequest)return
  showGroupProfile(value)
}
$('group-profile-target').addEventListener('change',()=>guard(loadGroupProfile))
$('group-active-topic-end').addEventListener('click',()=>guard(async()=>{
  const profile=groupState.profile,activity=profile?.active_topic
  if(groupState.profileBusy||!activity?.active)return
  groupState.profileBusy=true;profileControls(true);$('group-profile-target').disabled=true;$('group-active-topic-end').disabled=true
  try{const result=await api('group-active-topic',{bot_id:profile.bot_id,group_id:profile.group_id,character_id:activity.character_id,version:activity.version});if(profile===groupState.profile)applyGroupActivity(profile,result);notify('已结束本群此角色的话题跟进，历史和记忆保留')}
  finally{groupState.profileBusy=false;$('group-profile-target').disabled=false;profileControls(!groupState.profile)}
}))
$('reload-group-profile').addEventListener('click',()=>guard(loadGroupProfile))
for(const id of ['group-context-inherit','group-interval-inherit'])$(id).addEventListener('change',()=>profileControls(groupState.profileBusy||!groupState.profile))
$('group-profile-form').addEventListener('submit',event=>{
  event.preventDefault();if(!groupState.profile||groupState.profileBusy)return
  if(groupState.profile.bot_id!==state.overview?.gateway?.botId){error('QQ 账号已变化，请刷新页面后重新读取此群设置');return}
  const ignored=$('group-profile-ignored').value.split(/[\s,，;；]+/).filter(Boolean)
  if(Array.isArray(groupState.profile.ignored_members)&&(ignored.length>50||new Set(ignored).size!==ignored.length||ignored.some(uid=>!(/^[1-9][0-9]{4,11}$/).test(uid)||uid===groupState.profile.bot_id))){error('忽略名单最多50个不同的QQ号（5～12位），不能填写机器人自己');return}
  const current=groupState.profile,value={bot_id:current.bot_id,group_id:current.group_id,revision:current.revision,
    character_id:$('group-profile-role').value,paused:$('group-profile-paused').checked,
    ...(Array.isArray(current.ignored_members)?{ignored_members:ignored}:{}),
    ...(current.effective_settings?{context_turns:$('group-context-inherit').checked?null:Number($('group-profile-context').value),reply_interval_seconds:$('group-interval-inherit').checked?null:Number($('group-profile-interval').value)}:{})}
  groupState.profileBusy=true;profileControls(true);$('group-profile-target').disabled=true
  void guard(async()=>{const result=await api('group-profile',value);showGroupProfile(result);notify('此群设置已保存，其他群和私聊不受影响')}).finally(()=>{
    groupState.profileBusy=false;$('group-profile-target').disabled=false;profileControls(!groupState.profile)
  })
})
