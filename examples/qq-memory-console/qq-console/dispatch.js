'use strict'
const dispatchState={bot:'',user:'',data:null,request:0,busy:false}
function dispatchControls(){
  const locked=dispatchState.busy||!dispatchState.data
  $('dispatch-owner').disabled=dispatchState.busy
  $('dispatch-reload').disabled=dispatchState.busy
  $('dispatch-form').querySelectorAll('input,select,button').forEach(n=>{n.disabled=locked})
}
async function loadDispatch(){
  if(dispatchState.busy)return
  dispatchState.busy=true;dispatchState.data=null;dispatchControls();text('dispatch-status','正在读取设置与群目录…');const request=++dispatchState.request
  try{
    const health=await (await fetch('/health')).json(),overview=await api('overview')
    if(request!==dispatchState.request)return
    const old=$('dispatch-owner').value
    $('dispatch-owner').replaceChildren(...overview.settings.allowed_users.map(id=>{const option=node('option','',id);option.value=id;return option}))
    if(overview.settings.allowed_users.includes(old))$('dispatch-owner').value=old
    const user=$('dispatch-owner').value
    if(!user||!health.botId){dispatchState.data=null;text('dispatch-status','请先连接机器人，并在私聊白名单添加你的账号。');return}
    const data=await api('dispatch?'+new URLSearchParams({bot_id:health.botId,user_id:user}))
    if(request!==dispatchState.request)return
    dispatchState.bot=health.botId;dispatchState.user=user;dispatchState.data=data;renderDispatch()
  }finally{dispatchState.busy=false;dispatchControls()}
}
function dispatchDefaults(){
  const selected=[...$('dispatch-groups').querySelectorAll('input:checked')].map(n=>n.value),old=$('dispatch-default').value
  const options=[node('option','','未设置：需要明确指定群')];options[0].value=''
  for(const group of dispatchState.data.available_groups)if(selected.includes(group.group_id)){
    const option=node('option','',group.name+'（'+group.group_id+'）');option.value=group.group_id;options.push(option)
  }
  $('dispatch-default').replaceChildren(...options)
  if(selected.includes(old))$('dispatch-default').value=old
}
function renderDispatch(){
  const data=dispatchState.data;if(!data)return
  $('dispatch-enabled').checked=data.enabled
  text('dispatch-status',(data.group_enabled?'群聊总开关已开启。':'群聊总开关关闭，当前不会发送。')+' '+(data.enabled?'此账号派发已开启。':'此账号派发尚未开启。'))
  $('dispatch-groups').replaceChildren(...data.available_groups.map(group=>{
    const label=node('label','toggle'),check=document.createElement('input');check.type='checkbox';check.value=group.group_id;check.checked=Object.hasOwn(data.groups,group.group_id)
    check.addEventListener('change',dispatchDefaults);label.append(check,document.createTextNode(group.name+'（'+group.group_id+'）'));return label
  }))
  if(!data.available_groups.length)$('dispatch-groups').append(node('p','empty','没有可选群。请先让机器人加入群，并在“群聊”设置授权该群。'))
  dispatchDefaults();$('dispatch-default').value=data.default_group_id
  const labels={prepared:'已准备，未发送',sending:'发送中',sent:'已送达',uncertain:'结果未确认，不重发',cancelled:'已取消'}
  $('dispatch-history').replaceChildren(...data.entries.map(row=>{
    const box=node('article','memory-entry');box.append(node('strong','',row.group_name+' · '+(labels[row.state]||row.state)),
      node('p','muted',date(row.created_at)+(row.mentions.length?' · @ '+row.mentions.join('、'):'')),node('p','',row.text))
    if(row.error)box.append(node('p','muted',row.error));return box
  }))
  if(!data.entries.length)$('dispatch-history').append(node('p','empty','暂无派发记录。'))
}
$('dispatch-owner').addEventListener('change',()=>guard(loadDispatch))
$('dispatch-reload').addEventListener('click',()=>guard(loadDispatch))
$('dispatch-form').addEventListener('submit',event=>{
  event.preventDefault();if(dispatchState.busy||!dispatchState.data)return
  dispatchState.busy=true;dispatchControls();const data=dispatchState.data,bot=dispatchState.bot,user=dispatchState.user
  void guard(async()=>{
    const result=await api('dispatch',{bot,user,revision:data.revision,enabled:$('dispatch-enabled').checked,
      group_ids:[...$('dispatch-groups').querySelectorAll('input:checked')].map(n=>n.value),default_group_id:$('dispatch-default').value})
    if(bot===dispatchState.bot&&user===dispatchState.user){dispatchState.data=result;renderDispatch();notify('派发设置已保存，未发送任何群消息。')}
  }).finally(()=>{dispatchState.busy=false;dispatchControls()})
})
