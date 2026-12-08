"use strict"
const affectState={scope:'',data:null,busy:false,request:0,draft:false,formRevision:0}
const affectView=node('section','view');affectView.id='view-affect';affectView.hidden=true
affectView.innerHTML=`<article class="card"><h2>情绪与相处状态</h2><p>让同一角色对同一人的表达在几轮交流中自然延续。心情会随时间缓和，熟悉节奏从开启后的有效交流逐步累积。它是角色的表达参考，当前话题与角色性格仍优先。</p><label>管理哪个会话<select id="affect-scope"></select></label><p id="affect-role" class="muted"></p><fieldset id="affect-controls" disabled><legend>此会话的连续表达</legend><label class="toggle"><input id="affect-enabled" type="checkbox">启用情绪与相处连续性（默认关闭）</label><div class="binding-actions"><button id="affect-save" type="button" class="primary">保存开关</button><button id="affect-reload" type="button" class="secondary">重新读取</button></div></fieldset><p id="affect-status" role="status"></p><p class="muted">不增加独立情绪判断请求，仍使用正常角色回复已有的第一个情绪标签。仅确认送达的回复累积状态，未发送、失败、静默和本地指令不会累积；没有标签时不猜测心情。关闭后保留记录，之后重新开启可继续。</p></article>
<article class="card"><h2>最近的相处状态</h2><p class="muted">私聊、不同群、不同角色分别保存；群内每位成员也独立，多人混合批次不归给某一个人，忽略名单中的成员不自动累积。熟悉程度只表示交流节奏，不能代替实际记忆、信任或关系承诺。</p><p class="muted">一般情绪每30分钟减弱一档，思考／认真每10分钟，惊讶约5分钟回稳；离开一段时间不会减少熟悉记录。“恢复平静”保留交流计数；“重新累积相处”将此人的计数归零，原聊天和记忆仍保留。重置后没有新的参与交流或状态变更时，可撤销。</p><div id="affect-states" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(affectView,document.querySelector('main>footer'))
function affectTarget(){const [kind,bot_id,target]=affectState.scope.split(':');return {route:kind==='group'?'group-affect':'affect',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function affectControls(){
 const disabled=affectState.busy||!affectState.data||state.overview?.capabilities?.affect_continuity!==true
 $('affect-controls').disabled=disabled;$('affect-scope').disabled=affectState.busy
 affectView.querySelectorAll('[data-affect-action]').forEach(button=>{button.disabled=disabled})
 if(typeof interactionControls==='function')interactionControls()
}
function renderAffect(){
 const data=affectState.data;if(!data)return
 if(!affectState.draft){$('affect-enabled').checked=data.enabled;affectState.formRevision=data.revision}
 text('affect-role',(data.character_name||role(data.character_id))+' · '+(data.kind==='group'?'群内按成员独立保存':'此好友独立保存'))
 text('affect-status',(data.enabled?'已开启':'未开启')+' · 读取于 '+date(data.sampled_at)+(affectState.draft?' · 有未保存开关，自动刷新保留你的选择。':''))
 $('affect-states').replaceChildren(...data.states.map(entry=>{
  const card=node('article','memory-entry');card.append(node('strong','',(data.kind==='group'?'群成员 QQ '+entry.member_id:'这位好友')+' · '+entry.mood+' · '+entry.strength),node('p','','相处节奏：'+entry.familiarity),node('p','muted','已参与的确认回复 '+entry.confirmed_replies+' 批 · 上次确认／调整 '+date(entry.updated_at)))
  const actions=node('div','binding-actions')
  for(const [mode,label] of [['calm','恢复平静'],['restart','重新累积相处']]){
   const button=node('button','secondary',label);button.type='button';button.dataset.affectAction=mode
   button.addEventListener('click',()=>void affectAction('reset',{member_id:entry.member_id,revision:entry.revision,mode}));actions.append(button)
  }
  if(entry.undo_reset){
   const undo=node('button','secondary','撤销这次重置');undo.type='button';undo.dataset.affectAction='undo'
   undo.addEventListener('click',()=>void affectAction('undo',{member_id:entry.member_id,revision:entry.revision,reset_id:entry.undo_reset.id}));actions.append(undo)
  }
  card.append(actions);return card
 }))
 if(!data.states.length)$('affect-states').append(node('p','empty','尚无相处记录。开启后，从之后确认送达的普通角色回复开始累积；旧历史不会自动换算成熟悉程度。'))
 affectControls()
}
async function loadAffectScope(poll=false){
 if(affectState.busy)return
 const request=++affectState.request,target=affectTarget()
 if(!poll){affectState.draft=false;affectState.data=null;affectState.busy=true;affectControls();if(typeof resetInteraction==='function')resetInteraction()}
 try{const data=await api(target.route+'?'+new URLSearchParams(target.fields));if(request===affectState.request){if(affectState.data&&affectState.data.character_id!==data.character_id){affectState.draft=false;notify('会话角色已变化，已读取新角色的状态；旧开关草稿未应用')}affectState.data=data;renderAffect();if(typeof loadInteractionScope==='function')await loadInteractionScope(affectState.scope,data.character_id,poll)}}
 finally{if(!poll&&request===affectState.request){affectState.busy=false;affectControls()}}
}
async function loadAffect(){
 if(affectState.busy)return
 if(state.overview?.capabilities?.affect_continuity!==true){text('affect-status','后台尚未加载连续相处状态，新版加载后刷新控制台即可。');affectControls();return}
 const [privateData,groupData]=await Promise.all([api('conversations'),api('group-overview')]),seen=new Set(),options=[]
 for(const entry of privateData.conversations){const key='private:'+entry.bot_id+':'+entry.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+entry.user_id,key))}}
 const bot=state.overview.gateway.botId
 if(bot)for(const id of groupData.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('affect-scope').replaceChildren(...options)
 if(!seen.has(affectState.scope))affectState.scope=options[0]?.value||''
 $('affect-scope').value=affectState.scope
 if(!affectState.scope){text('affect-status','请先建立好友会话或添加群白名单。');affectControls();return}
 await loadAffectScope()
}
async function affectAction(operation,fields){
 if(affectState.busy||!affectState.data)return
 const target=affectTarget(),request=++affectState.request,character_id=affectState.data.character_id
 affectState.busy=true;affectControls()
 try{await guard(async()=>{
  const data=await api(target.route,{...target.fields,character_id,operation,...fields})
  if(request!==affectState.request)return
  affectState.data=data;if(operation==='configure')affectState.draft=false;renderAffect()
  notify(operation==='configure'?'连续表达开关已保存':operation==='undo'?'已恢复重置前的状态，原聊天保留':'相处状态已调整，原聊天与记忆保留')
 })}finally{affectState.busy=false;affectControls()}
}
$('affect-enabled').addEventListener('change',()=>{affectState.draft=true})
$('affect-scope').addEventListener('change',()=>{affectState.scope=$('affect-scope').value;void guard(()=>loadAffectScope())})
$('affect-save').addEventListener('click',()=>void affectAction('configure',{enabled:$('affect-enabled').checked,revision:affectState.formRevision}))
$('affect-reload').addEventListener('click',()=>void guard(()=>loadAffectScope()))
