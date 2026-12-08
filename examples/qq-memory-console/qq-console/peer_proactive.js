"use strict"
const peerProactiveState={scope:'',data:null,busy:false,request:0,dirty:false,formRevision:0,watchPreview:null,watchAction:null}
const peerProactiveView=node('section','view');peerProactiveView.id='view-peer-proactive';peerProactiveView.hidden=true
peerProactiveView.innerHTML=`<article class="card"><h2>主动私聊陪伴</h2><p>角色可以在你们聊过一段时间后，找合适的机会轻轻问候或接着聊。普通陪伴参考此好友、此角色最近7天的有效交流；也可以选择分享自己新读到的有趣内容，没有合适话题时保持沉默。</p><label>管理哪位好友<select id="peer-proactive-scope"></select></label><p id="peer-proactive-role" class="muted"></p><form id="peer-proactive-form"><fieldset id="peer-proactive-controls" disabled><legend>此好友与角色的联系偏好</legend><label class="toggle"><input id="peer-proactive-enabled" type="checkbox">允许角色主动发起私聊（默认关闭）</label><label class="toggle"><input id="peer-proactive-reading" type="checkbox">分享新读到的好内容（只用公共兴趣日记，默认关闭）</label><label class="toggle"><input id="peer-proactive-opinion" type="checkbox" disabled>分享新材料带来的观点变化（默认关闭）</label><label class="toggle"><input id="peer-proactive-project" type="checkbox" disabled>分享她自己的项目结论（默认关闭，只发到这个私聊）</label><div class="option-grid"><label>至少空闲多久（分钟）<input id="peer-proactive-idle" type="number" min="30" max="1440" step="1" value="180" required></label><label>每天合计最多尝试几次<input id="peer-proactive-limit" type="number" min="1" max="3" step="1" value="1" required></label><label>允许联系开始时间<input id="peer-proactive-start" type="time" value="10:00" required></label><label>允许联系结束时间<input id="peer-proactive-end" type="time" value="21:00" required></label></div><p class="muted">使用北京时间UTC+08:00，支持跨午夜；原每日免打扰仍优先。默认空闲3小时、每天最多尝试1次、10:00～21:00。开启不恢复已暂停的自动回复，不更改白名单或好友暂停。</p><div class="binding-actions"><button id="peer-proactive-save" class="primary" type="submit">保存联系偏好</button><button id="peer-proactive-reload" class="secondary" type="button">重新读取</button></div></fieldset></form><p id="peer-proactive-status" role="status"></p><p class="muted">普通陪伴每段新的有效交流最多尝试一次；开启读物分享后，最近48小时新取得的公开文章、视频资料或搜索片段也可独立带来一次机会；只有简介时会说明，不能冒充看完，同一来源每位好友只尝试一次，角色仍可选择不发。观点变化分享使用最近48小时内有新公开材料支持的修订，同一版本每位好友尝试一次。所有主动联系共用空闲时间、联系时段和每日上限。“新话题”也会停止使用旧话题。这里只发送简短中文文字；读物分享自然附原链接，不附技术回执、引用、表情或语音，分享阶段不另行联网。暂停订阅或兴趣会暂停对应读物分享。关闭兴趣学习会停止全部读物分享。可以在 QQ 私聊直接说「今天先别主动找我」来临时暂停，或者说「先别主动给我发消息了」来关闭主动联系。自动回复暂停或免打扰时，可在面板关闭。</p></article>
<article class="card"><h2>条件与额度</h2><p id="peer-proactive-reason" role="status"></p><details id="peer-proactive-pause" hidden><summary>暂停到指定时间</summary><form id="peer-proactive-pause-form" class="binding-actions"><label>截止时间（北京时间） <input id="peer-proactive-pause-until" type="datetime-local" required></label><button id="peer-proactive-pause-save" class="secondary" type="submit">保存暂停时间</button></form></details><button id="peer-proactive-resume" class="secondary" type="button" hidden>结束本次暂停</button><p id="peer-proactive-budget" class="muted"></p><p class="muted">空闲检查复用现有后台，每分钟最多获得一次检查机会；QQ正在回复、排队、桌面聊天、语音播放或Work忙碌时等待，不能保证准点。电脑、Amadeus、机器人QQ和聊天连接需要正常运行；离线期间不积压待发消息，恢复后按当前条件判断。</p><p class="muted">本地检查和打开此页面不调用模型。真正符合条件后，用一次正常聊天生成判断是否联系并生成内容；即使沉默、失败或取消，也消耗这次尝试，不自动重试。每日上限按尝试计，不是精确Token计费；关闭再开启、重启都不清零。已提交到QQ的消息无法通过关闭开关撤回。</p><p class="muted">引用、附件、指令、未确认或失败回复、恢复的归档和7天前的内容不作为主动依据。不会猜测你现在在做什么，过去说过的计划也不代表已经完成。</p></article>
<article id="reading-watch-card" class="card" hidden><h2>跟进进度</h2><p class="muted">在 QQ 里说「这件事有后续再告诉我」后，可以在这里查看。试查会实际查询公开来源，有合适资料时生成一条预览，仅在此处显示。</p><p id="reading-watch-status" role="status"></p><div id="reading-watch-list" class="memory-list"></div></article>
<article id="peer-questions-card" class="card" hidden><h2>她问过的问题</h2><div id="peer-questions-history" class="memory-list"></div></article>
<article class="card"><h2>最近的主动联系记录</h2><p class="muted">仅当前好友与角色，最近20次。这里只记录真实状态，“已生成”不等于已经发送。确认送达的主动消息会进入后续近期聊天上下文，也支持你在QQ中引用它继续聊。</p><div id="peer-proactive-history" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(peerProactiveView,document.querySelector('main>footer'))
function peerProactiveTarget(){const [bot_id,user_id]=peerProactiveState.scope.split(':');return {bot_id,user_id}}
function peerProactiveControls(){
 const disabled=peerProactiveState.busy||!peerProactiveState.data||state.overview?.capabilities?.peer_proactive!==true
 $('peer-proactive-controls').disabled=disabled;$('peer-proactive-scope').disabled=peerProactiveState.busy
 $('peer-proactive-opinion').disabled=typeof peerProactiveState.data?.share_opinion_changes!=='boolean'
 $('peer-proactive-project').disabled=typeof peerProactiveState.data?.share_project_results!=='boolean'
 const resume=$('peer-proactive-resume')
 resume.hidden=peerProactiveState.data?.can_resume_pause!==true
 resume.disabled=disabled
 const pause=$('peer-proactive-pause')
 pause.hidden=peerProactiveState.data?.can_schedule_pause!==true
 if(pause.hidden)pause.open=false
 $('peer-proactive-pause-until').disabled=disabled
 $('peer-proactive-pause-save').disabled=disabled
}
function resetPeerPauseDraft(){
 $('peer-proactive-pause').open=false
 $('peer-proactive-pause-until').value=''
}
const watchProgressLabels={
 ready:'等待后台空闲检查',waiting_idle:'等待空闲时长',waiting_schedule:'等待下一次检查',waiting_ack:'等待 QQ 确认回复',
 checking:'正在检查',generated:'已找到进展，等待投递',sending:'正在投递',sent:'已确认送达',uncertain:'送达结果未确认',
 cancelled:'已停止',expired:'已结束',paused:'当前会话已暂停或不可用',search_disabled:'联网搜索已关闭',
 reading_disabled:'网页阅读已关闭',proactive_disabled:'主动私聊已关闭',temporarily_paused:'主动私聊临时暂停',quiet:'免打扰时段',
 outside_window:'等待允许联系的时段',daily_budget:'等待主动私聊额度'
}
const watchResultLabels={
 found:'找到可确认的新进展',no_new:'没找到更新的公开线索',no_confirmed:'找到资料，暂未确认有新进展',
 unreadable:'找到线索，原文暂时读不到',general_disabled:'找到站外线索，通用网页阅读已关闭',
 author_unverified:'未核对到指定作者署名与可引用的正文',
 search_failed:'本次查询失败',draft_failed:'这次没能形成可核实的回复',timeout:'本次检查超时',
 interrupted:'状态已变化，本次检查中断',model_busy:'已查到资料，聊天模型当前正忙'
}
function watchSource(url,label){
 const link=node('a','',label)
 if(typeof url==='string'&&url.startsWith('https://')){
   link.href=url;link.target='_blank';link.rel='noopener noreferrer'
 }
 return link
}
function renderReadingWatches(){
 const data=peerProactiveState.data, list=$('reading-watch-list')
 $('reading-watch-card').hidden=data?.reading_watch_progress!==true
 if(data?.reading_watch_progress!==true){list.replaceChildren();return}
 const preview=peerProactiveState.watchPreview, action=peerProactiveState.watchAction
 list.replaceChildren()
 for(const item of data.reading_watches){
   const box=node('article','memory-entry')
   const condition=item.source_author?'等'+item.source_author+'的原话':item.milestone
   box.append(node('strong','',item.topic+(condition?' · '+condition:'')))
   const facts=[watchProgressLabels[item.state]||'等待更新']
   if(item.stoppable&&item.ongoing){
     facts.push('持续跟进')
     if(item.end_event)facts.push('跟到'+item.end_event)
     if(item.ends_at)facts.push('截止 '+date(item.ends_at))
   }else if(item.stoppable){
     facts.push('剩余 '+item.remaining+' 次检查')
   }
   if(item.close_after_send==='event_reached'&&['sent','uncertain'].includes(item.state))facts.push('已达到结束条件')
   if(item.close_after_send==='stopped'&&['sending','sent','uncertain'].includes(item.state))facts.push('后续已停止')
   if(item.state==='waiting_schedule')facts.push('下次最早 '+date(item.next_at))
   box.append(node('p','muted',facts.join(' · ')))
   if(item.last_checked_at)box.append(node('p','muted','上次检查 '+date(item.last_checked_at)
     +(watchResultLabels[item.last_result]?' · '+watchResultLabels[item.last_result]:'')))
   if(item.state==='sent'){
     if(item.sent_at)box.append(node('p','muted','送达时间 '+date(item.sent_at)))
     if(item.source_url)box.append(watchSource(item.source_url,'查看当时分享的原文'))
   }
   if(item.previewable||item.stoppable){
     const controls=node('div','binding-actions')
     const add=(operation,label)=>{
       const button=node('button','secondary',action?.id===item.id&&action.operation===operation
         ? (operation==='watch_preview'?'正在试查…':'正在停止…') : label)
       button.type='button';button.disabled=peerProactiveState.busy
       button.addEventListener('click',()=>void manageReadingWatch(item.id,operation))
       controls.append(button)
     }
     if(item.previewable)add('watch_preview','试查一次')
     if(item.stoppable)add('watch_stop','停止跟进')
     box.append(controls)
   }
   if(preview?.id===item.id){
     const result=node('div','')
     result.append(node('strong','','试查预览 · '+(watchResultLabels[preview.state]||watchProgressLabels[preview.state]||'已完成')))
     if(preview.draft)result.append(node('p','',preview.draft))
     if(preview.sources.length){
       const sources=node('ul','')
       for(const source of preview.sources){
         const line=node('li','')
         line.append(watchSource(source.url,source.title))
         const status=source.url===preview.source_url?'将附在消息中'
           : {readable:'已读到内容',unreadable:'原文暂不可读',general_disabled:'站外阅读已关闭',
               already_known:'和之前是同一个来源',author_unverified:'署名未核对'}[source.state]
         if(status)line.append(node('span','muted',' · '+status))
         sources.append(line)
       }
       result.append(sources)
     }
     box.append(result)
   }
   list.append(box)
 }
 if(!data.reading_watches.length)list.append(node('p','empty','还没有跟进记录。'))
}
async function manageReadingWatch(id,operation){
 const data=peerProactiveState.data
 if(peerProactiveState.busy||!data)return
 const target=peerProactiveTarget(), activeScope=peerProactiveState.scope, request=++peerProactiveState.request
 let completed=false
 peerProactiveState.busy=true
 peerProactiveState.watchAction={id,operation}
 peerProactiveState.watchPreview=null
 text('reading-watch-status',operation==='watch_preview'?'正在查看公开来源…':'')
 peerProactiveControls()
 renderReadingWatches()
 try{
   await guard(async()=>{
     const result=await api('peer-proactive',{...target,character_id:data.character_id,id,operation})
     if(request!==peerProactiveState.request||activeScope!==peerProactiveState.scope)return
     completed=true
     if(operation==='watch_preview'){
       peerProactiveState.watchPreview=result
       text('reading-watch-status','试查已结束。')
     }else{
       peerProactiveState.data=result
       text('reading-watch-status','这条跟进已停止。')
     }
   })
 }finally{
   peerProactiveState.busy=false
   peerProactiveState.watchAction=null
   if(!completed)text('reading-watch-status','')
   renderPeerProactive()
 }
}
function renderPeerQuestions(data){
 const items=data?.question_history??[]
 const outcomes={answer:'已回答',tentative:'暂时的回答',decline:'先跳过了',unanswered:'还没记下回答'}
 $('peer-questions-card').hidden=!items.length
 $('peer-questions-history').replaceChildren(...items.map(item=>{
  const box=node('article','memory-entry')
  const kind=item.kind==='chat'?'聊天时问的':'主动联系时问的'
  box.append(node('p','muted',date(item.sent_at)+' · '+kind+' · '+outcomes[item.outcome]),
   node('strong','',item.your_words_when_asking||item.question))
  if(item.their_words)box.append(node('blockquote','quoted-message',item.their_words))
  return box
 }))
}
function renderPeerProactive(){
 const data=peerProactiveState.data;if(!data)return
 if(!peerProactiveState.dirty){$('peer-proactive-enabled').checked=data.enabled;$('peer-proactive-reading').checked=data.share_reading===true;$('peer-proactive-opinion').checked=data.share_opinion_changes===true;$('peer-proactive-project').checked=data.share_project_results===true;$('peer-proactive-idle').value=String(data.idle_minutes);$('peer-proactive-limit').value=String(data.daily_limit);$('peer-proactive-start').value=data.start;$('peer-proactive-end').value=data.end;peerProactiveState.formRevision=data.revision}
 text('peer-proactive-role',(data.character_name||role(data.character_id))+' · 此好友独立保存')
 const status=data.reason==='temporarily_paused'?'主动私聊已临时暂停':data.enabled?'允许主动私聊':'尚未开启'
 text('peer-proactive-status',status+(peerProactiveState.dirty?' · 有未保存修改，自动刷新会保留你的选择。':''))
 const reasons={disabled:'此好友与角色尚未开启主动联系。',paused:'自动回复、白名单、好友暂停或每日免打扰暂时阻止联系。',role_changed:'此会话角色已变化，请重新读取。',outside_window:'当前不在你允许联系的北京时间段。',no_recent_conversation:'当前没有合适的新交流依据；请先进行一次正常纯文字聊天。',waiting_idle:(data.unanswered?'前面的主动消息还没有接话，联系间隔已放缓。':'正在等待空闲时间。')+'最早约 '+date(data.idle_until)+'。',pending:'已有一次主动联系正在处理或等待投递。',waiting_new_message:'这段交流已经尝试过主动联系，等待新交流或新的可分享内容，不继续追发。',reading_changed:'资料、观点或相关设置发生变化，本次分享已取消。',daily_budget:'今天的尝试次数已用完；已有机会不补发。',eligible:'本地条件已满足，等待QQ与桌面空闲检查；角色仍可选择保持沉默。'}
 const candidates=data.share_candidates??[data.opinion_candidate,data.reading_candidate].filter(Boolean)
 const reason=data.reason==='temporarily_paused'
  ?'暂停到 '+new Date(data.pause_until*1000).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})+'（北京时间），到期后按原设置判断是否联系。'
  :reasons[data.reason]
 text('peer-proactive-reason',(reason||'请重新读取当前条件。')+(candidates.length?' · '+candidates.length+' 条待判断：'+candidates.map(item=>item.title).join('、'):''))
 text('peer-proactive-budget','今天已尝试 '+data.used_today+' / '+data.daily_limit+' 次 · 剩余 '+Math.max(0,data.daily_limit-data.used_today)+' 次（北京时间零点进入新一天）')
 const names={generating:'正在判断与生成',generated:'已生成，尚未发送',sending:'已认领，正在投递',sent:'已确认送达',silent:'角色选择保持沉默',failed:'本次失败，不重试',cancelled:'条件已变化，取消发送',uncertain:'结果未确认，不重发',interrupted:'本次中断，不重试'}
 $('peer-proactive-history').replaceChildren(...data.entries.map(entry=>{const box=node('article','memory-entry');const kind={opinion_change:'观点变化',reading_share:'读物分享',share_review:'分享候选',project_result:'自己的项目结论',experience_reflection:'相处中的新想法'}[entry.kind];box.append(node('strong','',date(entry.started_at)+' · '+(kind?kind+' · ':'')+(names[entry.state]||entry.state)));if(entry.candidate_count>1)box.append(node('p','muted','比较了 '+entry.candidate_count+' 条候选'));if(entry.source_title)box.append(node('p','muted','来源：'+entry.source_title));if(entry.reply)box.append(node('p','',entry.reply));if(entry.state==='sent')box.append(node('p','muted','送达时间 '+date(entry.sent_at)+' · QQ消息 #'+entry.receipt));return box}))
 if(!data.entries.length)$('peer-proactive-history').append(node('p','empty','尚无主动联系记录。这里不会为了展示效果自动生成或发送测试消息。'))
 renderPeerQuestions(data)
 renderReadingWatches()
 peerProactiveControls()
}
async function loadPeerProactiveScope(poll=false){
 if(peerProactiveState.busy||(poll&&(!peerProactiveState.scope||!peerProactiveState.data)))return
 const request=++peerProactiveState.request,target=peerProactiveTarget()
 if(!poll){peerProactiveState.data=null;peerProactiveState.watchPreview=null;peerProactiveState.dirty=false;peerProactiveState.busy=true;resetPeerPauseDraft();peerProactiveControls();$('peer-proactive-history').replaceChildren();text('reading-watch-status','');renderReadingWatches();renderPeerQuestions(null)}
 try{const data=await api('peer-proactive?'+new URLSearchParams(target));if(request===peerProactiveState.request){if(peerProactiveState.data&&peerProactiveState.data.character_id!==data.character_id){peerProactiveState.dirty=false;peerProactiveState.watchPreview=null;resetPeerPauseDraft();text('reading-watch-status','');notify('好友当前角色已变化，旧角色的未保存偏好未应用')}peerProactiveState.data=data;renderPeerProactive()}}
 finally{if(!poll&&request===peerProactiveState.request){peerProactiveState.busy=false;peerProactiveControls()}}
}
async function loadPeerProactive(){
 if(peerProactiveState.busy)return
 if(state.overview?.capabilities?.peer_proactive!==true){text('peer-proactive-status','后台尚未加载主动私聊，新版加载后刷新控制台即可。');peerProactiveControls();return}
 const data=await api('conversations'),seen=new Set(),options=[]
 for(const row of data.conversations){const key=row.bot_id+':'+row.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+row.user_id,key))}}
 $('peer-proactive-scope').replaceChildren(...options);if(!seen.has(peerProactiveState.scope))peerProactiveState.scope=options[0]?.value||'';$('peer-proactive-scope').value=peerProactiveState.scope
 if(!peerProactiveState.scope){text('peer-proactive-status','请先与机器人进行一次正常私聊。');peerProactiveControls();return}
 await loadPeerProactiveScope()
}
async function savePeerProactive(){
 if(peerProactiveState.busy||!peerProactiveState.data)return
 const request=++peerProactiveState.request,target=peerProactiveTarget(),character_id=peerProactiveState.data.character_id
 const fields={revision:peerProactiveState.formRevision,enabled:$('peer-proactive-enabled').checked,share_reading:$('peer-proactive-reading').checked,idle_minutes:Number($('peer-proactive-idle').value),daily_limit:Number($('peer-proactive-limit').value),start:$('peer-proactive-start').value,end:$('peer-proactive-end').value}
 if(typeof peerProactiveState.data.share_opinion_changes==='boolean')fields.share_opinion_changes=$('peer-proactive-opinion').checked
 if(typeof peerProactiveState.data.share_project_results==='boolean')fields.share_project_results=$('peer-proactive-project').checked
 peerProactiveState.busy=true;peerProactiveControls()
 try{await guard(async()=>{const data=await api('peer-proactive',{...target,character_id,...fields});if(request!==peerProactiveState.request)return;peerProactiveState.data=data;peerProactiveState.dirty=false;renderPeerProactive();notify('此好友与角色的联系偏好已保存，不会立即发送测试消息')})}
 finally{peerProactiveState.busy=false;peerProactiveControls()}
}
async function changePeerPause(operation,fields={}){
 const data=peerProactiveState.data
 const scheduling=operation==='pause_until'
 const available=scheduling?data?.can_schedule_pause:data?.can_resume_pause
 if(peerProactiveState.busy||available!==true)return
 const request=++peerProactiveState.request
 const target=peerProactiveTarget()
 peerProactiveState.busy=true
 peerProactiveControls()
 try{
   await guard(async()=>{
     const result=await api('peer-proactive',{...target,character_id:data.character_id,
       operation,revision:data.revision,...fields})
     if(request!==peerProactiveState.request)return
     if(peerProactiveState.dirty&&peerProactiveState.formRevision===data.revision){
       peerProactiveState.formRevision=result.revision
     }
     peerProactiveState.data=result
     resetPeerPauseDraft()
     renderPeerProactive()
     notify(scheduling?'已保存暂停时间。':'已结束临时暂停，接下来按原设置联系。')
   })
 }finally{
   peerProactiveState.busy=false
   peerProactiveControls()
 }
}
for(const id of ['enabled','reading','opinion','project','idle','limit','start','end'])for(const event of ['input','change'])$('peer-proactive-'+id).addEventListener(event,()=>{peerProactiveState.dirty=true})
$('peer-proactive-form').addEventListener('submit',event=>{event.preventDefault();void savePeerProactive()})
$('peer-proactive-scope').addEventListener('change',()=>{peerProactiveState.scope=$('peer-proactive-scope').value;void guard(()=>loadPeerProactiveScope())})
$('peer-proactive-reload').addEventListener('click',()=>void guard(()=>loadPeerProactiveScope()))
$('peer-proactive-resume').addEventListener('click',()=>void changePeerPause('resume_pause'))
$('peer-proactive-pause-form').addEventListener('submit',event=>{
 event.preventDefault()
 const until=$('peer-proactive-pause-until').value
 if(until)void changePeerPause('pause_until',{until})
})
