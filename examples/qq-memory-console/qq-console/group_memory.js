'use strict'
const gmState={request:0,busy:false,loading:false,bot:'',scope:null,data:null,profile:null}
function gmSame(a,b){return a&&b&&['bot_id','group_id','character_id'].every(k=>a[k]===b[k])}
function gmControls(){
  const locked=gmState.busy||gmState.loading
  $('gm-group').disabled=locked||!$('gm-group').options.length
  $('gm-role').disabled=locked||!$('gm-role').options.length
  $('gm-reload').disabled=locked
  $('gm-content').querySelectorAll('input,textarea,button,select').forEach(n=>{n.disabled=locked||!gmState.data})
  if(typeof maintenanceControls==='function')maintenanceControls()
}
function gmClear(){gmState.data=null;gmState.scope=null;$('gm-content').hidden=true;$('gm-notes').replaceChildren();$('gm-member').value='';$('gm-text').value='';$('gm-filter').value=''}
async function loadGroupMemory(){
  if(gmState.busy)return
  const request=++gmState.request,previous=$('gm-group').value,previousScope=gmState.scope
  gmState.loading=true;gmClear();gmControls();text('gm-scope','正在读取可管理的群…')
  try{
    const [overview,groups]=await Promise.all([api('overview'),api('group-overview')])
    if(request!==gmState.request)return
    gmState.bot=overview.gateway?.botId||''
    const ids=groups.settings.allowed_groups
    $('gm-group').replaceChildren(...ids.map(id=>{const option=node('option','',groupName(id)+' · '+id);option.value=id;return option}))
    if(ids.includes(previous))$('gm-group').value=previous
    if(!gmState.bot||!ids.length){$('gm-role').replaceChildren();text('gm-scope',!gmState.bot?'请保持机器人 QQ 在线，再重新读取。':'请先到“群聊”保存允许回复的群号。');return}
    await gmLoadProfile(request,previousScope?.group_id===$('gm-group').value?previousScope.character_id:'')
  }finally{if(request===gmState.request){gmState.loading=false;gmControls()}}
}
async function gmLoadProfile(request,preferredRole=''){
  const group=$('gm-group').value,bot=gmState.bot
  const profile=await api('group-profile?'+new URLSearchParams({bot_id:bot,group_id:group}))
  if(request!==gmState.request)return
  gmState.profile=profile
  const active=profile.effective_character?.character_id,characters=profile.characters||[]
  $('gm-role').replaceChildren(...characters.map(c=>{const option=node('option','',c.name+(c.character_id===active?' · 此群当前角色':''));option.value=c.character_id;return option}))
  $('gm-role').value=characters.some(c=>c.character_id===preferredRole)?preferredRole:characters.some(c=>c.character_id===active)?active:characters[0]?.character_id||''
  if(!$('gm-role').value){text('gm-scope','没有可用角色，请先到“人物卡”检查已安装角色。');return}
  await gmRead(request)
}
async function gmRead(request){
  const scope={bot_id:gmState.bot,group_id:$('gm-group').value,character_id:$('gm-role').value}
  if(!scope.bot_id||!scope.group_id||!scope.character_id)return
  text('gm-scope','正在读取此群、此角色的记忆…')
  const data=await api('group-memory?'+new URLSearchParams(scope))
  if(request!==gmState.request)return
  gmState.scope=scope;gmState.data=data;gmRender();await loadMaintenance(scope,request)
}
function gmRender(){
  const data=gmState.data,scope=gmState.scope;if(!data||!scope)return
  $('gm-content').hidden=false;$('gm-enabled').checked=data.enabled;$('gm-automatic').checked=data.automatic
  const name=gmState.profile?.characters.find(c=>c.character_id===scope.character_id)?.name||scope.character_id
  text('gm-scope','机器人 '+scope.bot_id+' · 群 '+scope.group_id+' · '+name+(gmState.profile?.effective_character?.character_id===scope.character_id?'（此群当前角色）':'（此群当前未使用此角色）'))
  text('gm-count',data.notes.length+' / '+data.limit+' 条 · 每位成员最多 '+data.member_limit+' 条')
  gmRenderNotes();gmControls()
}
function gmRenderNotes(){
  const data=gmState.data,scope=gmState.scope;if(!data||!scope)return
  const filter=$('gm-filter').value.trim().toLocaleLowerCase()
  const entries=data.notes.filter(n=>!filter||[n.user_id,n.text,n.source_quote].join(' ').toLocaleLowerCase().includes(filter))
  $('gm-notes').replaceChildren(...entries.map(entry=>{
    const box=node('article','memory-entry'),area=node('textarea');area.value=entry.text;area.rows=2;area.maxLength=200;area.setAttribute('aria-label','QQ '+entry.user_id+' 的记忆')
    box.append(node('strong','','QQ '+entry.user_id),node('small','muted','更新于 '+date(entry.updated_at)),area)
    if(entry.source_quote){box.append(node('small','muted','保存时依据的成员原话'),node('blockquote','quoted-message',entry.source_quote))}
    else if(entry.sources?.length){
      const detail=node('details'),summary=node('summary','','整理依据 · '+entry.sources.length+' 条原记录');detail.append(summary)
      entry.sources.forEach(source=>detail.append(node('blockquote','quoted-message',source.text+(source.source_quote?'\n原话：'+source.source_quote:''))))
      box.append(detail)
    }else box.append(node('small','muted','本机手动保存或编辑'))
    const actions=node('div','memory-actions'),save=node('button','secondary','保存修改'),remove=node('button','secondary danger','删除记忆')
    save.type=remove.type='button'
    save.addEventListener('click',()=>gmChange(scope,'put',{id:entry.id,user_id:entry.user_id,text:area.value.trim()}))
    remove.addEventListener('click',()=>{if(confirm('删除本群此角色关于 QQ '+entry.user_id+' 的这条记忆？'))void gmChange(scope,'remove',{id:entry.id})})
    const pin=node('button','secondary',entry.pinned?'取消固定':'固定记忆');pin.type='button';pin.disabled=entry.pinned===undefined;pin.addEventListener('click',()=>gmChange(scope,'pin',{id:entry.id,pinned:!entry.pinned}));if(entry.pinned)box.append(node('strong','','已固定 · 自动整理跳过'))
    actions.append(save,remove,pin);box.append(actions);return box
  }))
  if(!entries.length)$('gm-notes').append(node('p','empty',filter?'没有匹配的记忆。':'还没有群友记忆。可手动添加，或开启自动保存后继续群聊。'))
  gmControls()
}
async function gmChange(scope,operation,fields){
  if(gmState.busy||gmState.loading||!gmState.data||!gmSame(scope,gmState.scope))return false
  const revision=gmState.data.revision,request=gmState.request
  gmState.busy=true;gmControls();let saved=false
  try{await guard(async()=>{
    const result=await api('group-memory',{...scope,revision,operation,...fields})
    if(request!==gmState.request||!gmSame(scope,gmState.scope))return
    gmState.data=result;gmRender();await loadMaintenance(scope,request);saved=true
    notify(operation==='remove'?'已删除这条群友记忆':operation==='configure'?'群友记忆开关已保存':'已保存到此群、此角色的群友记忆')
  })}finally{gmState.busy=false;gmControls()}
  return saved
}
$('gm-group').addEventListener('change',()=>{
  if(gmState.busy)return
  const request=++gmState.request;gmState.loading=true;gmClear();gmControls()
  void guard(()=>gmLoadProfile(request)).finally(()=>{if(request===gmState.request){gmState.loading=false;gmControls()}})
})
$('gm-role').addEventListener('change',()=>{
  if(gmState.busy)return
  const request=++gmState.request;gmState.loading=true;gmClear();gmControls()
  void guard(()=>gmRead(request)).finally(()=>{if(request===gmState.request){gmState.loading=false;gmControls()}})
})
$('gm-reload').addEventListener('click',()=>guard(loadGroupMemory))
$('gm-filter').addEventListener('input',gmRenderNotes)
$('gm-config').addEventListener('submit',event=>{event.preventDefault();void gmChange(gmState.scope,'configure',{enabled:$('gm-enabled').checked,automatic:$('gm-automatic').checked})})
$('gm-new').addEventListener('submit',event=>{
  event.preventDefault();const scope=gmState.scope,member=$('gm-member').value.trim(),value=$('gm-text').value.trim()
  void gmChange(scope,'put',{id:'',user_id:member,text:value}).then(saved=>{if(saved&&gmSame(scope,gmState.scope)){$('gm-member').value='';$('gm-text').value=''}})
})
