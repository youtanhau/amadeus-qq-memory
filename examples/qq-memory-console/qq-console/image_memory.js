"use strict"
const imageMemoryState={scope:'',data:null,busy:false,request:0,query:''}
const imageMemoryView=node('section','view');imageMemoryView.id='view-image-memory';imageMemoryView.hidden=true
imageMemoryView.innerHTML=`<article class="card"><h2>图片内容记忆</h2><p>记住你发过的截图或照片中的重要画面和可见文字，以后可以按意思找回。这里保存的是文字描述，不另存原图；它与表情收藏、个人记忆和视频记忆分别管理。</p><label>管理哪个会话<select id="image-memory-scope"></select></label><p id="image-memory-role" class="muted"></p><fieldset id="image-memory-settings" disabled><legend>此会话与角色的图片记忆</legend><label class="toggle"><input id="image-memory-capture" type="checkbox">从之后收到的新图片整理文字记忆（默认关闭）</label><label class="toggle"><input id="image-memory-recall" type="checkbox">允许角色按话题回忆已有图片记录（默认关闭）</label><div class="binding-actions"><button id="image-memory-save" class="primary" type="button">保存开关</button><button id="image-memory-reload" class="secondary" type="button">重新读取</button></div></fieldset><p id="image-memory-status" role="status"></p><p class="muted">私聊、不同群、不同角色分别保存。群内仅保存在本群，被忽略的成员不自动新增或参与回忆。仍需原识图开关与正常回复；群静默、下载失败、视频或外部页面不新增图片记忆。不会回扫旧消息。</p><p class="muted">保存复用当次识图，不增加独立分类请求；额外生成摘要会增加输出和等待时间。回忆使用本地文字检索，再多生成一次最终回答，使用正常聊天额度。只在QQ原生@的单条群文字或正常私聊文字中自主回忆，不持续读屏或重新下载原图。</p></article>
<article class="card"><h2>本地回忆预览</h2><p class="muted">使用已安装的CPU向量模型，不调用ChatGPT、不联网、不发QQ。每次补建最多128段，最多返回3张不同图片的记录；索引覆盖不足会说明。首次模型加载可能较慢。</p><form id="image-memory-search"><label>回忆话题<input id="image-memory-query" maxlength="100" required placeholder="例如：我之前发的那张猫的照片"></label><div class="binding-actions"><button id="image-memory-search-button" type="submit" class="primary">按意思检索</button><button id="image-memory-index" type="button" class="secondary">建立／继续索引</button></div></form><p id="image-memory-result-status" role="status"></p><div id="image-memory-results" class="memory-list"></div></article>
<article class="card"><h2>保存的文字记录</h2><p class="muted">每个范围最多100条，停用记录也占容量，满后不自动删除。重发相同画面不会覆盖同一来源成员的已有编辑或重新启用停用项。描述可能误识，可手动纠正；想确认没有记下的细节时，需要重新发图。</p><form id="image-memory-filter-form" class="search"><input id="image-memory-filter" type="search" maxlength="100" aria-label="筛选图片记忆" placeholder="按标题、描述、可见文字或标签筛选"><button type="submit" class="secondary">筛选记录</button><button id="image-memory-clear-filter" type="button" class="secondary">清空筛选</button></form><p class="muted">重新读取、筛选或切换范围会丢弃未保存的开关和编辑草稿。停用不再回忆但保留记录；删除仅移除此模块的文字记录，不删除QQ聊天、其他记忆或表情，新发图片之后仍可能重新记录。</p><div id="image-memory-entries" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(imageMemoryView,document.querySelector('main>footer'))
function imageMemoryTarget(){const [kind,bot_id,target]=imageMemoryState.scope.split(':');return {route:kind==='group'?'group-image-memory':'image-memory',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function imageMemoryControls(){
 const disabled=imageMemoryState.busy||!imageMemoryState.data||state.overview?.capabilities?.image_memory!==true
 $('image-memory-settings').disabled=disabled;$('image-memory-scope').disabled=imageMemoryState.busy
 $('image-memory-search-button').disabled=disabled||!imageMemoryState.data?.recall;$('image-memory-index').disabled=disabled||!imageMemoryState.data?.recall
 $('image-memory-query').disabled=disabled
 imageMemoryView.querySelectorAll('[data-image-memory-control]').forEach(control=>{control.disabled=disabled})
}
function imageMemorySource(entry){return date(entry.created_at)+' · 原消息 #'+entry.message_id+' · 第'+entry.image_index+'张'+(imageMemoryState.data?.kind==='group'?' · QQ '+entry.source_user:'')+(entry.edited?' · 已人工修订':'')}
function imageMemoryCard(entry,manage=false){
 const box=node('article','memory-entry');box.append(node('strong','',entry.title+(manage?(entry.enabled?'':'（已停用）'):'')),node('p','muted',imageMemorySource(entry)))
 const details=node('details'),summary=node('summary','','查看文字记录');details.append(summary,node('p','',entry.summary));if(entry.visible_text)details.append(node('blockquote','quoted-message',entry.visible_text));if(entry.tags.length)details.append(node('p','muted','标签：'+entry.tags.join('、')));box.append(details)
 if(!manage)return box
 const data=imageMemoryState.data,actions=node('div','binding-actions'),edit=node('button','secondary','编辑文字'),toggle=node('button','secondary',entry.enabled?'停用':'重新启用'),remove=node('button','secondary','删除'),confirm=node('button','secondary','确认删除文字记录'),cancel=node('button','secondary','取消删除')
 for(const button of [edit,toggle,remove,confirm,cancel]){button.type='button';button.dataset.imageMemoryControl='action'}confirm.hidden=cancel.hidden=true
 toggle.addEventListener('click',()=>void imageMemoryAction('toggle',{id:entry.id,note_revision:entry.revision,revision:data.revision,enabled:!entry.enabled}))
 remove.addEventListener('click',()=>{remove.hidden=true;confirm.hidden=cancel.hidden=false});cancel.addEventListener('click',()=>{remove.hidden=false;confirm.hidden=cancel.hidden=true})
 confirm.addEventListener('click',()=>void imageMemoryAction('remove',{id:entry.id,note_revision:entry.revision,revision:data.revision}))
 const editor=node('form');editor.hidden=true;const fields={}
 for(const [key,label,max,rows] of [['title','标题',60,0],['summary','画面描述',600,4],['visible_text','明确可见的文字',500,3],['tags','标签（最多6个，用逗号分隔）',200,0]]){
  const wrapper=node('label','media-field',label),input=node(rows?'textarea':'input');if(rows)input.rows=rows;else input.type='text'
  input.maxLength=max;input.value=key==='tags'?entry.tags.join('，'):entry[key];input.dataset.imageMemoryControl='editor';if(['title','summary'].includes(key))input.required=true
  fields[key]=input;wrapper.append(input);editor.append(wrapper)
 }
 const save=node('button','primary','保存修订'),close=node('button','secondary','取消编辑');save.type='submit';close.type='button';save.dataset.imageMemoryControl=close.dataset.imageMemoryControl='action';editor.append(save,close)
 edit.addEventListener('click',()=>{editor.hidden=false});close.addEventListener('click',()=>{editor.hidden=true;for(const key of Object.keys(fields))fields[key].value=key==='tags'?entry.tags.join('，'):entry[key]})
 editor.addEventListener('submit',event=>{event.preventDefault();void imageMemoryAction('edit',{id:entry.id,note_revision:entry.revision,revision:data.revision,title:fields.title.value.trim(),summary:fields.summary.value.trim(),visible_text:fields.visible_text.value.trim(),tags:fields.tags.value.split(/[,，、\n]/).map(value=>value.trim()).filter(Boolean)})})
 actions.append(edit,toggle,remove,confirm,cancel);box.append(actions,editor);return box
}
function renderImageMemory(){
 const data=imageMemoryState.data;if(!data)return
 $('image-memory-capture').checked=data.capture;$('image-memory-recall').checked=data.recall
 text('image-memory-role',(data.character_name||role(data.character_id))+' · '+(data.kind==='group'?'本群共享文字记录，不进入其他群或私聊':'此好友独立文字记录'))
 text('image-memory-status','保存新图：'+(data.capture?'已开启':'未开启')+' · 回忆旧图：'+(data.recall?'已开启':'未开启')+' · '+data.stored+'/'+data.limit+'条 · '+data.cached+'/'+data.eligible+'段已缓存 · 模型：'+({not_loaded:'按需加载',ready:'已就绪',unavailable:'不可用'})[data.encoder_state])
 $('image-memory-entries').replaceChildren(...data.entries.map(entry=>imageMemoryCard(entry,true)))
 if(!data.entries.length)$('image-memory-entries').append(node('p','empty',imageMemoryState.query?'没有匹配的文字记录。':'尚无图片记忆。开启后仅从之后的新识图回复中按需保存。'))
 imageMemoryControls()
}
async function loadImageMemoryScope(){
 const request=++imageMemoryState.request,target=imageMemoryTarget();imageMemoryState.data=null;imageMemoryState.busy=true;imageMemoryControls()
 $('image-memory-results').replaceChildren();$('image-memory-entries').replaceChildren();text('image-memory-result-status','')
 try{const data=await api(target.route+'?'+new URLSearchParams({...target.fields,...(imageMemoryState.query?{q:imageMemoryState.query}:{})}));if(request===imageMemoryState.request){imageMemoryState.data=data;renderImageMemory()}}
 finally{if(request===imageMemoryState.request){imageMemoryState.busy=false;imageMemoryControls()}}
}
async function loadImageMemory(){
 if(imageMemoryState.busy)return
 if(state.overview?.capabilities?.image_memory!==true){text('image-memory-status','后台尚未加载图片记忆，新版加载后刷新控制台即可。');imageMemoryControls();return}
 const [privateData,groupData]=await Promise.all([api('conversations'),api('group-overview')]),seen=new Set(),options=[]
 for(const row of privateData.conversations){const key='private:'+row.bot_id+':'+row.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+row.user_id,key))}}
 const bot=state.overview.gateway.botId;if(bot)for(const id of groupData.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('image-memory-scope').replaceChildren(...options);if(!seen.has(imageMemoryState.scope))imageMemoryState.scope=options[0]?.value||'';$('image-memory-scope').value=imageMemoryState.scope
 if(!imageMemoryState.scope){text('image-memory-status','请先建立好友会话或添加群白名单。');imageMemoryControls();return}
 await loadImageMemoryScope()
}
async function imageMemoryAction(operation,fields={}){
 if(imageMemoryState.busy||!imageMemoryState.data)return
 const request=++imageMemoryState.request,target=imageMemoryTarget(),character_id=imageMemoryState.data.character_id;imageMemoryState.busy=true;imageMemoryControls()
 try{await guard(async()=>{
  const data=await api(target.route,{...target.fields,character_id,operation,...fields,...(imageMemoryState.query?{q:imageMemoryState.query}:{})});if(request!==imageMemoryState.request)return
  if(data.result){
   const result=data.result;imageMemoryState.data=data.view
   text('image-memory-result-status',({ready:operation==='index'?'本批索引已建立':'找到旧图片文字记录',empty:'没有足够相关的记录，需要细节时请重发图片',disabled:'此范围尚未开启图片回忆',unavailable:'本地模型或索引不可用，未联网重试',cancelled:'资料或开关已变化，本次结果未采用'})[result.state]+' · '+result.indexed+'/'+result.eligible+'段'+(result.partial?'（尚未完整，可继续建立索引）':''))
   $('image-memory-results').replaceChildren(...result.entries.map(entry=>imageMemoryCard(entry)))
  }else{imageMemoryState.data=data;$('image-memory-results').replaceChildren();text('image-memory-result-status','');notify(operation==='configure'?'图片记忆开关已保存':operation==='remove'?'已删除此模块的文字记录，原QQ聊天保留':'图片文字记录已更新')}
  renderImageMemory()
 })}finally{imageMemoryState.busy=false;imageMemoryControls()}
}
$('image-memory-scope').addEventListener('change',()=>{imageMemoryState.scope=$('image-memory-scope').value;imageMemoryState.query='';$('image-memory-filter').value='';void guard(loadImageMemoryScope)})
$('image-memory-save').addEventListener('click',()=>void imageMemoryAction('configure',{revision:imageMemoryState.data.revision,capture:$('image-memory-capture').checked,recall:$('image-memory-recall').checked}))
$('image-memory-reload').addEventListener('click',()=>void guard(loadImageMemoryScope))
$('image-memory-search').addEventListener('submit',event=>{event.preventDefault();void imageMemoryAction('search',{query:$('image-memory-query').value.trim()})})
$('image-memory-index').addEventListener('click',()=>void imageMemoryAction('index'))
$('image-memory-filter-form').addEventListener('submit',event=>{event.preventDefault();imageMemoryState.query=$('image-memory-filter').value.trim();void guard(loadImageMemoryScope)})
$('image-memory-clear-filter').addEventListener('click',()=>{imageMemoryState.query='';$('image-memory-filter').value='';void guard(loadImageMemoryScope)})
