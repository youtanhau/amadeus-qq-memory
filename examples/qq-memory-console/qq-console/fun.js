"use strict"
const funState={scope:'',memes:null,games:null,busy:false,request:0}
const funView=node('section','view');funView.id='view-fun';funView.hidden=true
funView.innerHTML=`<article class="card"><h2>制图与小游戏</h2><p>让角色用本地模板制作表情包，或者陪你下一局井字棋。两个开关按好友／群和当前角色分别保存，默认关闭。</p><label>管理哪个会话<select id="fun-scope"></select></label><p id="fun-role" class="muted"></p><p id="fun-status" role="status"></p><button id="fun-reload" class="secondary">重新读取</button></article>
<article class="card"><h2>角色制作表情包</h2><fieldset id="fun-meme-fields" disabled><label class="toggle"><input type="checkbox" id="fun-meme-enabled">允许角色按语境制作表情包</label><p id="fun-send-note" class="muted"></p><button id="fun-meme-save" class="primary">保存制图开关</button></fieldset><p>开启后可以说“做一张开心的表情包，配字今天也要加油”。角色也可以在适合的聊天中选择制作，每次回复最多附一张图。原创白龙涂鸦模板，本地合成，不调用生图模型；文案随正常回复生成。</p><p class="muted">成功制作的图片加入现有共享表情库，沿用80张收藏上限，可在表情库取消收藏。每个模板均为简笔画，不是角色的正式立绘。请使用适合分享的通用短句。</p><form id="fun-preview-form"><fieldset id="fun-preview-fields" disabled><legend>只在本机预览</legend><label>模板<select id="fun-template"></select></label><label>配字（最多48字）<input id="fun-caption" maxlength="48" value="今天也要加油" required></label><button type="submit" class="secondary">生成预览</button></fieldset></form><p class="muted">预览不调用角色模型、不发送QQ、不加入表情库。设置关闭时也可预览。</p><img id="fun-preview-image" hidden alt="本地表情包预览" width="320" height="320"><p id="fun-preview-status" role="status"></p></article>
<article class="card"><h2>井字棋</h2><fieldset id="fun-game-fields" disabled><label class="toggle"><input type="checkbox" id="fun-game-enabled">允许此会话玩井字棋</label><button id="fun-game-save" class="primary">保存游戏开关</button></fieldset><p>你执X先手，角色执O。规则、落子和计分在本地完成，不调用聊天模型；重启后可以继续。群内每位成员有自己的棋局。</p><ol><li>发送 <code>/井字棋 开始</code></li><li>按棋盘编号发送 <code>/落子 5</code>（1～9）</li><li><code>/棋局</code> 查看棋盘和自己的战绩</li><li><code>/结束棋局</code> 结束当前局，不计胜负</li></ol><p class="muted">群内请用QQ的@选择器选中机器人，再发送纯文字指令；不附引用、图片或文件。沿用原暂停、免打扰和群冷却。此页只管理开关，不会向QQ发起对局。</p><p id="fun-game-stats"></p><p id="fun-game-active"></p></article>`
document.querySelector('main').insertBefore(funView,document.querySelector('main>footer'))
function funTarget(feature){const[kind,bot_id,target]=funState.scope.split(':');return {route:(kind==='group'?'group-':'')+feature,fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function funControls(){const unavailable=funState.busy||!funState.memes||!funState.games;for(const id of ['fun-meme-fields','fun-game-fields','fun-preview-fields'])$(id).disabled=unavailable;$('fun-scope').disabled=funState.busy;$('fun-reload').disabled=funState.busy}
function renderFun(){
 const m=funState.memes,g=funState.games;if(!m||!g)return
 text('fun-role','当前角色：'+m.character_name);text('fun-status',m.conversation_note)
 $('fun-meme-enabled').checked=m.enabled;$('fun-game-enabled').checked=g.enabled
 text('fun-send-note',m.send_allowed?'原“发送表情包”开关已开启。':'还需在私聊设置或群聊设置开启“发送表情包”，角色才会制作并附图。')
 $('fun-template').replaceChildren(...m.templates.map(t=>new Option(t.name,t.id)))
 text('fun-game-stats',`本范围累计：${g.stats.played}局，玩家${g.stats.wins}胜／${g.stats.losses}负／${g.stats.draws}平；主动结束${g.stats.abandoned}局。`)
 text('fun-game-active','进行中的棋局：'+g.active.length+'；实际棋盘与本人战绩请在QQ发送 /棋局。');funControls()
}
async function loadFunScope(){
 const request=++funState.request;funState.memes=null;funState.games=null;funState.busy=true;funControls()
 $('fun-preview-image').hidden=true;$('fun-preview-image').removeAttribute('src');text('fun-preview-status','');text('fun-role','');text('fun-game-stats','');text('fun-game-active','')
 const m=funTarget('meme-studio'),g=funTarget('games')
 try{const [memes,games]=await Promise.all([api(m.route+'?'+new URLSearchParams(m.fields)),api(g.route+'?'+new URLSearchParams(g.fields))]);if(request!==funState.request)return
  if(memes.character_id!==games.character_id)throw Error('当前角色已变化，请重新读取')
  funState.memes=memes;funState.games=games;renderFun()
 }finally{if(request===funState.request){funState.busy=false;funControls()}}
}
async function loadFun(){
 const request=++funState.request;funState.memes=null;funState.games=null;funControls()
 if(state.overview?.capabilities?.local_fun!==true){text('fun-status','后台尚未加载此功能，下次启动新版后刷新控制台。');return}
 const [p,g]=await Promise.all([api('conversations'),api('group-overview')]),seen=new Set(),options=[]
 if(request!==funState.request)return
 for(const row of p.conversations){const key='private:'+row.bot_id+':'+row.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+row.user_id,key))}}
 const bot=state.overview.gateway.botId
 if(bot)for(const id of g.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('fun-scope').replaceChildren(...options);if(!seen.has(funState.scope))funState.scope=options[0]?.value||'';$('fun-scope').value=funState.scope
 if(!funState.scope){text('fun-status','请先建立好友会话或添加群白名单。');return}await loadFunScope()
}
async function funAction(feature,operation,fields){
 if(funState.busy||!funState.memes||!funState.games)return
 const request=++funState.request,target=funTarget(feature),key=feature==='games'?'games':'memes',data=funState[key]
 funState.busy=true;funControls()
 try{const result=await api(target.route,{...target.fields,character_id:data.character_id,operation,...fields})
  if(request!==funState.request)return
  if(operation==='preview'){
   if(typeof result.image!=='string'||!/^data:image\/png;base64,[A-Za-z0-9+/]+=*$/.test(result.image))throw Error('预览图片格式无效')
   $('fun-preview-image').src=result.image;$('fun-preview-image').hidden=false;text('fun-preview-status','仅预览，未保存、未发送。')
  }else{funState[key]=result;$(key==='games'?'fun-game-enabled':'fun-meme-enabled').checked=result.enabled;notify('已保存此会话当前角色的开关')}
 }catch(error){if(request===funState.request&&operation==='configure'){funState.memes=null;funState.games=null}throw error}
 finally{if(request===funState.request){funState.busy=false;funControls()}}
}
$('fun-scope').addEventListener('change',()=>{funState.scope=$('fun-scope').value;void guard(loadFunScope)})
$('fun-reload').addEventListener('click',()=>void guard(loadFun))
$('fun-meme-save').addEventListener('click',()=>void guard(()=>funAction('meme-studio','configure',{revision:funState.memes.revision,enabled:$('fun-meme-enabled').checked})))
$('fun-game-save').addEventListener('click',()=>void guard(()=>funAction('games','configure',{revision:funState.games.revision,enabled:$('fun-game-enabled').checked})))
$('fun-preview-form').addEventListener('submit',event=>{event.preventDefault();void guard(()=>funAction('meme-studio','preview',{template:$('fun-template').value,caption:$('fun-caption').value.trim()}))})
