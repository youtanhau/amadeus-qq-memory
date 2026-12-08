"use strict"
const interactionState={scope:'',role:'',data:null,busy:false,request:0,draft:false,formRevision:0}
const interactionPanel=node('article','card');interactionPanel.id='interaction-panel'
interactionPanel.innerHTML=`<h2>交流偏好</h2><p>她会先理解你是在分享、吐槽、求建议还是开玩笑，再选择合适的回应。你清楚表达长期交流习惯或偏好时，她会随正常回复自行判断并记录，无需特意说“记住”；“这次先别给建议”只影响本次回答。</p><fieldset id="interaction-fields" disabled><label class="toggle"><input id="interaction-enabled" type="checkbox">自动记住并使用长期交流偏好（默认开启）</label><div class="binding-actions"><button id="interaction-save" class="primary" type="button">保存偏好开关</button></div></fieldset><button id="interaction-reload" class="secondary" type="button">重新读取偏好</button><p id="interaction-status" role="status">请选择上方的好友或群。</p><p class="muted">例如：“我不喜欢聊天时被连续追问”，或“以后我吐槽游戏时，先陪我聊，等我问再给攻略。”同类新反馈更新旧偏好，每次最多一类。每个人、每个群和角色分别保存，当前明确要求优先。</p><p class="muted">长期反馈需单条纯文字。群内需原生 @ 角色，多人合并与忽略成员不学习。回复确认送达后才保存，可随时删除。关闭后停止学习和使用已有偏好。</p><p id="interaction-share-hint" class="muted" hidden>私聊时可以说“多给我分享角色玩法，剧情合集少一点”，也可以引用她已送达的分享回复。她会在下次挑内容时参考。</p><div id="interaction-list" class="memory-list"></div>`
affectView.append(interactionPanel)
function interactionTarget(){const [kind,bot_id,target]=interactionState.scope.split(':');return {route:kind==='group'?'group-interaction':'interaction',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function interactionControls(){const disabled=interactionState.busy||!interactionState.data||affectState.busy||interactionState.scope!==affectState.scope;$('interaction-fields').disabled=disabled;interactionPanel.querySelectorAll('[data-interaction-remove]').forEach(b=>{b.disabled=disabled})}
function resetInteraction(){++interactionState.request;interactionState.data=null;interactionState.busy=false;interactionState.draft=false;$('interaction-enabled').checked=false;$('interaction-list').replaceChildren();text('interaction-status','正在读取此会话的交流偏好…');interactionControls()}
function renderInteraction(){
 const data=interactionState.data;if(!data)return
 $('interaction-share-hint').hidden=!data.slots?.sharing
 if(!interactionState.draft){$('interaction-enabled').checked=data.enabled;interactionState.formRevision=data.revision}
 text('interaction-status',data.character_name+' · '+(data.enabled?'交流偏好已开启':'交流偏好未开启')+(interactionState.draft?' · 有未保存开关':''))
 const scope=interactionState.scope
 $('interaction-list').replaceChildren(...data.entries.map(entry=>{
  const box=node('article','memory-entry');box.append(node('strong','',(data.kind==='group'?'群成员 '+entry.member_id+' · ':'')+data.slots[entry.slot]),node('p','',entry.text),node('p','muted','本人原话：'+entry.source_quote),node('small','muted','更新于 '+date(entry.updated_at)))
  const remove=node('button','secondary','删除这条偏好');remove.type='button';remove.dataset.interactionRemove='yes';remove.addEventListener('click',()=>{if(scope===interactionState.scope)void guard(()=>interactionAction('remove',{member_id:entry.member_id,slot:entry.slot,revision:entry.revision}))});box.append(remove);return box
 }))
 if(!data.entries.length)$('interaction-list').append(node('p','empty','暂无已确认的交流偏好。默认自动学习之后明确表达的长期习惯或反馈，不从旧聊天猜测；已经手动关闭的会话保留关闭。'))
 interactionControls()
}
async function loadInteractionScope(scope,role,poll=false){
 if(state.overview?.capabilities?.interaction_preferences!==true){text('interaction-status','后台尚未加载交流偏好，加载新版后重新读取。');return}
 if(interactionState.busy&&scope===interactionState.scope&&role===interactionState.role)return
 if(!poll)interactionState.draft=false
 if(scope!==interactionState.scope||role!==interactionState.role){resetInteraction();interactionState.scope=scope;interactionState.role=role}
 const request=++interactionState.request,target=interactionTarget();interactionState.busy=true;interactionControls()
 try{const data=await api(target.route+'?'+new URLSearchParams(target.fields));if(request!==interactionState.request||scope!==affectState.scope)return
  if(data.character_id!==role){resetInteraction();text('interaction-status','角色已变化，请重新读取上方会话。');return}
  interactionState.data=data;renderInteraction()
 }finally{if(request===interactionState.request){interactionState.busy=false;interactionControls()}}
}
async function interactionAction(operation,fields){
 if(interactionState.busy||!interactionState.data)return
 const request=++interactionState.request,target=interactionTarget(),role=interactionState.data.character_id
 interactionState.busy=true;interactionControls()
 try{const data=await api(target.route,{...target.fields,character_id:role,operation,...fields});if(request!==interactionState.request)return
  interactionState.data=data;if(operation==='configure')interactionState.draft=false;renderInteraction();notify(operation==='configure'?'交流偏好开关已保存':'已删除这条偏好')
 }catch(error){if(request===interactionState.request){interactionState.data=null;interactionState.draft=false;text('interaction-status','保存未完成，请重新读取后操作。')}throw error}
 finally{if(request===interactionState.request){interactionState.busy=false;interactionControls()}}
}
$('interaction-enabled').addEventListener('change',()=>{interactionState.draft=true})
$('interaction-save').addEventListener('click',()=>void guard(()=>interactionAction('configure',{revision:interactionState.formRevision,enabled:$('interaction-enabled').checked})))
$('interaction-reload').addEventListener('click',()=>void guard(()=>loadInteractionScope(affectState.scope,affectState.data.character_id)))
