"use strict"
const toolState={scope:'',data:null,busy:false,request:0}
const toolView=node('section','view');toolView.id='view-tools';toolView.hidden=true
toolView.innerHTML=`<article class="card"><h2>工具与扩展</h2><p>管理随程序提供的本地工具，并查看已接入的资料能力。角色在正常回复中按需要选择工具；同一条消息仍最多执行一次工具，再生成一次最终回答。</p><label>管理哪个会话<select id="tools-scope"></select></label><p id="tools-role" class="muted"></p><p id="tools-conversation" role="status"></p><fieldset id="tools-settings" disabled><legend>此会话可用的内置工具</legend><div id="tools-list" class="memory-list"></div><div class="binding-actions"><button id="tools-save" type="button" class="primary">保存工具开关</button><button id="tools-reload" type="button" class="secondary">重新读取</button></div></fieldset><p class="muted">好友、群和角色各自设置，新增工具默认关闭。群里请单独发消息并 @ 机器人。搜图可以在图片上附文字，或在发一张图后接着问出处。</p><p class="muted">普通聊天维持一次回复。查到资料后，角色会再组织一次回答，使用正常聊天额度。搜图请求会把对应图片直接发给搜图服务。</p></article>
<article class="card"><h2>本机试用</h2><p class="muted">下面只在本机计算，不调用ChatGPT、不联网、不发送QQ，也不保存开关或创建提醒；工具关闭时也可试用。</p><fieldset id="tools-preview-fields" disabled><form id="tools-calculate"><label>算式<input id="tools-expression" maxlength="160" required placeholder="例如：(89.9*3)*0.85"></label><p class="muted">支持括号、加减乘除和整数幂（如2**3）；十进制计算最多28位有效数字，长小数可能舍入。单个数字不超过一万亿，结果绝对值不超过10²⁴；不支持变量、函数或单位。</p><button type="submit" class="secondary">计算一次</button></form><p id="tools-calculate-result" role="status"></p><form id="tools-calendar"><label>日期操作<select id="tools-date-operation"><option value="now">现在的北京时间</option><option value="weekday">查询公历星期</option><option value="offset">日期加减天数</option><option value="difference">两日期间隔</option></select></label><label id="tools-date-first-field" hidden>公历日期<input id="tools-date-first" type="date" min="0001-01-01" max="9999-12-31"></label><label id="tools-date-days-field" hidden>加减天数<input id="tools-date-days" type="number" min="-36600" max="36600" step="1" value="7"></label><label id="tools-date-end-field" hidden>结束日期<input id="tools-date-end" type="date" min="0001-01-01" max="9999-12-31"></label><p class="muted">当前时间采用北京时间UTC+08:00。日期间隔为“结束减开始”，不把首尾都各算一天；加减最多36600天。仅公历，不查询农历、法定节假日或其他时区。</p><button type="submit" class="secondary">查询一次</button></form><p id="tools-calendar-result" role="status"></p></fieldset></article>
<article class="card"><h2>已接入的资料工具</h2><p class="muted">读取现有开关，分别到原页面管理。这里的开启状态不代表一定有资料或网络可用；会话暂停、角色和访问范围仍由原功能控制。</p><div id="tools-connected" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(toolView,document.querySelector('main>footer'))
function toolsTarget(){const [kind,bot_id,target]=toolState.scope.split(':');return {route:kind==='group'?'group-tools':'tools',fields:{bot_id,[kind==='group'?'group_id':'user_id']:target}}}
function toolsDateFields(){
 const operation=$('tools-date-operation').value
 for(const [name,needed] of [['first',operation!=='now'],['days',operation==='offset'],['end',operation==='difference']]){
  $('tools-date-'+name+'-field').hidden=!needed;$('tools-date-'+name).required=needed;$('tools-date-'+name).disabled=toolState.busy||!needed
 }
}
function toolsControls(){
 const disabled=toolState.busy||!toolState.data||state.overview?.capabilities?.builtin_tools!==true
 $('tools-settings').disabled=disabled;$('tools-preview-fields').disabled=disabled;$('tools-scope').disabled=toolState.busy;toolsDateFields()
}
function renderTools(){
 const data=toolState.data;if(!data)return
 text('tools-role',(data.character_name||role(data.character_id))+' · '+(data.kind==='group'?'本群当前角色':'此好友当前角色'))
 text('tools-conversation',data.conversation_note)
 $('tools-list').replaceChildren(...data.tools.map(tool=>{
  const box=node('article','memory-entry'),label=node('label','toggle'),input=node('input');input.type='checkbox';input.id='local-tool-'+tool.id;input.dataset.localTool=tool.id;input.checked=tool.enabled
  const access=tool.changes_files?(tool.network?'联网生成':'本机加工'):(tool.network?'联网查询':'本地只读')
  label.append(input,node('span','',tool.name));box.append(label,node('p','',tool.description),node('p','muted',tool.source+' · v'+tool.version+' · '+access));return box
 }))
 $('tools-connected').replaceChildren(...data.connected_tools.map(tool=>{
  const box=node('article','memory-entry'),go=node('button','secondary','前往管理');go.type='button';go.addEventListener('click',()=>void selectView(tool.page))
  box.append(node('strong','',tool.name+' · '+(tool.enabled?'原开关已开启':'原开关未开启')),node('p','muted',tool.note),go);return box
 }))
 toolsControls()
}
async function loadToolScope(){
 const request=++toolState.request,target=toolsTarget();toolState.data=null;toolState.busy=true;toolsControls()
 text('tools-calculate-result','');text('tools-calendar-result','');$('tools-list').replaceChildren();$('tools-connected').replaceChildren()
 try{const data=await api(target.route+'?'+new URLSearchParams(target.fields));if(request===toolState.request){toolState.data=data;renderTools()}}
 finally{if(request===toolState.request){toolState.busy=false;toolsControls()}}
}
async function loadTools(){
 if(toolState.busy)return
 if(state.overview?.capabilities?.builtin_tools!==true){text('tools-conversation','后台尚未加载内置工具，新版加载后刷新控制台即可。');toolsControls();return}
 const [privateData,groupData]=await Promise.all([api('conversations'),api('group-overview')]),seen=new Set(),options=[]
 for(const row of privateData.conversations){const key='private:'+row.bot_id+':'+row.user_id;if(!seen.has(key)){seen.add(key);options.push(new Option('好友 QQ '+row.user_id,key))}}
 const bot=state.overview.gateway.botId
 if(bot)for(const id of groupData.settings.allowed_groups){const key='group:'+bot+':'+id;seen.add(key);options.push(new Option('群 '+id,key))}
 $('tools-scope').replaceChildren(...options);if(!seen.has(toolState.scope))toolState.scope=options[0]?.value||'';$('tools-scope').value=toolState.scope
 if(!toolState.scope){text('tools-conversation','请先建立好友会话或添加群白名单。');toolsControls();return}
 await loadToolScope()
}
async function toolsAction(operation,fields,resultId){
 if(toolState.busy||!toolState.data)return
 const request=++toolState.request,target=toolsTarget(),character_id=toolState.data.character_id;toolState.busy=true;toolsControls()
 try{await guard(async()=>{
  const data=await api(target.route,{...target.fields,character_id,operation,...fields});if(request!==toolState.request)return
  if(operation==='preview'){text(resultId,(data.result.state==='ready'?'':'未执行：')+data.result.text);return}
  toolState.data=data;renderTools();notify('此会话的内置工具开关已保存，其他功能保持原设置')
 })}finally{toolState.busy=false;toolsControls()}
}
function toolsCalendarValue(){
 const operation=$('tools-date-operation').value,first=$('tools-date-first').value
 if(operation==='now')return 'now'
 if(!first)throw Error('请填写公历日期')
 if(operation==='weekday')return first
 if(operation==='difference'){const end=$('tools-date-end').value;if(!end)throw Error('请填写结束日期');return first+'..'+end}
 const days=Number($('tools-date-days').value)
 if(!Number.isInteger(days)||Math.abs(days)>36600)throw Error('请填写-36600～36600的整数天数')
 return first+(days>=0?'+':'')+days+'d'
}
$('tools-scope').addEventListener('change',()=>{toolState.scope=$('tools-scope').value;void guard(loadToolScope)})
$('tools-save').addEventListener('click',()=>void toolsAction('configure',{revision:toolState.data.revision,enabled_tools:toolState.data.tools.filter(tool=>$('local-tool-'+tool.id).checked).map(tool=>tool.id)}))
$('tools-reload').addEventListener('click',()=>void guard(loadToolScope))
$('tools-calculate').addEventListener('submit',event=>{event.preventDefault();void toolsAction('preview',{tool:'calculate',value:$('tools-expression').value.trim()},'tools-calculate-result')})
$('tools-date-operation').addEventListener('change',toolsDateFields)
$('tools-calendar').addEventListener('submit',event=>{event.preventDefault();void guard(()=>toolsAction('preview',{tool:'calendar',value:toolsCalendarValue()},'tools-calendar-result'))})
