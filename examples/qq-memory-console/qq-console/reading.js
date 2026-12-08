'use strict'
const readingState={request:0,busy:false,loading:false,role:'',data:null,characters:[],edit:null}
const readingHistory={request:0,loading:false,page:null,entries:[],q:'',scope:'all',error:''}
const readingPreview={request:0,busy:false,parameters:null,seen:[]}
const readingPreviewHistoryLimit=24
const readingPlatforms={all:'全平台（B 站、小黑盒）',bilibili:'B 站',heybox:'小黑盒',rss:'RSS / Atom'}
const readingStatuses={question_queued:'等下一次订阅检查',checking:'正在检查公开内容',generating:'正在生成阅读感想',saved:'已保存感想',forgotten:'已停止知识引用',no_new:'未发现可读的新内容',unavailable:'页面暂不可读',budget:'已达到今日模型上限',failed:'检查或生成失败',cancelled:'本次已取消',interrupted:'上次检查被中断',yielded:'有新消息，留到下次选读'}
function readingSubscriptionLimit(){return readingState.data?.subscription_limit??6}
function readingControls(){
  const locked=readingState.busy||readingState.loading||(typeof videoState!=='undefined'&&videoState.busy)
  $('reading-role').disabled=locked||!readingState.characters.length;$('reading-reload').disabled=locked
  $('reading-content').querySelectorAll('input,textarea,select,button').forEach(n=>{n.disabled=locked||!readingState.data})
  readingFeedFields(locked)
  $('reading-new').disabled=locked||!readingState.data||readingState.data.subscriptions.length>=readingSubscriptionLimit()
  for(const button of $('reading-content').querySelectorAll('.reading-preview-trigger'))
    button.disabled=locked||readingPreview.busy||!readingState.data?.reading_preview
  const refresh=$('reading-preview-refresh')
  refresh.hidden=!readingState.data?.reading_preview_refresh||!readingPreview.parameters
  refresh.disabled=refresh.hidden||locked||readingPreview.busy
  if(typeof videoTextControls==='function')videoTextControls(locked||!readingState.data)
  heyboxControls(locked||!readingState.data)
  if(typeof interestsControls==='function')interestsControls()
  if(typeof reflectionControls==='function')reflectionControls()
  $('reading-history-form').querySelectorAll('input,select,button').forEach(n=>{n.disabled=locked||readingHistory.loading||!readingState.data})
  $('reading-history-more').disabled=locked||readingHistory.loading||!readingHistory.page?.has_more
    ||$('reading-history-query').value.trim()!==readingHistory.q||$('reading-history-scope').value!==readingHistory.scope
}
function readingClear(){
  if(typeof resetReflection==='function')resetReflection()
  if(typeof resetInterests==='function')resetInterests()
  readingState.data=null;readingState.edit=null
  readingHistory.request++;readingHistory.loading=false;readingHistory.page=null;readingHistory.entries=[];readingHistory.error=''
  readingPreview.request++;readingPreview.busy=false;readingPreview.parameters=null;readingPreview.seen=[]
  $('reading-content').hidden=true;$('reading-editor').hidden=true;$('reading-preview').hidden=true
  $('reading-subscriptions').replaceChildren();$('reading-entries').replaceChildren();$('reading-preview-entries').replaceChildren()
  text('reading-preview-status','');$('reading-preview-query-log').replaceChildren()
}
async function loadReading(){
  if(readingState.busy)return
  const request=++readingState.request,previous=$('reading-role').value
  readingState.loading=true;readingClear();readingControls();text('reading-scope','正在读取可用角色…')
  try{
    const catalog=await api('character-cards');if(request!==readingState.request)return
    readingState.characters=catalog.cards.filter(c=>c.valid&&!c.template_id)
    $('reading-role').replaceChildren(...readingState.characters.map(c=>{const option=node('option','',c.name);option.value=c.character_id;return option}))
    const preferred=previous||state.overview?.character?.character_id
    if(readingState.characters.some(c=>c.character_id===preferred))$('reading-role').value=preferred
    if(!$('reading-role').value){text('reading-scope','没有可用角色，请先在“人物卡”创建或检查角色。');return}
    await readingRead(request)
  }finally{if(request===readingState.request){readingState.loading=false;readingControls()}}
}
async function readingRead(request){
  const character_id=$('reading-role').value
  const data=await api('reading?'+new URLSearchParams({character_id}))
  if(request!==readingState.request)return
  if(readingState.role!==character_id){readingHistory.q='';readingHistory.scope='all';$('reading-history-query').value='';$('reading-history-scope').value='all'}
  readingState.role=character_id;readingState.data=data;readingRender()
  if(data.history_search)await readingHistoryRead()
  if(typeof loadVideoPanel==='function')await loadVideoPanel(character_id)
  if(data.interest_learning&&typeof loadInterests==='function')await loadInterests(character_id);await loadReflection(character_id)
  $('heybox-session-panel').hidden=!data.heybox_verification
  if(data.heybox_verification)await loadHeyboxSession()
}
function readingRender(){
  const data=readingState.data;if(!data)return
  $('reading-content').hidden=false;$('reading-links').checked=data.link_enabled
  $('reading-memory-settings').hidden=typeof data.link_memory!=='boolean';$('reading-memory').checked=data.link_memory===true
  $('reading-general-settings').hidden=typeof data.general_links!=='boolean';$('reading-general').checked=data.general_links===true
  text('reading-scope',(readingState.characters.find(c=>c.character_id===readingState.role)?.name||readingState.role)+' · 按角色保存阅读设置和日记')
  text('reading-count',data.subscriptions.length+' / '+readingSubscriptionLimit()+' 个 · 已启用 '+data.subscriptions.filter(s=>s.enabled).length+' 个')
  const scope=readingState.role
  $('reading-subscriptions').replaceChildren(...data.subscriptions.map(sub=>{
    const box=node('article','memory-entry');box.append(node('strong','',sub.query),node('p','muted',(readingPlatforms[sub.platform]||sub.platform)+' · '+(sub.enabled?'已启用':'已暂停')+' · 每 '+sub.interval_minutes+' 分钟检查 · 每日最多 '+sub.daily_limit+' 次感想'))
    if(sub.read_pictures)box.append(node('small','muted','帖子配图 · 每篇最多 '+data.subscription_image_limit+' 张'))
    if(sub.platform==='rss')box.append(node('p','muted',sub.feed_url))
    if(sub.enabled)box.append(node('small','muted','下次到期时间：'+date(sub.next_at)+'；忙碌或免打扰时顺延'))
    const actions=node('div','memory-actions'),edit=node('button','secondary','编辑'),toggle=node('button','secondary',sub.enabled?'暂停':'启用'),remove=node('button','secondary danger','删除')
    edit.type=toggle.type=remove.type='button'
    edit.addEventListener('click',()=>{if(!readingState.busy&&scope===readingState.role)readingEdit(sub)})
    toggle.addEventListener('click',()=>readingChange(scope,'subscription',{...readingSubFields(sub),enabled:!sub.enabled}))
    remove.addEventListener('click',()=>{if(confirm('删除“'+sub.query+'”订阅？已有阅读日记会保留。'))void readingChange(scope,'remove',{id:sub.id,revision:sub.revision})})
    actions.append(edit)
    if(data.reading_preview){
      const preview=node('button','secondary reading-preview-trigger','立即试读')
      preview.type='button'
      preview.addEventListener('click',()=>void readingRunPreview(scope,sub.platform,sub.query,sub.feed_url,false,sub.read_pictures))
      actions.append(preview)
    }
    actions.append(toggle,remove);box.append(actions);return box
  }))
  if(!data.subscriptions.length)$('reading-subscriptions').append(node('p','empty','尚未添加兴趣订阅。可以先添加并保持关闭，再决定何时启用。'))
  $('reading-history-form').hidden=!data.history_search
  $('reading-editor-preview').hidden=!data.reading_preview
  readingHistoryRender()
  readingControls()
}
function readingHistoryRender(){
  const data=readingState.data;if(!data)return
  const entries=data.history_search?readingHistory.entries:data.entries,scope=readingState.role
  $('reading-entries').replaceChildren(...entries.map(entry=>{
    const box=node('article','memory-entry');box.append(node('strong','',entry.title||'兴趣内容检查'),node('p','muted',date(entry.started_at)+' · '+(readingStatuses[entry.state]||entry.state)+(entry.kind==='metadata'?' · 仅视频简介':entry.kind==='search'?' · 搜索概念摘要':entry.kind==='search_excerpt'?' · 仅搜索片段':entry.kind==='rss_excerpt'?' · 仅 RSS 摘要':'')))
    if(entry.subscription_query)box.append(node('p','muted','当时的订阅主题 · '+entry.subscription_query))
    if(entry.reading_question)box.append(node('p','','选读问题 · '+entry.reading_question))
    const pictures=entry.sources?.find(source=>source.subscription_pictures)?.subscription_pictures
    if(pictures)box.append(node('p','muted',readingPictureSummary(pictures)))
    const sources=entry.kind==='search'&&Array.isArray(entry.sources)&&entry.sources.length?entry.sources:[{url:entry.url,title:'打开来源'}]
    for(const [index,source] of sources.entries()){
      const href=readingSourceLink(source.url,entry.kind==='search')
      if(href){const line=node('p'),link=node('a','',entry.kind==='search'?`[${index+1}] ${source.title||'搜索来源'}`:'打开来源');link.href=href;link.target='_blank';link.rel='noopener noreferrer';line.append(link);box.append(line)}
    }
    if(entry.scope)box.append(node('p','muted','会话专属 · '+(entry.scope.includes(':group:')?'群 '+entry.scope.split(':')[2]:'好友 '+entry.scope.split(':')[2])))
    if(entry.scope&&entry.source_turn_id){
      const label=entry.state==='question_queued'?'取消这次选读':entry.reading_question?'删除这条选读记录':'删除这条阅读摘要'
      const remove=node('button','secondary',label)
      remove.type='button';remove.addEventListener('click',()=>{if(confirm(label+'？'))void readingChange(scope,'remove_note',{id:entry.id})})
      box.append(remove)
    }
    if(entry.impression)box.append(node('p','',entry.impression))
    if(entry.knowledge){box.append(node('strong','','知识摘要'),node('p','',entry.knowledge));if(!entry.scope&&typeof interestAction==='function'){const stop=node('button','secondary','停止引用这条知识');stop.type='button';stop.addEventListener('click',()=>{if(scope===readingState.role)void guard(()=>interestAction('forget_knowledge',{id:entry.id}))});box.append(stop)}}
    if(entry.original){const details=node('details'),summary=node('summary','','角色原文');details.append(summary,node('p','',entry.original));box.append(details)}
    return box
  }))
  if(!entries.length&&!readingHistory.loading)$('reading-entries').append(node('p','empty',readingHistory.error?'本次读取失败，请重新搜索。':data.history_search&&(readingHistory.q||readingHistory.scope!=='all')?'没有匹配的阅读记录，可以清空筛选。':'暂无阅读记录。启用订阅并保持 QQ 网关运行后，检查结果会出现在这里。'))
  $('reading-history-more').hidden=!data.history_search||!readingHistory.page?.has_more
  text('reading-history-status',!data.history_search?'当前后台仅支持最近30条记录。':readingHistory.loading?'正在读取本地阅读记录…':readingHistory.error||('已加载 '+entries.length+' / '+(readingHistory.page?.total||0)+' 条 · 最新保存优先'))
}
function readingScopeName(scope){return scope==='all'?'全部范围':scope==='public'?'公共兴趣日记':(scope.includes(':group:')?'群 ':'好友 ')+scope.split(':')[2]+' · 机器人 '+scope.split(':')[0]}
async function readingHistoryRead(more=false){
  const role=readingState.role,request=++readingHistory.request
  const q=more?readingHistory.q:$('reading-history-query').value.trim(),scope=more?readingHistory.scope:$('reading-history-scope').value
  const params=new URLSearchParams({character_id:role,q,scope})
  if(more&&readingHistory.page?.next_before)params.set('before',readingHistory.page.next_before)
  if(!more){readingHistory.entries=[];readingHistory.page=null}
  readingHistory.q=q;readingHistory.scope=scope;readingHistory.loading=true;readingHistory.error='';readingHistoryRender();readingControls()
  try{
    const page=await api('reading-history?'+params)
    if(request!==readingHistory.request||role!==readingState.role)return
    readingHistory.page=page;readingHistory.entries=more?[...readingHistory.entries,...page.entries]:page.entries
    const selected=$('reading-history-scope').value,scopes=[...new Set(['all','public',...page.scopes,selected])]
    $('reading-history-scope').replaceChildren(...scopes.map(value=>{const option=node('option','',readingScopeName(value));option.value=value;return option}))
    $('reading-history-scope').value=selected
  }catch(error){if(request===readingHistory.request&&role===readingState.role)readingHistory.error='阅读记录读取失败：'+error.message}
  finally{if(request===readingHistory.request&&role===readingState.role){readingHistory.loading=false;readingHistoryRender();readingControls()}}
  readingControls()
}
function readingSourceLink(value,search=false){
  try{const url=new URL(value);return (url.protocol==='https:'||search&&url.protocol==='http:')&&!url.username&&!url.password&&(!url.port||url.port===(url.protocol==='https:'?'443':'80'))?url.href:''}catch{return ''}
}
function readingPictureSummary(pictures){
  if(pictures.prepared)return '本次取到 '+pictures.prepared+' / '+pictures.total+' 张配图'
  return '有 '+pictures.total+' 张配图，'+(pictures.text_available===false?'本次未取得画面':'本次仅取得文字')
}
async function readingRefreshPreview(){
  const params=readingPreview.parameters
  if(params&&readingState.data?.reading_preview_refresh)
    await readingRunPreview(params.role,params.platform,params.query,params.feed_url,true,params.read_pictures)
}
async function readingRunPreview(role,platform,query,feed_url='',refresh=false,read_pictures=false){
  if(role!==readingState.role||readingState.busy||readingState.loading||readingPreview.busy||!readingState.data?.reading_preview)return
  const request=++readingPreview.request, panel=$('reading-preview'), entries=$('reading-preview-entries')
  const current=()=>request===readingPreview.request&&role===readingState.role
  const label=(readingPlatforms[platform]||platform)+' · '+query
  read_pictures=!!(read_pictures&&readingState.data.reading_preview_pictures&&readingPicturePlatform(platform))
  panel.hidden=false
  if(!refresh){
    readingPreview.parameters=null;readingPreview.seen=[]
    entries.replaceChildren();$('reading-preview-query-log').replaceChildren();readingControls()
  }
  if(!query.trim()){
    text('reading-preview-status','先填写要试读的兴趣词。')
    $('reading-query').focus()
    return
  }
  if(platform==='rss'&&!readingSourceLink(feed_url)){
    text('reading-preview-status','请填写公开 HTTPS 订阅源地址。')
    return
  }
  readingPreview.parameters={role,platform,query,feed_url,read_pictures}
  readingPreview.busy=true;readingControls()
  text('reading-preview-status',(refresh?'正在刷新 ':'正在试读 ')+label+(read_pictures?'，会检查一篇帖子的配图…':'…'))
  if(!refresh)panel.scrollIntoView({block:'nearest'})
  try{
    const data=await api('reading-preview',{character_id:role,platform,query,...(platform==='rss'?{feed_url}:{}),...(read_pictures?{read_pictures}:{}),
      ...(refresh&&readingPreview.seen.length?{exclude_keys:readingPreview.seen}:{})})
    if(!current())return
    const searchMessage={failed:platform==='rss'?'订阅源暂不可读，请核对地址。':'搜索失败，请稍后再试。',timeout:'搜索超时。',disabled:'搜索服务未启用。',invalid:'兴趣词或平台无效。'}
    text('reading-preview-status',label+' · '+(searchMessage[data.state]||
      (data.candidates.length?data.candidates.length+' 条未读候选':'本次没有找到新的未读候选。'))+
      (read_pictures&&data.candidates.length&&!data.candidates.some(candidate=>candidate.subscription_pictures)?' · 这批候选里没有可检查的帖子配图。':''))
    const queryLog=$('reading-preview-query-log')
    queryLog.replaceChildren()
    if(data.details){
      const {searches,source_count,inspected,skipped}=data.details
      const details=node('details','')
      details.append(node('summary','','这次怎么找到的'),...readingSearchRows(searches))
      details.append(node('p','muted',(platform==='rss'?'订阅源匹配 ':'平台候选 ')+source_count+' 条，检查了 '+inspected+' 条'))
      const exclusions=readingSkipSummary(skipped)
      if(exclusions)details.append(node('p','muted','跳过 '+exclusions))
      queryLog.append(details)
    }
    if(refresh&&searchMessage[data.state])return
    readingPreview.seen=[...new Set([...readingPreview.seen,...(data.skipped_keys||[]),
      ...data.candidates.flatMap(candidate=>candidate.preview_keys||[])])].slice(-readingPreviewHistoryLimit)
    entries.replaceChildren(...data.candidates.map(candidate=>{
      const box=node('article','memory-entry'),href=readingSourceLink(candidate.url)
      const title=node(href?'a':'strong','',candidate.title)
      if(href){title.href=href;title.target='_blank';title.rel='noopener noreferrer'}
      const status=candidate.state==='ready'?(candidate.kind==='rss_entry'?'订阅源中的候选条目':candidate.kind==='metadata'?'仅视频标题与简介':candidate.image_only?
        (candidate.subscription_pictures?.prepared?'图集可取得配图':'图集 · 未检查配图'):'可读取网页正文'):'暂不可读'
      box.append(title,node('p','muted',status))
      if(candidate.subscription_pictures)box.append(node('p','muted',readingPictureSummary(candidate.subscription_pictures)))
      else if(candidate.reason)box.append(node('p','muted',candidate.reason))
      return box
    }))
  }catch(error){if(current())text('reading-preview-status',label+' · 试读失败。'+error.message)}
  finally{if(current()){readingPreview.busy=false;readingControls()}}
}
const readingSearchStates={ready:'返回结果',empty:'没有结果',failed:'搜索失败',invalid:'查询词无效',disabled:'搜索已关闭',timeout:'查询超时',no_new:'没有新候选',unavailable:'内容暂不可读',cancelled:'本次已停止'}
function readingSearchRows(searches){
  const providers={exa:'Exa 网页搜索',web:'已配置的网页搜索',bilibili:'B 站站内搜索'}
  return (searches||[]).map(run=>node('p','',`${providers[run.provider]||'网页查询'} · ${run.query} · ${readingSearchStates[run.state]||run.state} ${run.source_count} 条`))
}
function readingSkipSummary(skipped){
  const labels={unsupported:'不支持的链接',other_platform:'其他平台',duplicate:'重复链接',already_read:'已读过',
    legacy_share:'同类旧分享页',previous_preview:'之前已展示'}
  return Object.entries(skipped||{}).map(([reason,count])=>(labels[reason]||'其他原因')+' '+count+' 条').join('、')
}
function readingPicturePlatform(platform){return (readingState.data?.subscription_picture_platforms||['all','heybox']).includes(platform)}
function readingFeedFields(locked){
  const supported=readingState.data?.rss_subscriptions===true
  const show=supported&&$('reading-platform').value==='rss'
  $('reading-rss-option').hidden=!supported;$('reading-rss-option').disabled=!supported
  $('reading-feed-field').hidden=!show;$('reading-feed').required=show;$('reading-feed').disabled=locked||!show
  const limit=readingState.data?.subscription_image_limit
  const showPictures=Number.isInteger(limit)&&readingPicturePlatform($('reading-platform').value)
  $('reading-pictures-field').hidden=!showPictures;$('reading-pictures').disabled=locked||!showPictures
  if(showPictures)text('reading-pictures-limit','读帖子配图（每篇最多 '+limit+' 张）')
}
function readingSubFields(sub){return {id:sub.id,platform:sub.platform,query:sub.query,enabled:!!sub.enabled,interval_minutes:sub.interval_minutes,daily_limit:sub.daily_limit,revision:sub.revision,...(sub.platform==='rss'?{feed_url:sub.feed_url}:{}),...(Number.isInteger(readingState.data?.subscription_image_limit)?{read_pictures:readingPicturePlatform(sub.platform)&&!!sub.read_pictures}:{})}}
function readingEdit(sub=null){
  if(readingState.busy||readingState.loading||!readingState.data)return
  readingState.edit=sub?{...sub,character_id:readingState.role}:{id:'',revision:0,character_id:readingState.role}
  text('reading-editor-title',sub?'编辑兴趣订阅':'新兴趣订阅')
  $('reading-platform').value=sub?.platform||'all';$('reading-query').value=sub?.query||''
  $('reading-feed').value=sub?.feed_url||''
  $('reading-pictures').checked=!!sub?.read_pictures
  $('reading-interval').value=sub?.interval_minutes||180;$('reading-daily-limit').value=sub?.daily_limit||1;$('reading-enabled').checked=!!sub?.enabled
  $('reading-subscription-module').open=true
  $('reading-editor').hidden=false;readingControls();$('reading-query').focus()
}
async function readingChange(scope,operation,fields){
  if(readingState.busy||readingState.loading||!readingState.data||scope!==readingState.role)return false
  const request=readingState.request;readingState.busy=true;readingControls();let saved=false
  try{await guard(async()=>{
    const data=await api('reading',{character_id:scope,operation,...fields})
    if(request!==readingState.request||scope!==readingState.role)return
    readingState.data=data;readingState.edit=null;$('reading-editor').hidden=true;readingRender();saved=true
    if(operation==='remove_note'&&data.history_search)await readingHistoryRead()
    if(['subscription','remove'].includes(operation)&&data.interest_learning&&typeof loadInterests==='function')await loadInterests(scope)
    notify(operation==='general'?'通用公开网页阅读开关已保存':operation==='memory'?'自主阅读摘要开关已保存':operation==='remove_note'?'阅读摘要已删除':operation==='links'?'链接阅读开关已保存':operation==='remove'?'已删除订阅，已有阅读日记保留':'兴趣订阅已保存'+(fields.enabled?'，在空闲时按计划检查':'，当前保持暂停'))
  })}finally{readingState.busy=false;readingControls()}
  return saved
}
$('reading-role').addEventListener('change',()=>{
  if(readingState.busy)return
  const request=++readingState.request;readingState.loading=true;readingClear();readingControls()
  void guard(()=>readingRead(request)).finally(()=>{if(request===readingState.request){readingState.loading=false;readingControls()}})
})
$('reading-reload').addEventListener('click',()=>guard(loadReading))
$('reading-new').addEventListener('click',()=>readingEdit())
$('reading-platform').addEventListener('change',()=>readingControls())
$('reading-cancel').addEventListener('click',()=>{if(!readingState.busy){readingState.edit=null;$('reading-editor').hidden=true}})
$('reading-editor-preview').addEventListener('click',()=>{
  if(readingState.edit)void readingRunPreview(readingState.edit.character_id,$('reading-platform').value,$('reading-query').value.trim(),$('reading-feed').value.trim(),false,$('reading-pictures').checked)
})
$('reading-preview-refresh').addEventListener('click',()=>void readingRefreshPreview())
$('reading-links-form').addEventListener('submit',event=>{event.preventDefault();if(readingState.data)void readingChange(readingState.role,'links',{enabled:$('reading-links').checked,revision:readingState.data.revision})})
$('reading-sub-form').addEventListener('submit',event=>{
  event.preventDefault();const edit=readingState.edit;if(!edit)return
  void readingChange(edit.character_id,'subscription',readingSubFields({...edit,platform:$('reading-platform').value,query:$('reading-query').value.trim(),feed_url:$('reading-feed').value.trim(),read_pictures:$('reading-pictures').checked,enabled:$('reading-enabled').checked,interval_minutes:Number($('reading-interval').value),daily_limit:Number($('reading-daily-limit').value)}))
})

$('reading-memory').addEventListener('change',()=>{if(readingState.data)void readingChange(readingState.role,'memory',{enabled:$('reading-memory').checked,revision:readingState.data.revision})})
$('reading-general').addEventListener('change',()=>{if(readingState.data)void readingChange(readingState.role,'general',{enabled:$('reading-general').checked,revision:readingState.data.revision})})
$('reading-history-form').addEventListener('submit',event=>{event.preventDefault();if(!readingState.loading&&!readingState.busy&&!readingHistory.loading)void readingHistoryRead()})
$('reading-history-clear').addEventListener('click',()=>{if(readingState.loading||readingState.busy||readingHistory.loading)return;$('reading-history-query').value='';$('reading-history-scope').value='all';void readingHistoryRead()})
$('reading-history-more').addEventListener('click',()=>{if(!readingState.loading&&!readingState.busy&&!readingHistory.loading&&readingHistory.page?.has_more)void readingHistoryRead(true)})
for(const id of ['reading-history-query','reading-history-scope'])$(id).addEventListener(id.endsWith('query')?'input':'change',readingControls)

// Global dedicated website session; it carries no character or QQ permissions.
const heyboxState={data:null,busy:false,request:0,poll:0}
function heyboxControls(locked=false){
  const d=heyboxState.data,active=d&&d.window!=='closed',busy=locked||heyboxState.busy||!readingState.data?.heybox_verification
  for(const id of ['heybox-session-url','heybox-session-open'])$(id).disabled=busy||active
  $('heybox-session-refresh').disabled=busy
  $('heybox-session-save').disabled=busy||!d||d.window!=='open'
  $('heybox-session-close').disabled=busy||!active
  $('heybox-session-clear').disabled=busy||!d||active||(!d.saved&&!d.invalid)
}
function heyboxRender(){
  const d=heyboxState.data;if(!d)return
  const labels={opening:'正在打开独立浏览器，请查看任务栏',open:'窗口已打开，请亲自验证；正文出现后点击保存',saving:'正在检查正文并保存',closed:'验证窗口已关闭'}
  text('heybox-session-status',(labels[d.window]||'验证状态未知')+'。'+(d.saved?'会话已保存于 '+date(d.saved_at)+'；不代表每次读取都能通过验证。':d.invalid?'已保存的会话损坏，请清除后重新验证。':'尚未保存专用会话。')+(d.error?' '+d.error:''))
  if(!$('heybox-session-url').value&&d.target)$('heybox-session-url').value=d.target
  heyboxControls()
  if(heyboxState.poll)clearTimeout(heyboxState.poll)
  if(d.window!=='closed')heyboxState.poll=setTimeout(()=>{heyboxState.poll=0;if(state.view==='reading')void guard(loadHeyboxSession)},2000)
}
async function loadHeyboxSession(){
  if(heyboxState.busy)return
  const request=++heyboxState.request
  const data=await api('heybox-session')
  if(request!==heyboxState.request)return
  heyboxState.data=data;heyboxRender()
}
async function heyboxAction(operation){
  if(heyboxState.busy)return
  heyboxState.busy=true;const request=++heyboxState.request;heyboxControls()
  try{
    const body={operation};if(operation==='open')body.url=$('heybox-session-url').value.trim()
    const data=await api('heybox-session',body)
    if(request!==heyboxState.request)return
    heyboxState.data=data;heyboxRender()
  }finally{heyboxState.busy=false;heyboxControls()}
}
$('heybox-session-form').addEventListener('submit',event=>{event.preventDefault();void guard(()=>heyboxAction('open'))})
$('heybox-session-refresh').addEventListener('click',()=>guard(loadHeyboxSession))
for(const operation of ['save','close'])$('heybox-session-'+operation).addEventListener('click',()=>guard(()=>heyboxAction(operation)))
$('heybox-session-clear').addEventListener('click',()=>{if(confirm('清除这份专用小黑盒验证会话？下次遇到验证时需重新手动完成。'))void guard(()=>heyboxAction('clear'))})
