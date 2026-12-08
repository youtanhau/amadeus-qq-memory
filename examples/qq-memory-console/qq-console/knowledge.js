"use strict"
const knowledgeState={scope:'',data:null,busy:false,request:0}
const knowledgeView=node('section','view');knowledgeView.id='view-knowledge';knowledgeView.hidden=true
knowledgeView.innerHTML=`<article class="card"><h2>文件知识库</h2><p>导入你希望角色参考的文字资料，例如游戏笔记、规则或设定集。按好友／群和当前角色独立保存，默认关闭；群内开启后，本群成员原生@提问时可参考这里的资料。</p><label>管理哪个会话<select id="knowledge-scope"></select></label><p id="knowledge-role" class="muted"></p><fieldset id="knowledge-settings" disabled><legend>当前会话的文档参考</legend><label class="toggle"><input id="knowledge-enabled" type="checkbox">允许角色按需检索文档（默认关闭）</label><div class="binding-actions"><button id="knowledge-save" type="button" class="primary">保存开关</button><button id="knowledge-reload" type="button" class="secondary">重新读取</button></div></fieldset><p id="knowledge-status" role="status"></p><p class="muted">普通聊天不增加判断请求；角色需要文档时，本地检索后再生成一次最终回答，附文档与页码／段号（TXT／MD用行号），会多用一次正常聊天额度。文档片段会交给当前聊天模型。此开关不授权联网，不修改个人记忆或人物卡，不读取电脑上的其他文件。</p></article>
<article class="card"><h2>导入 PDF／DOCX／TXT／Markdown</h2><p class="muted">TXT／MD需UTF-8编码；PDF／DOCX可直接选择。提取后单份最多50000字／原文件5MB（TXT/MD仍为200KB）；当前范围最多10份、合计150000字，停用文档也计容量。Markdown按纯文字处理，不运行其中脚本或打开链接；支持提取PDF可复制正文及DOCX段落；PDF保留页码，DOCX按段引用，可选本地OCR识别扫描PDF，不执行宏。QQ文件阅读另有独立开关。只导入你愿意让此好友或整个群看到的资料。</p><form id="knowledge-import"><fieldset id="knowledge-import-fields" disabled><label class="media-field">选择文档<input id="knowledge-file" type="file" accept=".txt,.md,.pdf,.docx,text/plain,text/markdown,application/pdf" required></label><label class="media-field">文档标题<input id="knowledge-title" maxlength="120" required placeholder="例如：噬血代码2 · 我的装备笔记"></label><label class="toggle"><input id="knowledge-ocr" type="checkbox">此次导入扫描PDF时使用本地OCR（默认关闭）</label><p id="knowledge-ocr-status" class="muted"></p><button id="knowledge-import-button" class="primary" type="submit">导入到当前会话</button></fieldset></form><p id="knowledge-import-status" role="status"></p></article>
<article class="card"><h2>本地检索预览</h2><p class="muted">复用本机CPU向量模型，不调用ChatGPT、不联网、不发QQ。首次模型加载可能较慢，每次补建最多128段，最多返回3段；索引不完整会显示进度，找不到不代表资料中一定没有。</p><form id="knowledge-search"><label>资料问题<input id="knowledge-query" maxlength="100" required placeholder="例如：这套装备如何补充资源？"></label><div class="binding-actions"><button id="knowledge-search-button" class="primary" type="submit">按意思检索</button><button id="knowledge-index" class="secondary" type="button">建立／继续索引</button></div></form><p id="knowledge-result-status" role="status"></p><div id="knowledge-results" class="memory-list"></div></article>
<article class="card"><h2>当前范围的文档</h2><p class="muted">停用会停止检索但保留文档；删除仅移除此处导入的副本，不影响原文件、聊天或记忆。资料或开关变化时，正在进行的旧检索结果不再用于回复。向量是可重建缓存，不包含另存的完整正文。</p><div id="knowledge-documents" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(knowledgeView,document.querySelector('main>footer'))
function knowledgeTarget(){const [kind,bot_id,target]=knowledgeState.scope.split(':');return {route:kind==='group'?'group-knowledge':'knowledge',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function knowledgeControls(){
 const disabled=knowledgeState.busy||!knowledgeState.data||state.overview?.capabilities?.document_knowledge!==true
 $('knowledge-settings').disabled=disabled;$('knowledge-import-fields').disabled=disabled;$('knowledge-scope').disabled=knowledgeState.busy
 $('knowledge-search-button').disabled=disabled||!knowledgeState.data?.enabled;$('knowledge-index').disabled=disabled||!knowledgeState.data?.enabled;$('knowledge-query').disabled=disabled
 knowledgeView.querySelectorAll('[data-knowledge-action]').forEach(n=>{n.disabled=disabled})
}
function renderKnowledge(){
 const data=knowledgeState.data;if(!data)return
 $('knowledge-enabled').checked=data.enabled;const o=data.ocr_status;$('knowledge-ocr').disabled=!o?.available;text('knowledge-ocr-status',o?.available?'Windows本地OCR：'+o.languages.join('、')+'；仅识别最多10个无文字层页面，可能误认。不会上传图片，但导入正文可在之后检索时交给聊天模型。':'本地OCR不可用，请检查Windows识别语言。')
 text('knowledge-role',(data.character_name||role(data.character_id))+' · '+(data.kind==='group'?'此群共享文档，请勿放入私聊资料':'此好友独立文档'))
 text('knowledge-status',(data.enabled?'已开启':'未开启')+' · '+data.documents.length+'/10份 · '+data.cached+'/'+data.eligible+'段已缓存 · 本地模型：'+({not_loaded:'按需加载',ready:'已就绪',unavailable:'不可用，请检查本地模型'})[data.encoder_state])
 $('knowledge-documents').replaceChildren(...data.documents.map(doc=>{
  const box=node('article','memory-entry');box.append(node('strong','',doc.title),node('p','muted',doc.filename+' · '+doc.characters+'字 · '+doc.chunks+'段 · '+(doc.enabled?'参与检索':'已停用')))
  const preview=node('details'),summary=node('summary','','查看文字开头（最多400字）');preview.append(summary,node('blockquote','quoted-message',doc.preview));box.append(preview)
  const actions=node('div','binding-actions'),toggle=node('button','secondary',doc.enabled?'停用文档':'重新启用'),remove=node('button','secondary','删除文档'),confirm=node('button','secondary','确认删除导入副本'),cancel=node('button','secondary','取消删除')
  for(const button of [toggle,remove,confirm,cancel]){button.type='button';button.dataset.knowledgeAction='document'}
  confirm.hidden=cancel.hidden=true
  toggle.addEventListener('click',()=>void knowledgeAction('toggle',{id:doc.id,enabled:!doc.enabled,revision:data.revision}))
  remove.addEventListener('click',()=>{remove.hidden=true;confirm.hidden=cancel.hidden=false})
  cancel.addEventListener('click',()=>{remove.hidden=false;confirm.hidden=cancel.hidden=true})
  confirm.addEventListener('click',()=>void knowledgeAction('remove',{id:doc.id,revision:data.revision}))
  actions.append(toggle,remove,confirm,cancel);box.append(actions);return box
 }))
 if(!data.documents.length)$('knowledge-documents').append(node('p','empty','尚未导入文档。导入不会自动开启角色检索。'))
 knowledgeControls()
}
async function loadKnowledgeScope(){
 const request=++knowledgeState.request,target=knowledgeTarget();knowledgeState.data=null;knowledgeState.busy=true;knowledgeControls()
 $('knowledge-file').value='';$('knowledge-title').value='';$('knowledge-ocr').checked=false;$('knowledge-results').replaceChildren();text('knowledge-result-status','');text('knowledge-import-status','')
 try{const data=await api(target.route+'?'+new URLSearchParams(target.fields));if(request===knowledgeState.request){knowledgeState.data=data;renderKnowledge()}}
 finally{if(request===knowledgeState.request){knowledgeState.busy=false;knowledgeControls()}}
}
async function loadKnowledge(){
 if(knowledgeState.busy)return
 if(state.overview?.capabilities?.document_knowledge!==true){text('knowledge-status','后台尚未加载文件知识库，新版加载后刷新控制台即可。');knowledgeControls();return}
 const [privateData,groupData]=await Promise.all([api('conversations'),api('group-overview')]),seen=new Set(),options=[]
 for(const entry of privateData.conversations){const key='private:'+entry.bot_id+':'+entry.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+entry.user_id,key))}}
 const bot=state.overview.gateway.botId
 if(bot)for(const id of groupData.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('knowledge-scope').replaceChildren(...options);if(!seen.has(knowledgeState.scope))knowledgeState.scope=options[0]?.value||'';$('knowledge-scope').value=knowledgeState.scope
 if(!knowledgeState.scope){text('knowledge-status','请先建立好友会话或添加群白名单。');knowledgeControls();return}
 await loadKnowledgeScope()
}
async function knowledgeAction(operation,fields={}){
 if(knowledgeState.busy||!knowledgeState.data)return
 const target=knowledgeTarget(),character_id=knowledgeState.data.character_id,request=++knowledgeState.request
 knowledgeState.busy=true;knowledgeControls()
 try{await guard(async()=>{
  const data=await api(target.route,{...target.fields,character_id,operation,...fields});if(request!==knowledgeState.request)return
  if(data.result){
   knowledgeState.data=data.view;const result=data.result
   text('knowledge-result-status',({ready:operation==='index'?'本批索引已建立':'找到相关文档',empty:'没有足够相关的片段，不能据此断言资料不存在',disabled:'此范围尚未开启检索',unavailable:'本地模型或索引不可用，未联网重试',cancelled:'资料或开关已变化，本次结果未采用'})[result.state]+' · '+result.indexed+'/'+result.eligible+'段'+(result.partial?'（尚未完整，可继续建立索引）':''))
   $('knowledge-results').replaceChildren(...result.entries.map(entry=>{const box=node('article','memory-entry');box.append(node('strong','',entry.title+' · '+(entry.location||('第'+entry.line_start+'～'+entry.line_end+'行'))),node('blockquote','quoted-message',entry.text));return box}))
  }else{
   knowledgeState.data=data;$('knowledge-results').replaceChildren();text('knowledge-result-status','')
   if(['import','import_file'].includes(operation)){$('knowledge-file').value='';$('knowledge-title').value='';$('knowledge-ocr').checked=false;text('knowledge-import-status','已导入。文档仅保存在当前范围；角色检索开关保持原状态。'+(data.import_ocr_pages?.length?' 本地OCR页：'+data.import_ocr_pages.join('、')+'，请核对原页。':'')+(data.import_truncated?' 正文未完整提取，请拆分后导入。':'')+(data.import_warnings?.length?' '+data.import_warnings.join(' '):''))}
   notify(operation==='configure'?'文档检索开关已保存':operation==='remove'?'已删除导入副本，原文件保留':'文档资料已更新')
  }
  renderKnowledge()
 })}finally{knowledgeState.busy=false;knowledgeControls()}
}
async function importKnowledge(){
 if(knowledgeState.busy||!knowledgeState.data)return
 const file=$('knowledge-file').files?.[0],title=$('knowledge-title').value.trim(),request=knowledgeState.request,revision=knowledgeState.data.revision
 if(!file||!title)throw Error('请选择文档并填写标题')
 if(!/\.(txt|md|pdf|docx)$/i.test(file.name)||file.size>(/\.(pdf|docx)$/i.test(file.name)?5*1024*1024:200000))throw Error('文件格式或大小超限')
 knowledgeState.busy=true;knowledgeControls();let fields,operation='import'
 try{
  const bytes=new Uint8Array(await file.arrayBuffer())
  if(/\.(pdf|docx)$/i.test(file.name)){let binary='';for(let i=0;i<bytes.length;i+=8192)binary+=String.fromCharCode(...bytes.subarray(i,i+8192));fields={data:btoa(binary),ocr:file.name.toLowerCase().endsWith('.pdf')&&$('knowledge-ocr').checked};operation='import_file'}
  else{const text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);if(!text.trim()||text.length>50000)throw Error('正文为空或超过50000字');fields={text}}
 }finally{knowledgeState.busy=false;knowledgeControls()}
 if(request===knowledgeState.request)await knowledgeAction(operation,{title,filename:file.name,...fields,revision})
}
$('knowledge-scope').addEventListener('change',()=>{knowledgeState.scope=$('knowledge-scope').value;void guard(loadKnowledgeScope)})
$('knowledge-save').addEventListener('click',()=>void knowledgeAction('configure',{enabled:$('knowledge-enabled').checked,revision:knowledgeState.data.revision}))
$('knowledge-reload').addEventListener('click',()=>void guard(loadKnowledgeScope))
$('knowledge-import').addEventListener('submit',event=>{event.preventDefault();void guard(importKnowledge)})
$('knowledge-search').addEventListener('submit',event=>{event.preventDefault();void knowledgeAction('search',{query:$('knowledge-query').value.trim()})})
$('knowledge-index').addEventListener('click',()=>void knowledgeAction('index'))
