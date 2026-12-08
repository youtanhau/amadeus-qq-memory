"use strict"
const episodeState={scope:'',data:null,busy:false,request:0,result:null}
const episodeView=node('section','view');episodeView.id='view-episodes';episodeView.hidden=true
episodeView.innerHTML=`<article class="card"><h2>长期情景记忆</h2><p>按意思找回以前聊过的具体事情，附原消息编号和时间。只从当前好友或当前群、当前角色已确认送达的纯文字对话检索，不读取桌面聊天或其他会话。</p><label>回忆哪个会话<select id="episode-scope"></select></label><p id="episode-role" class="muted"></p><fieldset id="episode-controls" disabled><legend>此会话的情景回忆</legend><label class="toggle"><input type="checkbox" id="episode-enabled">允许角色按话题回忆过去的对话（默认关闭）</label><label class="toggle"><input type="checkbox" id="episode-automatic">日常聊天自动联想相关旧事</label><label class="toggle"><input type="checkbox" id="episode-capture">同次回复整理有原话依据的经历摘要</label><label class="toggle" id="episode-reflect-label" hidden><input type="checkbox" id="episode-reflect">让她从这个私聊的经历中反思自己的相处方式</label><button type="button" class="primary" id="episode-save">保存开关</button><button type="button" class="secondary" id="episode-reload">重新读取</button></fieldset><p id="episode-status" role="status"></p><p id="episode-association-status" class="muted" role="status"></p><p class="muted">日常自动联想只查本地已建立索引，最多带入2条相关旧事；本地模型未热身、正在忙或检索超时则跳过，不阻塞正常回复。经历摘要由正常回复同次提出，QQ确认送达才保存，不另开总结模型。两项均需上方总开关开启，按会话与角色独立。手动要求深入回忆时，原检索工具仍可能多生成一次最终回答。群里仅在原生@的单条纯文字提问时可用。开启后包含本会话早期话题；“新话题”只重置短期上下文。</p></article>
<article class="card"><h2>本地检索预览</h2><p class="muted">预览只运行已安装的CPU向量模型，不调用ChatGPT、不联网、不发QQ。首次建立索引可能较慢，每次最多补建128条；只检索已建立的部分，下面显示覆盖进度。向量是可重建缓存，原记录及排除设置保存在本机。</p><form id="episode-search"><label>回忆话题<input id="episode-query" maxlength="100" required placeholder="例如：那次我和室友闹矛盾，你怎么安慰我的"></label><div class="binding-actions"><button type="submit" class="primary" id="episode-search-button">按意思检索</button><button type="button" class="secondary" id="episode-index">建立／继续索引</button></div></form><p id="episode-result-status" role="status"></p><div id="episode-results" class="memory-list"></div></article>
<article class="card"><h2>最近可回忆的对话</h2><p class="muted">“不再回忆”只从此会话的情景检索排除，不删除聊天，也不修改个人记忆笔记。失败、未确认、恢复的归档、引用和附件不作为情景来源；找不到结果时角色不应编造经历。</p><div id="episode-recent" class="memory-list"></div><details><summary>已排除的记录（最近50条）</summary><div id="episode-excluded" class="memory-list"></div></details></article>`
document.querySelector('main').insertBefore(episodeView,document.querySelector('main>footer'))
const sharedProjects=node('details','card');sharedProjects.hidden=true
sharedProjects.innerHTML=`<summary>共同项目</summary>
<p class="muted">在 QQ 私聊里，你们可以一起开个项目，继续补内容或修改决定。</p>
<label>项目<select id="shared-project-selection" disabled></select></label>
<button type="button" class="secondary" id="shared-project-refresh">重新读取项目</button>
<p id="shared-project-status" role="status"></p><div id="shared-project-content" class="memory-list"></div>`
episodeView.append(sharedProjects)
let sharedProjectRequest=0,initialSharedVersion=null

function clearSharedProjects(){
 ++sharedProjectRequest;initialSharedVersion=null
 $('shared-project-content').replaceChildren()
 $('shared-project-selection').replaceChildren()
 $('shared-project-selection').disabled=true
 text('shared-project-status','')
}
function sharedProjectText(project){
 const items=project.entries.map(entry=>entry.text+(entry.source?.url?'\n'+entry.source.url:''))
 return [project.title,...items].join('\n\n')+'\n'
}
function downloadSharedProject(project){
 const blob=new Blob([sharedProjectText(project)],{type:'text/plain;charset=utf-8'})
 const link=node('a')
 link.href=URL.createObjectURL(blob)
 const title=(project.title||'共同项目').slice(0,50).replace(/[\\/:*?"<>|\x00-\x1f]/g,'_')
 link.download='Amadeus-'+title+'.txt'
 link.click()
 setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}
async function loadSharedProjects(projectId='',list=true,version=''){
 if(sharedProjects.hidden||!sharedProjects.open||!episodeState.data)return
 const request=++sharedProjectRequest,target=episodeTarget(),character=episodeState.data.character_id
 const selection=$('shared-project-selection')
 const isCurrent=()=>request===sharedProjectRequest&&character===episodeState.data?.character_id
 $('shared-project-content').replaceChildren()
 text('shared-project-status','正在读取…')
 try{
  if(list){
   selection.disabled=true
   const data=await api('shared-projects?'+new URLSearchParams(target.fields))
   if(!isCurrent())return
   if(data.character_id!==character){text('shared-project-status','角色已切换，请重新读取会话。');return}
   selection.replaceChildren(...data.projects.map(project=>new Option(project.title,project.id)))
   selection.disabled=!data.projects.length
   if(!data.enabled||!data.projects.length){
    text('shared-project-status',data.enabled?'你们还没有共同项目。':'在上面开启情景回忆、自动联想和经历摘要后，就能在私聊里一起开个项目。')
    return
   }
   selection.value=data.projects.some(project=>project.id===projectId)?projectId:data.projects[0].id
   projectId=selection.value
  }
  const data=await api('shared-projects?'+new URLSearchParams({...target.fields,project_id:projectId,...(version?{version}:{})}))
  if(!isCurrent())return
  if(data.character_id!==character){text('shared-project-status','角色已切换，请重新读取会话。');return}
  const project=data.project
  const status={active:'在做',paused:'先放一放',finished:'已完成'}
  const authors={user:'你',character:episodeState.data.character_name||'角色',joint:'共同决定'}
  text('shared-project-status',(project.is_current===false?'历史版本 · '+(project.title||'')+' · ':'')+status[project.status]+' · '+date(project.updated_at))
  if(project.is_current===false){
   const latest=node('button','secondary','回到最新版');latest.type='button'
   latest.addEventListener('click',()=>void loadSharedProjects(projectId,false))
   $('shared-project-content').append(latest)
  }
  if(project.next_step){
   const plan=node('article','memory-entry')
   plan.append(node('strong','','约好的下一步'),node('blockquote','quoted-message',project.next_step.text))
   $('shared-project-content').append(plan)
  }
  if(!project.entries.length)$('shared-project-content').append(node('p','empty','这个项目还没有内容。'))
  for(const entry of project.entries){
   const card=node('article','memory-entry')
   card.append(node('strong','',authors[entry.by]||'共同项目'),node('p','muted',date(entry.at)),
    node('blockquote','quoted-message',entry.text))
   if(/^https?:\/\//.test(entry.source?.url||'')){
    const link=node('a','',entry.source.title||'打开资料')
    link.href=entry.source.url;link.target='_blank';link.rel='noreferrer'
    card.append(link)
   }
   $('shared-project-content').append(card)
  }
  const exportVersion=node('button','secondary','下载这一版');exportVersion.type='button'
  exportVersion.addEventListener('click',()=>downloadSharedProject(project))
  $('shared-project-content').append(exportVersion)
  if(project.changes?.length){
   const history=node('details','memory-entry')
   history.append(node('summary','','变更记录'))
   const labels={start:'开始',add:'加入条目',cite:'加入资料',decide:'定下决定',plan:'约好下一步',clear_plan:'结束这一步',replace:'修改',rename:'改名',
    remove:'划掉条目',pause:'先放一放',resume:'继续做',finish:'完成',undo:'撤回上次改动'}
   for(const change of [...project.changes].reverse()){
    const event=node('article','memory-entry')
    event.append(node('strong','',labels[change.operation]+(change.undone?'（已撤回）':'')+' · '+date(change.at)))
    if(change.before)event.append(node('p','','原条目 · '+change.before))
    if(change.after)event.append(node('p','',(change.before?'改为 · ':'内容 · ')+change.after))
    event.append(node('blockquote','quoted-message','你 · '+change.user_words),
     node('blockquote','quoted-message',(episodeState.data.character_name||'角色')+' · '+change.your_reply))
    if(change.version&&change.version!==project.version){
     const openVersion=node('button','secondary','看这一版');openVersion.type='button'
     openVersion.addEventListener('click',()=>void loadSharedProjects(projectId,false,change.version))
     event.append(openVersion)
    }
    history.append(event)
   }
   $('shared-project-content').append(history)
  }
  const historyByDate=node('button','secondary','按日期回看这个项目');historyByDate.type='button'
  historyByDate.addEventListener('click',()=>{
   momentsProject=projectId
   if(sharedMoments.open)void loadMoments()
   else sharedMoments.open=true
  })
  $('shared-project-content').append(historyByDate)
 }catch(error){
  if(isCurrent())text('shared-project-status',error.message||'读取项目失败')
 }
}
sharedProjects.addEventListener('toggle',()=>{
 if(!sharedProjects.open)return
 const initial=initialSharedVersion;initialSharedVersion=null
 void loadSharedProjects(initial?.projectId,true,initial?.version)
})
$('shared-project-selection').addEventListener('change',()=>void loadSharedProjects($('shared-project-selection').value,false))
$('shared-project-refresh').addEventListener('click',()=>void loadSharedProjects($('shared-project-selection').value))

const sharedMoments=node('details','card');sharedMoments.hidden=true
sharedMoments.innerHTML=`<summary>共同经历</summary>
<form id="moments-filter"><div class="option-grid">
<label>从 <input type="date" id="moments-first"></label><label>到 <input type="date" id="moments-last"></label>
</div><button type="submit" class="secondary">按日期查看</button>
<button type="button" class="secondary" id="moments-all">查看全部日期</button></form>
<p id="moments-project" class="muted"></p><button type="button" class="secondary" id="moments-all-projects" hidden>回到全部共同经历</button>
<p id="moments-status" role="status"></p><div id="moments-list" class="memory-list"></div>
<button type="button" class="secondary" id="moments-more" hidden>看更早的经历</button>
<button type="button" class="secondary" id="moments-refresh">重新读取</button>`
episodeView.append(sharedMoments)
let momentsRequest=0,momentsBefore=null,momentsPeriod='',momentsProject=''
function clearMoments(){
 ++momentsRequest;momentsBefore=null;momentsPeriod=''
 $('moments-list').replaceChildren();$('moments-more').hidden=true
 text('moments-status','');text('moments-project','');$('moments-all-projects').hidden=!momentsProject
}
function datePeriod(first,last){
 if(Boolean(first)!==Boolean(last)||(first&&first>last))return null
 return first?first+'..'+last:''
}
async function loadMoments(before=null){
 if(sharedMoments.hidden||!sharedMoments.open||!episodeState.data)return
 if(!before)clearMoments()
 const first=$('moments-first').value,last=$('moments-last').value
 const period=before?momentsPeriod:datePeriod(first,last)
 if(period===null){
  text('moments-status','请填写有效的开始和结束日期。');return
 }
 const request=++momentsRequest,character=episodeState.data.character_id,{fields}=episodeTarget()
 $('moments-more').disabled=true
 text('moments-status','正在读取…')
 try{
  const data=await api('episode-moments?'+new URLSearchParams({...fields,...(before?{before}:{}),...(period?{period}:{}),
   ...(momentsProject?{project_id:momentsProject}:{})}))
  if(request!==momentsRequest)return
  if(data.character_id!==character){text('moments-status','角色已切换，请重新读取会话。');return}
  text('moments-project',data.project_title?'只看「'+data.project_title+'」':'')
  text('moments-status',!data.enabled?'在上面开启情景回忆和经历摘要后，可以在这里回看共同经历。':
   data.items.length?'':period?'这段时间没有已确认的共同经历。':'还没有确认过的共同经历。')
  for(const moment of data.items){
   const item=node('article','memory-entry')
   item.append(node('strong','',moment.title+(moment.undone?'（已撤回）':'')),node('p','muted',date(moment.at)))
   const words=node('details');words.append(node('summary','','当时的原话'))
   if(moment.earlier_words)words.append(node('blockquote','quoted-message','之前 · '+moment.earlier_words))
   if(moment.earlier_reply)words.append(node('blockquote','quoted-message','她之前说 · '+moment.earlier_reply))
   words.append(node('blockquote','quoted-message','你 · '+moment.user_words))
   if(moment.character_words)words.append(node('blockquote','quoted-message',(episodeState.data.character_name||'角色')+' · '+moment.character_words))
   if(moment.after)words.append(node('p','muted','记录的内容 · '+moment.after))
   item.append(words)
   if(moment.project_id){
    const project=node('button','secondary','看当时的项目版本');project.type='button'
    project.addEventListener('click',()=>{
     if(sharedProjects.open)void loadSharedProjects(moment.project_id,true,moment.id)
     else{initialSharedVersion={projectId:moment.project_id,version:moment.id};sharedProjects.open=true}
    })
    item.append(project)
   }
   $('moments-list').append(item)
  }
  momentsBefore=data.next_before
  momentsPeriod=period
  $('moments-more').hidden=!momentsBefore
 }catch(error){
  if(request===momentsRequest)text('moments-status',error.message||'读取共同经历失败')
 }finally{
  if(request===momentsRequest)$('moments-more').disabled=false
 }
}
sharedMoments.addEventListener('toggle',()=>{if(sharedMoments.open)void loadMoments()})
$('moments-more').addEventListener('click',()=>{if(momentsBefore)void loadMoments(momentsBefore)})
$('moments-refresh').addEventListener('click',()=>void loadMoments())
$('moments-filter').addEventListener('submit',event=>{event.preventDefault();void loadMoments()})
$('moments-all').addEventListener('click',()=>{$('moments-first').value='';$('moments-last').value='';void loadMoments()})
$('moments-all-projects').addEventListener('click',()=>{momentsProject='';void loadMoments()})

const personalProjects=node('details','card');personalProjects.hidden=true
personalProjects.innerHTML=`<summary>她自己的项目</summary>
<p id="personal-project-status" role="status"></p><div id="personal-project-list" class="memory-list"></div>
<button type="button" class="secondary" id="personal-project-refresh">重新读取</button>`
episodeView.append(personalProjects)
let personalProjectRequest=0
const personalProjectStates={start:'刚开始',advance:'在做',revise:'改了方向',resume:'又接着做了',finish:'已完成',set_aside:'先放一放'}
const personalReadingAttempts={material_checked:'看过一份材料',material_checked_without_a_new_finding:'看过了，这次没有新发现',
 no_new_candidate_in_that_search:'这次没搜到新候选',could_not_read_a_candidate:'遇到打不开的材料',
 did_not_complete_the_review:'这次没有继续分析',could_not_finish:'这次没有读完'}
function clearPersonalProjects(){
 ++personalProjectRequest;$('personal-project-list').replaceChildren();text('personal-project-status','')
}
function personalEvidence(item){
 const source=node('p','muted',[item.title,item.date].filter(Boolean).join(' · '))
 if(/^https?:\/\//.test(item.url)){
  const link=node('a','','打开原文');link.href=item.url;link.target='_blank';link.rel='noreferrer';source.append(' · ',link)
 }
 return [source,node('blockquote','quoted-message',item.quote)]
}
function personalProjectHistory(id){
 const panel=node('details'),list=node('div','memory-list'),status=node('p','muted')
 const more=node('button','secondary','更早的经过');more.type='button';more.hidden=true
 const form=node('form'),dates=node('div','option-grid'),start=node('label','','从 '),end=node('label','','到 ')
 const first=node('input'),last=node('input'),filter=node('button','secondary','按日期查看'),reset=node('button','secondary','查看全部日期')
 first.type=last.type='date';filter.type='submit';reset.type='button'
 start.append(first);end.append(last);dates.append(start,end);form.append(dates,filter,reset)
 const request=personalProjectRequest,character=episodeState.data.character_id,{fields}=episodeTarget()
 let loaded=false,loadRequest=0,cursor=null,activePeriod=''
 panel.append(node('summary','','项目经过'),status,list,more,form)
 async function load(before=null){
  if(request!==personalProjectRequest)return
  const period=before?activePeriod:datePeriod(first.value,last.value)
  if(period===null){status.textContent='请填写有效的开始和结束日期。';return}
  const current=++loadRequest
  if(!before){list.replaceChildren();cursor=null;more.hidden=true}
  more.disabled=true;status.textContent='正在读取…'
  try{
   const data=await api('personal-projects?'+new URLSearchParams({...fields,project:id,...(before?{before}:{}),...(period?{period}:{})}))
   if(request!==personalProjectRequest||current!==loadRequest)return
   if(data.character_id!==character||!data.enabled){status.textContent='这项记录当前不可查看。';return}
   for(const step of data.steps){
    const row=node('article','memory-entry')
    row.append(node('strong','',personalProjectStates[step.decision]),node('p','muted',date(step.at)),
     node('p','',step.progress),node('p','',step.reason))
    if(step.reading_focus)row.append(node('p','muted','当时想读 · '+step.reading_focus))
    if(step.reading_attempt)row.append(node('p','muted',step.reading_attempt.date+' · '+personalReadingAttempts[step.reading_attempt.what_happened]))
    if(step.reading_attempt?.diagnostics&&typeof explorationDetails==='function')row.append(explorationDetails(step.reading_attempt.diagnostics))
    if(step.evidence)row.append(...personalEvidence(step.evidence))
    list.append(row)
   }
   cursor=data.next_before;activePeriod=period;more.hidden=!cursor;loaded=true
   status.textContent=period&&!before&&!data.steps.length?'这段时间没有记下新的项目进展。':''
  }catch(error){if(request===personalProjectRequest&&current===loadRequest)status.textContent=error.message||'读取项目经过失败'}
  finally{if(current===loadRequest)more.disabled=false}
 }
 panel.addEventListener('toggle',()=>{if(panel.open&&!loaded)void load()})
 more.addEventListener('click',()=>{if(cursor&&!more.disabled)void load(cursor)})
 form.addEventListener('submit',event=>{event.preventDefault();void load()})
 reset.addEventListener('click',()=>{first.value='';last.value='';void load()})
 return panel
}
function paintPersonalProjects(projects){
 $('personal-project-list').replaceChildren(...projects.map(project=>{
  const card=node('article','memory-entry'),details=node('details')
  const facts=[['当时为什么想做',project.motivation],['现在的进度',project.progress],['这次怎么想',project.reason],
   ['还想读什么',project.planned_reading],['归档时想读',project.archived_reading],
   ['你在私聊里提到',project.conversation_evidence?.their_words],
   ['还没谈拢的地方',project.open_difference?.point],['你当时的说法',project.open_difference?.their_words],
   ['她当时的说法',project.open_difference?.your_words],['后来谈拢的地方',project.settled_difference?.point],
   ['自己写下的结论',project.written_conclusion],['此前发给你的话',project.shared_words]]
  card.append(node('strong','',project.goal),node('p','muted',personalProjectStates[project.decision]+' · '+date(project.at)+(project.restored?' · 从备份恢复':'')))
  if(project.conversation)card.append(node('p','muted',project.conversation.state==='wait'
    ?'等到有新依据再聊 · '+project.conversation.condition:'这个话题先放一放'))
  const attempt=project.last_reading_attempt
  if(attempt)card.append(node('p','muted',attempt.date+' · '+attempt.question+' · '+personalReadingAttempts[attempt.what_happened]))
  if(attempt?.diagnostics&&typeof explorationDetails==='function')card.append(explorationDetails(attempt.diagnostics))
  details.append(node('summary','','想法和材料'))
  for(const [label,value] of facts){
   if(value)details.append(node('strong','',label),node('p','',value))
  }
  for(const item of project.findings||[])details.append(...personalEvidence(item))
  if(project.conclusion_history?.length){
   const versions=node('details')
   versions.append(node('summary','','看法怎么变过'))
   for(const version of project.conclusion_history){
    const entry=node('article','memory-entry')
    entry.append(node('p','muted',version.date),node('p','',version.conclusion),node('p','',version.reason))
    if(version.basis?.quote){
     entry.append(node('p','muted',version.basis.kind==='conversation'?'你当时提到':version.basis.title),
                  node('blockquote','quoted-message',version.basis.quote))
    }
    if(version.said_to_user&&version.said_to_user!==version.conclusion){
     entry.append(node('p','muted','当时发给你的话'),node('blockquote','quoted-message',version.said_to_user))
    }
    versions.append(entry)
   }
   details.append(versions)
  }
  for(const change of project.changes_of_direction||[]){
   details.append(node('p','muted',change.date+' · '+personalProjectStates[change.decision]+' · '+change.goal),node('p','',change.reason))
  }
  card.append(details)
  if(Number.isSafeInteger(project.id))card.append(personalProjectHistory(project.id))
  return card
 }))
}
async function loadPersonalProjects(){
 if(personalProjects.hidden||!personalProjects.open||!episodeState.data)return
 clearPersonalProjects()
 const request=personalProjectRequest,character=episodeState.data.character_id,{fields}=episodeTarget()
 text('personal-project-status','正在读取…')
 try{
  const data=await api('personal-projects?'+new URLSearchParams(fields))
  if(request!==personalProjectRequest)return
  if(data.character_id!==character){text('personal-project-status','角色已切换，请重新读取会话。');return}
  text('personal-project-status',!data.enabled?'开启这个私聊的情景回忆、经历摘要和角色的长期反思后，可查看项目。':
   data.projects.length?'':'她在这个私聊里还没有记下自己的项目。')
  paintPersonalProjects(data.projects)
 }catch(error){if(request===personalProjectRequest)text('personal-project-status',error.message||'读取个人项目失败')}
}
personalProjects.addEventListener('toggle',()=>{if(personalProjects.open)void loadPersonalProjects()})
$('personal-project-refresh').addEventListener('click',()=>void loadPersonalProjects())

function episodeTarget(){const [kind,bot_id,target]=episodeState.scope.split(':');return {route:kind==='group'?'group-episodes':'episodes',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function episodeControls(){
 const loaded=state.overview?.capabilities?.episodic_memory===true,disabled=episodeState.busy||!episodeState.data||!loaded
 $('episode-controls').disabled=disabled;$('episode-scope').disabled=episodeState.busy
 $('episode-search-button').disabled=disabled||!episodeState.data?.enabled;$('episode-index').disabled=disabled||!episodeState.data?.enabled
 $('episode-query').disabled=disabled
 $('episode-automatic').disabled=disabled||!episodeState.data?.associative_features;$('episode-capture').disabled=disabled||!episodeState.data?.associative_features
 const canReflect=episodeState.data?.kind==='private'&&Object.hasOwn(episodeState.data,'reflect')
 $('episode-reflect-label').hidden=!canReflect;$('episode-reflect').disabled=disabled||!canReflect
 episodeView.querySelectorAll('[data-episode-action]').forEach(n=>{n.disabled=disabled})
 episodeView.querySelectorAll('[data-episode-editor]').forEach(n=>{n.disabled=disabled})
}
function episodeCard(entry){
 const card=node('article','memory-entry');card.append(node('strong','',date(entry.created_at)+' · 原消息 #'+entry.message_id))
 for(const speaker of entry.speakers)card.append(node('blockquote','quoted-message','QQ '+speaker.user_id+'：'+speaker.text))
 if(entry.summary){
  card.append(node('p','','经历摘要（用户当时所述）：'+entry.summary),node('p','muted',entry.summary_origin==='manual'?'摘要已人工修订，原话保留':'摘要由模型整理，请对照原话'),node('blockquote','quoted-message','摘要原话：'+entry.source_quote))
  if(episodeState.data?.summary_revision_controls&&Number.isInteger(entry.summary_revision)){
   const scope=episodeState.scope,character=episodeState.data.character_id
   const edit=node('button','secondary','修订这条经历摘要');edit.type='button';edit.dataset.episodeAction='edit'
   const editor=node('fieldset','episode-summary-editor');editor.hidden=true;editor.dataset.episodeEditor='summary'
   const label=node('label','','修订摘要（1～240字，原聊天与原话不变）'),input=node('textarea');input.maxLength=240;input.rows=3;input.value=entry.summary;label.append(input)
   const save=node('button','primary','保存摘要'),cancel=node('button','secondary','取消');save.type=cancel.type='button';save.dataset.episodeAction='save-summary';cancel.dataset.episodeAction='cancel-summary'
   edit.addEventListener('click',()=>{editor.hidden=!editor.hidden})
   cancel.addEventListener('click',()=>{input.value=entry.summary;editor.hidden=true})
   save.addEventListener('click',()=>{if(scope!==episodeState.scope||character!==episodeState.data?.character_id)return;void episodeAction('revise_summary',{id:entry.id,revision:episodeState.data.revision,summary_revision:entry.summary_revision,summary:input.value.trim()})})
   editor.append(label,node('p','muted','只纠正这份整理内容，不新增来源或改变发言人。保存后旧索引停止采用，等待本地索引更新；“不再回忆这条”可立即排除整条经历。'),save,cancel);card.append(edit,editor)
  }
 }
 card.append(node('p','','当时角色回复：'+entry.reply))
 const hide=node('button','secondary','不再回忆这条');hide.type='button';hide.dataset.episodeAction='exclude'
 hide.addEventListener('click',()=>void episodeAction('exclude',{id:entry.id,excluded:true,revision:episodeState.data.revision}))
 card.append(hide);return card
}
function renderEpisodes(){
 const data=episodeState.data;if(!data)return
 sharedProjects.hidden=data.kind!=='private'
 if(!sharedProjects.hidden&&sharedProjects.open)void loadSharedProjects($('shared-project-selection').value)
 sharedMoments.hidden=data.kind!=='private'
 if(!sharedMoments.hidden&&sharedMoments.open)void loadMoments()
 personalProjects.hidden=data.kind!=='private'||data.personal_projects!==true
 if(!personalProjects.hidden&&personalProjects.open)void loadPersonalProjects()
 $('episode-enabled').checked=data.enabled
 $('episode-automatic').checked=data.automatic===true;$('episode-capture').checked=data.capture===true
 $('episode-reflect').checked=data.reflect===true
 text('episode-role',(data.character_name||role(data.character_id))+' · '+(data.kind==='group'?'本群共享的旧对话':'此好友的独立旧对话'))
 text('episode-status',(data.enabled?'已开启':'未开启')+' · 可检索 '+data.eligible_count+' 条 · 已缓存 '+data.cached_count+' 条 · 本地模型：'+({not_loaded:'按需加载',ready:'已就绪',unavailable:'不可用，请检查本地模型'})[data.encoder_state])
 renderEpisodeAssociation(data)
 $('episode-recent').replaceChildren(...data.entries.map(episodeCard));if(!data.entries.length)$('episode-recent').append(node('p','empty','此范围暂没有可用的已送达纯文字对话。'))
 $('episode-excluded').replaceChildren(...data.exclusions.map(entry=>{
  const box=node('article','memory-entry');box.append(node('p','',entry.id+' · '+date(entry.excluded_at)))
  const restore=node('button','secondary','恢复参与回忆');restore.type='button';restore.dataset.episodeAction='restore'
  restore.addEventListener('click',()=>void episodeAction('exclude',{id:entry.id,excluded:false,revision:data.revision}));box.append(restore);return box
 }))
 episodeControls()
}
function renderEpisodeAssociation(data){
 const el=$('episode-association-status');el.hidden=!data.association_observability;if(el.hidden)return
 const item=data.last_association
 if(!item){el.textContent='自然联想：本次后台启动后，此会话尚无检查记录。这里只读状态，不会为显示结果而运行检索或模型。';return}
 const labels={provided:'已提供 '+item.provided_count+' 条旧事供回复参考，是否提起由角色决定',disabled:'自动联想已关闭',cold:'本地模型尚未热身，照常回复',busy:'本地索引正在忙，本次跳过',timeout:'本地检索超过等待上限，本次跳过',not_applicable:'本次消息不适用自动联想',settings_changed:'设置或范围已变化，旧结果未采用',unavailable:'本地模型或索引暂不可用',no_history:'尚无符合范围的旧对话',no_match:'未找到足够相关的已索引片段，不代表从未聊过',filtered:'相关片段已在上下文或近期提供过，本次不重复带入',too_large:'相关片段超过本次容量，本次不额外带入'}
 const lexical=item.method==='lexical'
 const outcome=lexical&&item.reason==='no_match'?'没有在旧对话里找到相同词句':labels[item.reason]
 const coverage=lexical?' · 在 '+(item.lexical_checked??item.eligible)+' 条旧对话中按原话查找'+(item.indexed?' · 向量已覆盖 '+item.indexed+' 条':''):(Number.isInteger(item.indexed)&&Number.isInteger(item.eligible)?' · 当时索引 '+item.indexed+'/'+item.eligible+(item.partial?'（部分覆盖）':''):'')
 el.textContent='最近一次自然联想：'+date(item.checked_at)+' · '+(outcome||'状态待重新读取')+' · 本地检查 '+(Number.isFinite(item.elapsed_ms)?item.elapsed_ms+' 毫秒':'未计时')+coverage+'。只表示本次进程的检查结果，不代表已发送或角色一定想起；重启后清空。'
}
async function loadEpisodeScope(){
 const request=++episodeState.request,target=episodeTarget();episodeState.data=null;episodeState.result=null;$('episode-results').replaceChildren();text('episode-result-status','')
 clearSharedProjects();sharedProjects.hidden=true
 momentsProject='';clearMoments();sharedMoments.hidden=true
 clearPersonalProjects();personalProjects.hidden=true
 episodeState.busy=true;episodeControls()
 try{const data=await api(target.route+'?'+new URLSearchParams(target.fields));if(request===episodeState.request){episodeState.data=data;renderEpisodes()}}
 finally{if(request===episodeState.request){episodeState.busy=false;episodeControls()}}
}
async function loadEpisodes(){
 if(episodeState.busy)return
 if(!state.overview?.capabilities?.episodic_memory){text('episode-status','后台尚未加载情景记忆，请在新版加载后刷新控制台。');episodeControls();return}
 const [privateData,groupData]=await Promise.all([api('conversations'),api('group-overview')]);const seen=new Set(),options=[]
 for(const c of privateData.conversations){const key='private:'+c.bot_id+':'+c.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+c.user_id,key))}}
 const bot=state.overview.gateway.botId
 if(bot)for(const id of groupData.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('episode-scope').replaceChildren(...options)
 if(!seen.has(episodeState.scope))episodeState.scope=options[0]?.value||''
 $('episode-scope').value=episodeState.scope
 if(!episodeState.scope){text('episode-status','请先建立好友会话或添加群白名单。');return}
 await loadEpisodeScope()
}
async function episodeAction(operation,fields={}){
 if(episodeState.busy||!episodeState.data)return
 const target=episodeTarget(),character_id=episodeState.data.character_id;episodeState.busy=true;episodeControls()
 try{await guard(async()=>{
  const data=await api(target.route,{...target.fields,character_id,operation,...fields})
  if(data.result){
   episodeState.result=data.result;const result=data.result
   const lexical=result.method==='lexical'
   const outcome=({ready:operation==='index'?'本批索引已建立':'找到相关旧对话',empty:'没有足够相关的结果，不代表从未聊过',filtered:'相关旧事已出现在本轮对话',disabled:'此范围尚未开启',unavailable:'本地模型或索引不可用；未联网重试',cancelled:'设置或资料变化，本次结果未采用'})[result.state]
   text('episode-result-status',lexical?(result.state==='ready'?'按原话找到旧对话':'没有在旧对话里找到相同词句')+' · 检查了 '+(result.lexical_checked??result.eligible)+' 条'+(result.indexed?' · 向量已覆盖 '+result.indexed+' 条':''):outcome+' · 已索引 '+result.indexed+' / '+result.eligible+' 条'+(result.partial?'（尚未完整，可继续建立索引）':''))
   $('episode-results').replaceChildren(...result.entries.map(episodeCard));episodeState.data=data.view
  }else{episodeState.data=data;episodeState.result=null;$('episode-results').replaceChildren();text('episode-result-status','');notify(operation==='configure'?'情景回忆开关已保存':operation==='revise_summary'?'经历摘要已修订，原聊天和原话保留':'情景回忆范围已更新，原聊天保留')}
  renderEpisodes()
 })}finally{episodeState.busy=false;episodeControls()}
}
$('episode-scope').addEventListener('change',()=>{episodeState.scope=$('episode-scope').value;void guard(loadEpisodeScope)})
$('episode-save').addEventListener('click',()=>void episodeAction('configure',{enabled:$('episode-enabled').checked,revision:episodeState.data.revision,
 ...(episodeState.data.associative_features?{automatic:$('episode-automatic').checked,capture:$('episode-capture').checked}:{}),
 ...(episodeState.data.kind==='private'&&Object.hasOwn(episodeState.data,'reflect')?{reflect:$('episode-reflect').checked}:{})}))
$('episode-reload').addEventListener('click',()=>void guard(loadEpisodeScope))
$('episode-search').addEventListener('submit',event=>{event.preventDefault();void episodeAction('search',{query:$('episode-query').value.trim()})})
$('episode-index').addEventListener('click',()=>void episodeAction('index'))
