'use strict'
const topicArchiveState={scope:'',data:null,busy:false,request:0}
const topicArchiveView=node('section','view');topicArchiveView.id='view-topic-archives';topicArchiveView.hidden=true
topicArchiveView.innerHTML=`<article class="card"><h2>话题档案</h2><p>选取一段已送达的文字交流，手动写下标题和摘要，方便以后继续聊。保存不调用模型，也不会向QQ发消息；只有明确选择“用于当前话题”后，摘要才会进入正常角色回复。</p><label>管理哪个会话<select id="topic-archives-scope"></select></label><p id="topic-archives-role" class="muted"></p><p id="topic-archives-status" role="status"></p><div class="binding-actions"><button id="topic-archives-reload" class="secondary" type="button">重新读取</button><button id="topic-archives-stop" class="secondary" type="button">停止带入摘要</button></div><p class="muted">默认不带入任何档案。每个好友、群和角色独立；群档案只供本群使用。开启新话题后旧选择自动失效，编辑后需重新选择。只影响普通聊天，不自动用于主动私聊、群主动发言或长期记忆。</p></article>
<article class="card"><h2>保存一份档案</h2><p class="muted">下方显示最近20条可归档的已送达纯文字；不包含引用、图片、语音、视频、工具结果、未确认发送、恢复归档或已排除的情景记录。群内含当前忽略成员的批次也不参与。摘录可能截短，请核对原记录再写摘要。</p><form id="topic-archives-create"><label>档案标题<input id="topic-archives-title" maxlength="60" required placeholder="例如：一起讨论的游戏配装"></label><label>手动整理的摘要<textarea id="topic-archives-summary" rows="4" maxlength="1000" required placeholder="填写已确认的要点、结论和待继续的问题；不要把猜测写成事实。"></textarea></label><fieldset id="topic-archives-sources"><legend>选择1～20条来源</legend><div id="topic-archives-source-choices"></div></fieldset><button id="topic-archives-create-button" class="primary" type="submit">保存档案，不自动带入</button></form><p class="muted">归档不移动或删除原聊天；同范围最多50份，不自动删旧。重新读取、切换会话或完成保存会清空未提交草稿和勾选。无AI自动总结，不产生额外模型请求。</p></article>
<article class="card"><h2>已保存的档案</h2><label>筛选档案<input id="topic-archives-filter" type="search" maxlength="100" placeholder="按标题或摘要筛选"></label><p class="muted">“用于当前话题”仅向之后的普通回复加入这一份人工摘要，不恢复过去的模型会话、不重发消息，也不重置当前话题。正常请求会多带最多1000字摘要及来源信息，仍会增加输入量。修改档案或停止带入需等当前回复及投递完成；模型已用过的摘要可能已体现在历史回复中，停止不会删除那些历史。</p><div id="topic-archives-entries" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(topicArchiveView,document.querySelector('main>footer'))
function topicArchiveTarget(){const [kind,bot_id,target]=topicArchiveState.scope.split(':');return {route:kind==='group'?'group-topic-archives':'topic-archives',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function topicArchiveControls(){
 const disabled=topicArchiveState.busy||!topicArchiveState.data||state.overview?.capabilities?.topic_archives!==true
 $('topic-archives-scope').disabled=topicArchiveState.busy
 for(const id of ['topic-archives-title','topic-archives-summary','topic-archives-sources','topic-archives-reload','topic-archives-create-button'])$(id).disabled=disabled
 $('topic-archives-stop').disabled=disabled||!topicArchiveState.data?.active_id
 topicArchiveView.querySelectorAll('[data-topic-archive-control]').forEach(button=>{button.disabled=disabled||button.dataset.topicArchiveUnavailable==='true'})
}
function topicArchiveSource(source){
 const box=node('article','memory-entry');box.append(node('p','muted',date(source.created_at)+' · 原消息 #'+source.message_id))
 for(const speaker of source.speakers)box.append(node('p','',('QQ '+speaker.user_id+'：')+speaker.text))
 box.append(node('blockquote','quoted-message','角色已发送：'+source.reply));return box
}
function topicArchiveCard(entry){
 const data=topicArchiveState.data,box=node('article','memory-entry'),active=data.active_id===entry.id&&data.active_state==='active'
 box.append(node('strong','',entry.title+(active?'（用于当前话题）':'')),node('p','',entry.summary),node('p','muted','保存：'+date(entry.created_at)+' · 可用来源 '+entry.available_count+'/'+entry.source_count))
 const sources=node('details');sources.append(node('summary','','查看来源摘录（可能截短）'),...entry.sources.map(topicArchiveSource));if(!entry.usable)sources.append(node('p','muted','原聊天或相关档案已排除或不可用，暂时无法接着聊这个话题。'));box.append(sources)
 const actions=node('div','binding-actions'),apply=node('button','primary','用于当前话题'),edit=node('button','secondary','编辑摘要'),remove=node('button','secondary','删除'),confirm=node('button','secondary','确认删除这份档案'),cancel=node('button','secondary','取消删除')
 for(const button of [apply,edit,remove,confirm,cancel]){button.type='button';button.dataset.topicArchiveControl='action'}confirm.hidden=cancel.hidden=true
 apply.addEventListener('click',()=>void topicArchiveAction('activate',{id:entry.id,archive_revision:entry.revision,topic_revision:data.topic_revision}))
 if(!entry.usable||active){apply.dataset.topicArchiveUnavailable='true';apply.disabled=true}
 remove.addEventListener('click',()=>{remove.hidden=true;confirm.hidden=cancel.hidden=false});cancel.addEventListener('click',()=>{remove.hidden=false;confirm.hidden=cancel.hidden=true})
 confirm.addEventListener('click',()=>void topicArchiveAction('remove',{id:entry.id,archive_revision:entry.revision}))
 const form=node('form'),title=node('input'),summary=node('textarea'),save=node('button','primary','保存修订'),close=node('button','secondary','取消编辑');form.hidden=true
 title.type='text';title.value=entry.title;title.maxLength=60;title.required=true;summary.value=entry.summary;summary.maxLength=1000;summary.rows=4;summary.required=true
 const tl=node('label','','档案标题'),sl=node('label','','手动摘要');tl.append(title);sl.append(summary)
 for(const control of [title,summary,save,close])control.dataset.topicArchiveControl='editor'
 save.type='submit';close.type='button';form.append(tl,sl,save,close);edit.addEventListener('click',()=>{form.hidden=false});close.addEventListener('click',()=>{form.hidden=true;title.value=entry.title;summary.value=entry.summary})
 form.addEventListener('submit',event=>{event.preventDefault();void topicArchiveAction('edit',{id:entry.id,archive_revision:entry.revision,title:title.value.trim(),summary:summary.value.trim()})})
 actions.append(apply,edit,remove,confirm,cancel);box.append(actions,form);return box
}
function renderTopicArchiveEntries(){
 const data=topicArchiveState.data;if(!data)return;const q=$('topic-archives-filter').value.trim().toLocaleLowerCase(),rows=data.entries.filter(entry=>(entry.title+' '+entry.summary).toLocaleLowerCase().includes(q))
 $('topic-archives-entries').replaceChildren(...rows.map(topicArchiveCard));if(!rows.length)$('topic-archives-entries').append(node('p','empty',q?'没有匹配的档案。':'尚无档案。保存后仍需明确选择，才会带入当前话题。'))
 topicArchiveControls()
}
function renderTopicArchives(){
 const data=topicArchiveState.data;if(!data)return
 text('topic-archives-role',(data.character_name||role(data.character_id))+' · '+(data.kind==='group'?'本群档案，不进入其他群或私聊':'此好友独立档案'))
 text('topic-archives-status',({'none':'未带入任何摘要（默认状态）','active':'已选择摘要，用于当前话题','topic_changed':'已开启新话题，旧选择停止带入','archive_changed':'摘要已修订，需重新选择才会带入','source_unavailable':'来源不再完整可用，已停止带入','missing':'所选档案不存在，未带入'})[data.active_state]+' · '+data.entries.length+'/'+data.limit+'份 · 可归档文字 '+data.eligible_count+'条')
 $('topic-archives-title').value='';$('topic-archives-summary').value=''
 $('topic-archives-source-choices').replaceChildren(...data.source_choices.map(source=>{const label=node('label','topic-archive-source memory-entry'),check=node('input');check.type='checkbox';check.value=source.id;check.dataset.topicArchiveSource='true';check.dataset.topicArchiveControl='source';label.append(check,node('span','','选择原消息 #'+source.message_id),topicArchiveSource(source));return label}))
 if(!data.source_choices.length)$('topic-archives-source-choices').append(node('p','empty','尚无可归档的已送达纯文字。'))
 renderTopicArchiveEntries()
}
async function loadTopicArchiveScope(){
 const request=++topicArchiveState.request,target=topicArchiveTarget();topicArchiveState.data=null;topicArchiveState.busy=true;topicArchiveControls();$('topic-archives-entries').replaceChildren();$('topic-archives-source-choices').replaceChildren();text('topic-archives-status','正在读取…')
 try{const data=await api(target.route+'?'+new URLSearchParams(target.fields));if(request===topicArchiveState.request){topicArchiveState.data=data;renderTopicArchives()}}
 finally{if(request===topicArchiveState.request){topicArchiveState.busy=false;topicArchiveControls()}}
}
async function loadTopicArchives(){
 if(topicArchiveState.busy)return
 if(state.overview?.capabilities?.topic_archives!==true){text('topic-archives-status','后台尚未加载话题档案，新版加载后刷新控制台即可。');topicArchiveControls();return}
 const [privateData,groupData]=await Promise.all([api('conversations'),api('group-overview')]),seen=new Set(),options=[]
 for(const row of privateData.conversations){const key='private:'+row.bot_id+':'+row.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+row.user_id,key))}}
 const bot=state.overview.gateway.botId;if(bot)for(const id of groupData.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('topic-archives-scope').replaceChildren(...options);if(!seen.has(topicArchiveState.scope))topicArchiveState.scope=options[0]?.value||'';$('topic-archives-scope').value=topicArchiveState.scope
 if(!topicArchiveState.scope){text('topic-archives-status','请先建立好友会话或添加群白名单。');topicArchiveControls();return}
 await loadTopicArchiveScope()
}
async function topicArchiveAction(operation,fields={}){
 if(topicArchiveState.busy||!topicArchiveState.data)return
 const request=++topicArchiveState.request,target=topicArchiveTarget(),data=topicArchiveState.data;topicArchiveState.busy=true;topicArchiveControls()
 try{await guard(async()=>{const result=await api(target.route,{...target.fields,character_id:data.character_id,operation,revision:data.revision,...fields});if(request!==topicArchiveState.request)return;topicArchiveState.data=result;renderTopicArchives();notify(operation==='activate'?'已选为当前话题摘要，未向QQ发消息':operation==='deactivate'?'已停止带入摘要，原聊天保留':operation==='create'?'档案已保存，未自动带入':operation==='edit'?'摘要已修订，需重新选择才能带入':'档案已删除，原聊天保留')})}
 finally{topicArchiveState.busy=false;topicArchiveControls()}
}
$('topic-archives-scope').addEventListener('change',()=>{topicArchiveState.scope=$('topic-archives-scope').value;$('topic-archives-filter').value='';void guard(loadTopicArchiveScope)})
$('topic-archives-reload').addEventListener('click',()=>void guard(loadTopicArchiveScope))
$('topic-archives-stop').addEventListener('click',()=>void topicArchiveAction('deactivate'))
$('topic-archives-create').addEventListener('submit',event=>{event.preventDefault();const source_ids=Array.from(topicArchiveView.querySelectorAll('[data-topic-archive-source]:checked')).map(box=>box.value);if(!source_ids.length){error('请先选择至少一条来源');return}void topicArchiveAction('create',{title:$('topic-archives-title').value.trim(),summary:$('topic-archives-summary').value.trim(),source_ids})})
$('topic-archives-filter').addEventListener('input',renderTopicArchiveEntries)
