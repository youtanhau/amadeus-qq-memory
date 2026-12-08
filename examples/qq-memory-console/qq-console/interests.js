"use strict"
const interestsState={role:'',data:null,request:0,busy:false,draft:false,formRevision:0}
const interestLabels={follow:'关注',curious:'好奇探索',drop:'角色已放下',paused:'手动暂停'}
const interestPanel=node('details','card reading-module');interestPanel.id='interests-panel'
interestPanel.innerHTML=`<summary>角色自己的兴趣与知识</summary><div class="reading-module-content"><p>从上方兴趣订阅出发，角色会在实际读到的正文、视频线索、标签和少量公开评论中选择关注、好奇或放下相关主题。自己的兴趣与用户的交流偏好分开。</p><fieldset id="interests-fields" disabled><label class="toggle"><input id="interests-enabled" type="checkbox">允许兴趣自主扩展与知识积累</label><label>此角色每天阅读模型调用总上限<input id="interests-limit" type="number" min="1" max="12" value="6"></label><button id="interests-save" class="primary" type="button">保存兴趣设置</button></fieldset><button id="interests-reload" class="secondary" type="button">重新读取兴趣</button><p id="interests-status" role="status">请选择角色。</p><p class="muted">新主题在原订阅的检查频率和单订阅额度内轮换，并受上方角色总上限限制；失败的模型尝试也计数。兴趣判断、知识摘要与阅读感想一次生成，不另开分类模型。当前订阅有12个发现名额，最多探索两层。旧订阅主题仍可查看，不占发现名额。角色已放下且没有后续发现的主题可以腾出名额。手动暂停的兴趣可在这里恢复。</p><p class="muted">只取得搜索片段或视频简介时会明确标注；评论是探索线索，不是已核实的知识。知识摘要可在下方阅读记录中搜索。关闭此开关回到原订阅读，保留已有知识；主动分享沿用“主动私聊”的独立开关、空闲时间、联系窗口和每日额度，也可以选择沉默。</p><h3>探索起点</h3><div id="interests-roots" class="memory-list"></div><h3>发现与判断</h3><div id="interests-items" class="memory-list"></div></div>`
$('reading-content').append(interestPanel)
function interestsControls(){const disabled=interestsState.busy||!interestsState.data||readingState.busy||readingState.loading||interestsState.role!==readingState.role;$('interests-fields').disabled=disabled;interestPanel.querySelectorAll('[data-interest-state]').forEach(el=>{el.disabled=disabled})}
function resetInterests(){++interestsState.request;interestsState.data=null;interestsState.busy=false;interestsState.draft=false;$('interests-roots').replaceChildren();$('interests-items').replaceChildren();text('interests-status','正在读取此角色兴趣…');interestsControls()}
function renderInterests(){
 const d=interestsState.data;if(!d)return
 if(!interestsState.draft){$('interests-enabled').checked=d.enabled;$('interests-limit').value=String(d.daily_limit);interestsState.formRevision=d.revision}
 const current=d.items.filter(item=>item.subscription_state!=='changed'&&item.subscription_state!=='removed').length
 const historical=d.items.length-current
 const capacity=current>d.max_items?'当前发现 '+current+' 条，暂缓收录新兴趣':'当前发现 '+current+'/'+d.max_items
 text('interests-status',(d.enabled?'自主探索已开启':'自主探索未开启')+' · 今日已用 '+d.used_today+'/'+d.daily_limit+' 次阅读模型调用 · '+capacity+(historical?' · 旧兴趣 '+historical+' 条':''))
 $('interests-roots').replaceChildren(...d.roots.map(root=>node('p','',root.query+' · '+(readingPlatforms[root.platform]||root.platform)+' · '+(root.enabled?'订阅开启':'订阅暂停')+' · 每'+root.interval_minutes+'分钟检查／每天最多'+root.daily_limit+'次')))
 if(!d.roots.length)$('interests-roots').append(node('p','empty','先在上方添加一个兴趣订阅作为探索起点。'))
 const role=interestsState.role
 $('interests-items').replaceChildren(...d.items.map(item=>{
  const box=node('article','memory-entry'),root=d.roots.find(r=>r.id===item.root_id),parent=d.items.find(r=>r.id===item.parent_id)
  const source=item.seed_query||(item.subscription_state==='changed'?'旧订阅主题':item.subscription_state==='removed'?'已删除的订阅':root?.query||'旧兴趣种子')
  const status={changed:'订阅主题已更改',removed:'原订阅已删除',paused:'原订阅已暂停'}[item.subscription_state]
  box.append(node('strong','',item.topic+' · '+interestLabels[item.state]+(status?' · '+status:'')),node('p','',item.reason),node('p','muted','来自：'+(parent?.topic||source)+' · '+item.depth+'层 · '+({content:'内容',tag:'标签',comment:'公开评论'}[item.source_kind]||'公开内容')),node('p','muted','发现原话：'+item.source_quote))
  const href=readingSourceLink(item.source_url);if(href){const link=node('a','','查看发现来源');link.href=href;link.target='_blank';link.rel='noopener noreferrer';box.append(link)}
  const actions=node('div','binding-actions')
  for(const [value,label] of item.blocked?[['curious','恢复探索']]:[['follow','设为关注'],['curious','设为好奇'],['paused','暂停这个兴趣']]){
   if(value===item.state)continue
   const b=node('button','secondary',label);b.type='button';b.dataset.interestState=value;b.addEventListener('click',()=>{if(role===interestsState.role)void guard(()=>interestAction('state',{id:item.id,revision:item.revision,state:value}))});actions.append(b)
  }
  box.append(actions);return box
 }))
 if(!d.items.length)$('interests-items').append(node('p','empty','尚无新的兴趣发现。成功阅读后，角色会根据实际证据决定是否增加主题。'))
 interestsControls()
}
async function loadInterests(role){
 if(interestsState.busy&&interestsState.role===role)return
 if(role!==interestsState.role){resetInterests();interestsState.role=role}
 const request=++interestsState.request;interestsState.busy=true;interestsControls()
 try{const data=await api('interests?'+new URLSearchParams({character_id:role}));if(request!==interestsState.request||role!==readingState.role)return;interestsState.data=data;renderInterests()}
 finally{if(request===interestsState.request){interestsState.busy=false;interestsControls()}}
}
async function interestAction(operation,fields){
 if(interestsState.busy||!interestsState.data)return
 const request=++interestsState.request,role=interestsState.role;interestsState.busy=true;interestsControls()
 try{const data=await api('interests',{character_id:role,operation,...fields});if(request!==interestsState.request)return
  interestsState.data=data;if(operation==='configure')interestsState.draft=false;renderInterests();notify(operation==='configure'?'角色兴趣设置已保存':operation==='state'?'兴趣状态已更新':'该条知识已停止引用，保留原阅读记录')
  if(operation==='forget_knowledge'&&readingState.role===role)await readingHistoryRead()
 }catch(error){if(request===interestsState.request){interestsState.data=null;interestsState.draft=false}throw error}
 finally{if(request===interestsState.request){interestsState.busy=false;interestsControls()}}
}
$('interests-enabled').addEventListener('change',()=>{interestsState.draft=true})
$('interests-limit').addEventListener('input',()=>{interestsState.draft=true})
$('interests-save').addEventListener('click',()=>void guard(()=>interestAction('configure',{enabled:$('interests-enabled').checked,daily_limit:Number($('interests-limit').value),revision:interestsState.formRevision})))
$('interests-reload').addEventListener('click',()=>{interestsState.draft=false;void guard(()=>loadInterests(readingState.role))})
