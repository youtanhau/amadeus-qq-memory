'use strict'
const reflectionState={role:'',data:null,request:0,busy:false,draft:false,revision:0}
const reflectionHistory={entries:[],page:null,q:'',status:'all',request:0,loading:false,error:''}
const reflectionPanel=node('details','card reading-module');reflectionPanel.id='reflection-panel'
reflectionPanel.innerHTML=`<summary>长期反思与角色观点</summary><div class="reading-module-content"><p>从已经保存的阅读、搜索和观看摘要中形成自己的看法，保留来源、理由和修订历史。个人解读与资料事实分开；初步看法在不同日期获得不同材料支持后，才标为持续看法。相同引文或同一页面的分享链接只算一份依据。</p><fieldset id="reflection-fields" disabled><label class="toggle"><input id="reflection-enabled" type="checkbox">允许后台反思并保存角色观点</label><label>每天最多调用模型次数<input id="reflection-limit" type="number" min="1" max="4" value="2"></label><label>两次反思间隔（分钟）<input id="reflection-interval" type="number" min="60" max="1440" value="360"></label><button id="reflection-save" class="primary" type="button">保存反思设置</button></fieldset><button id="reflection-reload" class="secondary" type="button">刷新观点</button><p id="reflection-status" role="status">请选择角色。</p><p class="muted">调度处理当前桌面角色；每个范围最多20个主题。仅处理开启后新增或更新且仍有效的摘要，不自动扫描旧聊天。在「长期情景记忆」为某个私聊单独开启相处反思，并开启经历摘要后，也可以从开启后的新交流里反思自己的回应。私聊经历仍只在原会话使用。每次最多3份同范围资料，允许不形成新观点；失败也计入每日额度，不重试。沿用原空闲调度，单次生成限时30秒；后台任务仍占用现有模型连接。关闭不清空历史，暂停某个观点后不再用于回复。私聊和群聊观点只在原会话使用，公共兴趣阅读形成的观点沿原公共阅读范围使用。</p><div id="reflection-runs" class="muted"></div><div id="reflection-entries" class="memory-list"></div></div>`
reflectionPanel.querySelector('#reflection-entries').insertAdjacentHTML('beforebegin',`
 <h3>观点选读记录</h3>
 <form id="reflection-history-form" hidden>
  <label>搜索选读<input id="reflection-history-q" type="search" maxlength="100" placeholder="主题、问题或文章标题"></label>
  <label>最近一次结果<select id="reflection-history-filter">
   <option value="all">全部</option><option value="saved">已保存</option>
   <option value="unavailable">网页暂不可读</option><option value="no_new">没有新资料</option>
   <option value="failed">失败或中断</option><option value="pending">等待或处理中</option>
  </select></label>
  <button type="submit" class="secondary">搜索</button>
  <button type="button" class="secondary" id="reflection-history-clear">清除筛选</button>
 </form>
 <p id="reflection-history-status" class="muted" role="status"></p>
 <div id="reflection-explorations" class="memory-list"></div>
 <button type="button" class="secondary" id="reflection-history-more" hidden>加载更早记录</button>`)
$('reading-content').append(reflectionPanel)
function reflectionControls(){
 const unavailable=reflectionState.busy||reflectionHistory.loading||readingState.busy||readingState.loading||reflectionState.role!==readingState.role
 const disabled=unavailable||!reflectionState.data
 reflectionPanel.querySelectorAll('input,select,button').forEach(n=>n.disabled=disabled)
 $('reflection-fields').disabled=disabled
 $('reflection-reload').disabled=unavailable||!readingState.role
 $('reflection-history-more').disabled=disabled||!reflectionHistory.page?.has_more
  ||$('reflection-history-q').value.trim()!==reflectionHistory.q||$('reflection-history-filter').value!==reflectionHistory.status
}
function resetReflection(){
 ++reflectionState.request;reflectionState.role='';reflectionState.data=null;reflectionState.busy=false;reflectionState.draft=false
 Object.assign(reflectionHistory,{entries:[],page:null,q:'',status:'all',request:reflectionHistory.request+1,loading:false,error:''})
 $('reflection-history-q').value='';$('reflection-history-filter').value='all'
 $('reflection-entries').replaceChildren();text('reflection-runs','');text('reflection-status','正在读取反思设置…')
 renderExplorations();reflectionControls()
}
const explorationStates={saved:'已保存新阅读',cancelled:'原观点、订阅或运行条件变化，已取消',unavailable:'内容暂不可读',checking:'正在查找资料',generating:'正在写感想',failed:'本次失败',budget:'额度已用完',no_new:'没有新资料',interrupted:'处理被中断',retry_queued:'等空闲且有阅读额度'}
const explorationCoverage={article:'文章正文',metadata:'仅视频标题或简介',subtitles:'视频字幕',local_asr:'本地音频转写',video_frames:'视频抽帧',search_excerpt:'仅搜索摘录'}
function explorationDetails(data){
 const details=node('details','');details.append(node('summary','','查看选读详情'))
 if(!data){details.append(node('p','','这条记录尚无详细查询记录。'));return details}
 const stages={preflight:'开始前检查',feed:'读取 RSS 订阅',search:'搜索',supplemental_search:'同平台补搜',reading:'筛选和读取网页',generation:'生成感想',save:'保存',done:'已完成'}
 const reasons={verification_required:'页面要求验证',verification_in_progress:'验证窗口正在使用',verification_session_invalid:'验证会话不可用',verification_session_changed:'验证会话已更新',dynamic_no_article:'渲染后没有取得正文',render_failed:'页面渲染失败或超时',browser_unavailable:'本地浏览器不可用',
  maintenance:'小黑盒返回「该功能正在维护中」',no_body:'网页已返回，未提取到正文',no_title:'网页缺少可确认的标题',timeout:'请求网页超时',connection_error:'网页连接失败',unreadable_response:'未收到可读取的网页响应',http_error:'网页返回错误',cross_platform_redirect:'跳转到其他平台',
  gallery_without_pictures:'这篇是纯图帖，这次没有读到图片'}
 details.append(node('p','','处理进度　'+(stages[data.stage]||data.stage)))
 if(data.followup)details.append(node('p','muted','这次在下一轮订阅中放宽搜索词，继续查原来的问题。'))
 if(data.feed_state)details.append(node('p','','RSS · '+(readingSearchStates[data.feed_state]||data.feed_state)))
 for(const [label,query] of [['实际查询词',data],['同平台补搜',data.supplemental_search]]){
  if(!query)continue
  if(query.searches?.length){
   details.append(...readingSearchRows(query.searches))
  }else if(!data.own_project||query.search_state){
   details.append(node('p','',(data.feed_state?'订阅筛选词':label)+'　'+query.query))
  }
  if(query.search_state)details.append(node('p','','搜索结果　'+(readingSearchStates[query.search_state]||query.search_state)+'，返回 '+query.source_count+' 条'))
  for(const attempt of query.attempts){
   const row=node('p',''),href=readingSourceLink(attempt.url)
   if(href){const link=node('a','','打开该网页');link.href=href;link.title=href;link.target='_blank';link.rel='noopener noreferrer';row.append(link)}
   let status=reasons[attempt.reason]||'未取得可用内容'
   if(attempt.state==='ready')status=explorationCoverage[attempt.kind]||'取得资料'
   else if(attempt.state==='started')status='读取未完成'
   else if(attempt.reason==='http_error'&&Number.isInteger(attempt.http_status))status='网页返回 HTTP '+attempt.http_status
   row.append(node('span','',' · '+status));details.append(row)
  }
  if(query.search_state&&!query.attempts.length)details.append(node('p','','没有尝试读取网页。'))
  const excluded=readingSkipSummary(query.skipped)
  if(excluded)details.append(node('p','','跳过　'+excluded))
  if(query.timed_out)details.append(node('p','','本次补搜或读取已超时。'))
 }
 if(data.evidence)details.append(node('p','','本次采用　'+(explorationCoverage[data.evidence]||data.evidence)))
 return details
}
function explorationSource(run){
 const title=node('p','',run.title)
 const href=run.url&&readingSourceLink(run.url)
 if(href){const link=node('a','',run.title);link.href=href;link.target='_blank';link.rel='noopener noreferrer';title.replaceChildren(link)}
 const coverage=explorationCoverage[run.kind]
 if(coverage)title.append(node('span','muted',' · '+coverage))
 return title
}
function renderExplorations(){
 const history=reflectionHistory,supported=!!reflectionState.data?.exploration_history
 const list=$('reflection-explorations')
 const expanded=new Map([...list.children].map(card=>[card.dataset.runId,[...card.querySelectorAll('details')].map(detail=>detail.open)]))
 $('reflection-history-form').hidden=!supported
 $('reflection-history-more').hidden=!supported||!history.page?.has_more
 text('reflection-history-status',!reflectionState.data?'':history.loading?'正在读取本地选读记录…':
  history.error||(supported&&history.page?'已加载 '+history.entries.length+' / '+history.page.total+' 条': ''))
 const role=reflectionState.role
 const cards=history.entries.map(run=>{
  const box=node('article','memory-entry')
  box.dataset.runId=run.run_id
  box.append(node('p','',date(run.started_at)+' · '+run.selected_topic+' · '+run.question+' · '+(explorationStates[run.state]||run.state)))
  if(run.title)box.append(explorationSource(run))
  box.append(explorationDetails(run.diagnostics))
  if(run.retry){
   box.append(node('p','','手动重试 · '+(explorationStates[run.retry.state]||run.retry.state)))
   if(run.retry.title)box.append(explorationSource(run.retry))
   if(run.retry.diagnostics)box.append(explorationDetails(run.retry.diagnostics))
  }else if(run.can_retry){
   const retry=node('button','secondary','重试这个问题');retry.type='button'
   retry.addEventListener('click',()=>{if(role===reflectionState.role)void guard(()=>reflectionAction('retry',{run_id:run.run_id}))})
   box.append(retry)
  }
  const open=expanded.get(run.run_id)
  if(open)box.querySelectorAll('details').forEach((detail,index)=>{detail.open=!!open[index]})
  return box
 })
 if(!cards.length&&reflectionState.data&&!history.loading&&!history.error)cards.push(node('p','empty','没有符合条件的选读记录。'))
 list.replaceChildren(...cards)
}
function reflectionQuote(source){
 const speaker={friend:'好友当时说',character:'角色当时说',both:'双方都说过'}[source.speaker]||'依据'
 return node('blockquote','quoted-message',speaker+'：'+source.quote)
}

function renderReflection(){
 const d=reflectionState.data;if(!d)return
 if(!reflectionState.draft){$('reflection-enabled').checked=d.enabled;$('reflection-limit').value=String(d.daily_limit);$('reflection-interval').value=String(d.interval_minutes);reflectionState.revision=d.revision}
 text('reflection-status',(d.enabled?'后台反思已开启':'后台反思未开启')+' · 今日已用 '+d.used_today+'/'+d.daily_limit+' 次 · 观点 '+d.entries.length+' 条 · 下一次最早 '+date(d.next_at))
 const runLabels={saved:'整理完成（可以没有新增观点）',failed:'本次失败，不自动重试',cancelled:'有新消息或条件变化，已停下',yielded:'先回复了新消息，合适时可再看一次资料',deferred:'开始前让出了空闲时段',interrupted:'任务被中断，不自动重试',generating:'已开始／若进程中断则不重放'}
 text('reflection-runs',d.runs.map(r=>date(r.started_at)+' '+(runLabels[r.state]||r.state)).join('；'))
 renderExplorations()
 const role=reflectionState.role
 $('reflection-entries').replaceChildren(...d.entries.map(item=>{
  const box=node('article','memory-entry');box.append(node('strong','',item.topic+' · '+(item.blocked?'已暂停':!item.source_available?'来源失效，停止引用':({tentative:'初步看法',sustained:'持续看法',retired:'已放下'}[item.state]||item.state))),node('p','',item.stance),node('p','',item.reason),node('p','muted',(item.scope||'公共阅读')+' · 第'+item.revision+'版 · '+date(item.created_at)))
  if(item.exploration?.kind==='experience_question'){
   box.append(node('p','','她还在想：'+item.exploration.question),node('p','muted','她想留意：'+item.exploration.change_if))
   if(item.waiting_reading)box.append(node('p','muted','想等合适的时候从「'+item.waiting_reading+'」找线索。'))
   if(item.archived_reading_plan)box.append(node('p','muted','这是从备份带回的选读打算，目前搁置。'))
  }else if(item.exploration){
   box.append(node('p','','下一步想了解：'+item.exploration.question),node('p','muted','选读主题：'+item.exploration.topic+' · 摘要线索：'+item.exploration.terms.join('、')))
   if(item.exploration.change_if)box.append(node('p','muted','可能让我改主意的证据　'+item.exploration.change_if))
  }
  if(item.peer_pauses)box.append(node('p','muted','已在 '+item.peer_pauses+' 个私聊暂停引用'))
  const sources=node('details',''),summary=node('summary','','来源与依据');sources.append(summary)
  for(const source of item.sources){sources.append(node('p','',source.date+' · '+source.coverage),reflectionQuote(source));for(const url of source.urls){const href=readingSourceLink(url);if(href){const a=node('a','','打开来源');a.href=href;a.target='_blank';a.rel='noopener noreferrer';sources.append(a)}}}
  const history=node('details','');history.append(node('summary','','查看修订历史'))
  for(const row of item.history){
   history.append(node('p','','第'+row.revision+'版 · '+date(row.created_at)+' · '+row.stance),node('p','muted',row.reason))
   if(row.open_question)history.append(node('p','muted','当时还在想：'+row.open_question.question))
   for(const exchange of row.exchanges||[])history.append(node('p','muted',exchange.date),reflectionQuote(exchange))
  }
  const button=node('button','secondary',item.blocked?'恢复这个观点':'暂停这个观点');button.type='button';button.addEventListener('click',()=>{if(role===reflectionState.role)void guard(()=>reflectionAction('pause',{id:item.id,revision:item.revision,blocked:!item.blocked}))})
  box.append(sources,history,button);return box
 }))
 if(!d.entries.length)$('reflection-entries').append(node('p','empty','还没有形成看法。她可以等到读到新资料，或遇到值得回想的交流，再决定要不要记下一点想法。'))
 reflectionControls()
}
async function loadExplorationHistory({more=false,q=$('reflection-history-q').value.trim(),status=$('reflection-history-filter').value}={}){
 const history=reflectionHistory,role=reflectionState.role,request=++history.request
 const params=new URLSearchParams({character_id:role,q,status})
 if(more)params.set('before',history.page.next_before)
 else{history.entries=[];history.page=null}
 Object.assign(history,{q,status,loading:true,error:''});renderExplorations();reflectionControls()
 const current=()=>request===history.request&&role===reflectionState.role&&role===readingState.role
 try{
  const page=await api('reflection-history?'+params)
  if(current()){history.page=page;history.entries=more?[...history.entries,...page.entries]:page.entries}
 }catch(error){if(current())history.error='读取选读历史失败。'+error.message}
 finally{if(current()){history.loading=false;renderExplorations();reflectionControls()}}
}
async function applyReflection(data){
 const history=reflectionHistory
 reflectionState.data=data
 ++history.request;history.loading=false;history.error=''
 const filtered=data.exploration_history&&(history.q||history.status!=='all')
 if(!filtered){history.entries=data.explorations||[];history.page=data.exploration_history||null}
 renderReflection()
 if(filtered)await loadExplorationHistory({q:history.q,status:history.status})
}
async function loadReflection(role){
 if(!role)return
 if(role!==reflectionState.role){resetReflection();reflectionState.role=role}
 const request=++reflectionState.request;reflectionState.busy=true;reflectionControls()
 try{const data=await api('reflection?'+new URLSearchParams({character_id:role}));if(request!==reflectionState.request||role!==readingState.role)return;await applyReflection(data)}
 finally{if(request===reflectionState.request){reflectionState.busy=false;reflectionControls()}}
}
async function reflectionAction(operation,fields){
 if(reflectionState.busy||!reflectionState.data)return
 const request=++reflectionState.request,role=reflectionState.role;reflectionState.busy=true;reflectionControls()
 try{const data=await api('reflection',{character_id:role,operation,...fields});if(request!==reflectionState.request||role!==readingState.role)return;if(operation==='configure')reflectionState.draft=false;await applyReflection(data);if(request===reflectionState.request)notify(operation==='retry'?'已排入选读队列，稍后可刷新观点查看结果':'反思设置与观点状态已更新')}
 catch(error){if(request===reflectionState.request){reflectionState.data=null;reflectionState.draft=false}throw error}
 finally{if(request===reflectionState.request){reflectionState.busy=false;reflectionControls()}}
}
for(const id of ['reflection-enabled','reflection-limit','reflection-interval'])$(id).addEventListener('input',()=>{reflectionState.draft=true})
$('reflection-save').addEventListener('click',()=>void guard(()=>reflectionAction('configure',{revision:reflectionState.revision,enabled:$('reflection-enabled').checked,daily_limit:Number($('reflection-limit').value),interval_minutes:Number($('reflection-interval').value)})))
$('reflection-reload').addEventListener('click',()=>{reflectionState.draft=false;void guard(()=>loadReflection(readingState.role))})
$('reflection-history-form').addEventListener('submit',event=>{
 event.preventDefault()
 if(!event.currentTarget.querySelector('button[type=submit]').disabled)void loadExplorationHistory()
})
$('reflection-history-clear').addEventListener('click',()=>{
 $('reflection-history-q').value='';$('reflection-history-filter').value='all';void loadExplorationHistory()
})
$('reflection-history-more').addEventListener('click',()=>void loadExplorationHistory({more:true,q:reflectionHistory.q,status:reflectionHistory.status}))
$('reflection-history-q').addEventListener('input',reflectionControls)
$('reflection-history-filter').addEventListener('change',reflectionControls)
