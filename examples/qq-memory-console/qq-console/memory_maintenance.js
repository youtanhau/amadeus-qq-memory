'use strict'
let maintenanceData=null,maintenanceScope=null
function maintenanceControls(){
  const locked=gmState.busy||gmState.loading||!maintenanceData||!gmSame(maintenanceScope,gmState.scope)
  $('maintenance-card').querySelectorAll('input,button,select').forEach(n=>{n.disabled=locked})
  $('maintenance-run').disabled=locked||!$('maintenance-member').value
  $('discovery-run').disabled=locked||!$('discovery-member').value
}
async function loadMaintenance(scope,request){
  maintenanceData=null;maintenanceControls();text('maintenance-status','正在读取整理设置…')
  try{
    const result=await api('group-memory-maintenance?'+new URLSearchParams(scope))
    if(request!==gmState.request||!gmSame(scope,gmState.scope))return
    maintenanceData=result;maintenanceScope={...scope};renderMaintenance()
  }catch(error){if(request===gmState.request&&gmSame(scope,gmState.scope)){text('maintenance-status',error.message);$('maintenance-history').replaceChildren()}}
  maintenanceControls()
}
function renderMaintenance(){
  const data=maintenanceData;if(!data)return
  $('maintenance-enabled').checked=data.enabled
  $('discovery-enabled').checked=data.discover_enabled
  $('discovery-minimum').value=data.discover_min_messages
  const discoveryPrevious=$('discovery-member').value
  $('discovery-member').replaceChildren(...(data.discovery_members||[]).map(member=>{const n=node('option','','QQ '+member.user_id+' · '+member.message_count+' 条新发言');n.value=member.user_id;return n}))
  if((data.discovery_members||[]).some(m=>m.user_id===discoveryPrevious))$('discovery-member').value=discoveryPrevious
  text('discovery-status',(data.discovery_members||[]).length?'这些成员已达到门槛，尚无本角色在本群的记忆。':'暂时没有达到门槛的新成员；不会请求模型。')
  for(const [id,key] of [['threshold','threshold'],['keep','keep'],['interval','interval_minutes'],['daily','daily_limit']])$('maintenance-'+id).value=data[key]
  const previous=$('maintenance-member').value
  $('maintenance-member').replaceChildren(...data.members.map(member=>{const n=node('option','','QQ '+member.user_id+' · '+member.count+' 条');n.value=member.user_id;return n}))
  if(data.members.some(m=>m.user_id===previous))$('maintenance-member').value=previous
  text('maintenance-status',data.enabled?'自动整理已开启；仅在记忆或有效新发言达到各自门槛时调用模型。':'自动整理已关闭，可按需手动整理。')
  const labels={applied:'已整理',unchanged:'无需改动',failed:'未完成，原记忆保留',interrupted:'被中断，未重试',cancelled:'状态已变化，未覆盖',restored:'已恢复原记录',generating:'正在整理'}
  $('maintenance-history').replaceChildren(...data.entries.map(item=>{
    const counts=['applied','unchanged','restored'].includes(item.state)?item.before_notes.length+' → '+item.after_notes.length+' 条':'原 '+item.before_notes.length+' 条保留'
    const box=node('article','memory-entry');box.append(node('strong','','QQ '+item.user_id+' · '+(item.kind==='discover'?'初次发现 · ':'')+(labels[item.state]||item.state)),node('small','muted',date(item.started_at)+' · '+(item.automatic?'自动':'手动')+' · '+counts+(item.kind==='discover'?' · 参考 '+item.source_count+' 条原发言':'')),node('p','muted',item.reason))
    const detail=node('details'),summary=node('summary','','查看整理前后记录');detail.append(summary,node('strong','','整理前'))
    if(!item.before_notes.length)detail.append(node('p','muted','没有旧记忆。'))
    item.before_notes.forEach(n=>detail.append(node('p','',n.text)));detail.append(node('strong','','整理后'))
    item.after_notes.forEach(n=>detail.append(node('p','',n.text)));box.append(detail)
    if(item.can_restore){const button=node('button','secondary','恢复整理前记录');button.type='button';button.addEventListener('click',()=>{if(confirm('恢复这位成员在本次整理前的记忆？'))void maintenanceChange('restore',{id:item.id})});box.append(button)}
    return box
  }))
  if(!data.entries.length)$('maintenance-history').append(node('p','empty','还没有整理记录。已有内容与备份保存在本机。'))
  maintenanceControls()
}
async function maintenanceChange(operation,fields){
  const scope=maintenanceScope,request=gmState.request
  if(!maintenanceData||gmState.busy||gmState.loading||!gmSame(scope,gmState.scope))return
  gmState.busy=true;gmControls();text('maintenance-status',['run','discover'].includes(operation)?'正在整理，通常需要几秒至数十秒…':'正在保存…')
  try{await guard(async()=>{
    const result=await api('group-memory-maintenance',{...scope,operation,...fields})
    if(request!==gmState.request||!gmSame(scope,gmState.scope))return
    maintenanceData=result.view;gmState.data=result.memory;gmRender();renderMaintenance()
    const notices={failed:'整理未完成，原记忆已保留',busy:'QQ 正在回复，请空闲后再试',cancelled:'状态已变化，本次没有覆盖记忆',idle:'当前没有符合条件的成员，请重新读取或检查开关',empty:'该成员暂无可整理的旧记忆',unchanged:'本次没有需要保存的新内容，原记忆保留'}
    notify(notices[result.state]||'整理设置或记忆已更新')
  })}finally{gmState.busy=false;gmControls()}
}
$('maintenance-form').addEventListener('submit',event=>{event.preventDefault();void maintenanceChange('configure',{
  revision:maintenanceData?.revision,enabled:$('maintenance-enabled').checked,threshold:Number($('maintenance-threshold').value),keep:Number($('maintenance-keep').value),interval_minutes:Number($('maintenance-interval').value),daily_limit:Number($('maintenance-daily').value),discover_enabled:$('discovery-enabled').checked,discover_min_messages:Number($('discovery-minimum').value)})})
$('maintenance-run').addEventListener('click',()=>{if(confirm('调用一次模型，整理所选成员已有的群友记忆？'))void maintenanceChange('run',{user_id:$('maintenance-member').value})})
$('maintenance-member').addEventListener('change',maintenanceControls)
$('discovery-member').addEventListener('change',maintenanceControls)
$('discovery-run').addEventListener('click',()=>void maintenanceChange('discover',{user_id:$('discovery-member').value}))
