'use strict'
function monthDayOptions(){return '<option value="0">月末（当月最后一天）</option>'+Array.from({length:31},(_,i)=>`<option value="${i+1}"${i===0?' selected':''}>${i+1}日</option>`).join('')}
function reminderRecurrence(item){if(item.year_month!=null)return '每年'+item.year_month+'月'+(item.month_day===0?'最后一天':item.month_day+'日（无此日则跳过）');return item.month_day!=null?(item.month_day===0?'每月最后一天':'每月'+item.month_day+'日（无此日则跳过）'):item.weekdays?.length?'每周'+item.weekdays.map(day=>'一二三四五六日'[day-1]).join('、'):'每天'}
const reminderEditor={target:null,busy:false,initial:''}
const reminderDialog=node('dialog');reminderDialog.id='reminder-edit-dialog'
reminderDialog.innerHTML=`<form id="reminder-edit-form"><h2>修改提醒</h2><p id="reminder-edit-scope" class="muted"></p><p class="muted">保留原计划编号和记录。重复计划修改后从下一次未来时间生效；暂停中的计划修改后仍暂停。单次和重复计划不能互换。</p><label>提醒内容<textarea id="reminder-edit-text" rows="3" maxlength="200" required></textarea></label><label>计划类型<select id="reminder-edit-mode"><option value="once">单次提醒</option><option value="daily">每天</option><option value="weekly">每周指定日期</option><option value="monthly">每月固定日期</option><option value="yearly">每年／生日</option></select></label><label id="reminder-edit-at-field">北京时间<input id="reminder-edit-at" type="datetime-local"></label><label id="reminder-edit-clock-field">固定北京时间<input id="reminder-edit-clock" type="time" step="60"></label><fieldset id="reminder-edit-days" hidden><legend>每周哪几天（至少选一天）</legend><div class="option-grid">${[...'一二三四五六日'].map((name,index)=>`<label class="toggle"><input name="edit-reminder-weekday" type="checkbox" value="${index+1}">周${name}</label>`).join('')}</div></fieldset><label id="reminder-edit-month-field" hidden>日期<select id="reminder-edit-month">${monthDayOptions()}</select></label><p id="reminder-edit-calendar-note" class="muted"></p><label id="reminder-edit-year-field" hidden>年度月份<select id="reminder-edit-year">${yearMonthOptions()}</select></label>${limitFields("reminder-edit")}<p id="reminder-edit-error" class="status-attention" role="alert" hidden></p><div class="binding-actions"><button id="reminder-edit-save" class="primary" type="submit">保存修改</button><button id="reminder-edit-close" class="secondary" type="button">关闭</button></div></form>`
document.body.append(reminderDialog)
function yearMonthOptions(){return Array.from({length:12},(_,i)=>`<option value="${i+1}">${i+1}月</option>`).join('')}
function limitFields(prefix){return `<fieldset id="${prefix}-limits" hidden><legend>重复提醒的结束条件（可选）</legend><label>截止日期（北京时间，含当天）<input id="${prefix}-end" type="date"></label><label>累计发送尝试次数上限<input id="${prefix}-max" type="number" min="0" max="1000" step="1" value="0"></label><p class="muted">0次表示不限；未确认的发送也计入，过期或取消的轮次不计入。修改计划不重置累计次数。两项都填时，以先达到的条件为准。</p></fieldset>`}
function repeatSchedule(mode,edit=false){
  const prefix=edit?'reminder-edit':'reminder'
  return {daily_at:$(edit?'reminder-edit-clock':'reminder-daily').value,
    ...(mode==='weekly'?{weekdays:edit?editDays():[...document.querySelectorAll('[name=reminder-weekday]:checked')].map(n=>Number(n.value))}:['monthly','yearly'].includes(mode)?{month_day:Number($(edit?'reminder-edit-month':'reminder-monthday').value)}:{}),
    ...(mode==='yearly'?{year_month:Number($(prefix+'-year').value)}:{}),
    ...(state.overview?.capabilities.reminder_end_conditions?{end_date:$(prefix+'-end').value||'',max_occurrences:Number($(prefix+'-max').value||0)}:{})}
}


function reminderManageScope(group){
  return group?{bot_id:groupReminderState.bot,group_id:groupReminderState.group}:reminderFields()
}
function editDays(){return [...reminderDialog.querySelectorAll('[name=edit-reminder-weekday]:checked')].map(input=>Number(input.value))}
function editScheduleKey(){
  const mode=$('reminder-edit-mode').value
  return JSON.stringify([mode,mode==='once'?$('reminder-edit-at').value:$('reminder-edit-clock').value,mode==='weekly'?editDays():[],['monthly','yearly'].includes(mode)?Number($('reminder-edit-month').value):null,mode==='yearly'?Number($('reminder-edit-year').value):null,$('reminder-edit-end').value,Number($('reminder-edit-max').value||0)])
}
function calendarHint(mode){return mode==='yearly'?'按公历的月份和日期每年提醒；请选择有效月日。2月29日跳过非闰年；月末表示所选月份的最后一天。':'每月支持1～31日或月末。29～31日遇到不存在的日期则跳过该月；选择月末则按当月最后一天。'}
function reminderEditFields(){
  const mode=$('reminder-edit-mode').value
  $('reminder-edit-at-field').hidden=mode!=='once';$('reminder-edit-at').required=mode==='once'
  $('reminder-edit-clock-field').hidden=mode==='once';$('reminder-edit-clock').required=mode!=='once'
  $('reminder-edit-days').hidden=mode!=='weekly'
  $('reminder-edit-month-field').hidden=!['monthly','yearly'].includes(mode)
  $('reminder-edit-year-field').hidden=mode!=='yearly'
  text('reminder-edit-calendar-note',['monthly','yearly'].includes(mode)?calendarHint(mode):'')
  $('reminder-edit-limits').hidden=mode==='once'||!state.overview?.capabilities.reminder_end_conditions
}
function openReminderEditor(item,group){
  const scope={...reminderManageScope(group)}
  reminderEditor.target={item:{...item,weekdays:[...(item.weekdays||[])]},group,scope}
  $('reminder-edit-scope').textContent=(group?'群 '+scope.group_id:'好友 '+scope.user_id)+' · '+item.id+' · 版本 '+item.revision
  $('reminder-edit-text').value=item.text
  const recurring=Boolean(item.daily_at)
  for(const option of $('reminder-edit-mode').options)option.disabled=(recurring?option.value==='once':option.value!=='once')||(option.value==='monthly'&&state.overview?.capabilities.monthly_reminders!==true)||(option.value==='yearly'&&state.overview?.capabilities.yearly_reminders!==true)
  $('reminder-edit-mode').value=recurring?(item.year_month!=null?'yearly':item.month_day!=null?'monthly':item.weekdays?.length?'weekly':'daily'):'once'
  $('reminder-edit-at').value=new Date((item.due_at+8*3600)*1000).toISOString().slice(0,16)
  $('reminder-edit-clock').value=item.daily_at||'20:00'
  $('reminder-edit-month').value=String(item.month_day??1)
  $('reminder-edit-year').value=String(item.year_month??1)
  $('reminder-edit-end').value=item.end_date||''
  $('reminder-edit-max').value=String(item.max_occurrences||0)
  reminderDialog.querySelectorAll('[name=edit-reminder-weekday]').forEach(input=>{input.checked=(item.weekdays||[]).includes(Number(input.value))})
  $('reminder-edit-error').hidden=true;reminderEditFields();reminderEditor.initial=editScheduleKey()
  reminderDialog.showModal()
}
async function manageReminder(item,group,operation,fields={},scope=reminderManageScope(group)){
  const result=await api(group?'group-reminders':'reminders',{...scope,operation,id:item.id,revision:item.revision,...fields})
  const currentScope=reminderManageScope(group)
  if(JSON.stringify(currentScope)===JSON.stringify(scope)){
    if(group){groupReminderState.request++;groupReminderState.data=result.view;renderGroupReminders()}
    else{reminderState.request++;reminderState.data=result.view;renderReminders()}
  }
  notify(result.changed?({'edit':'提醒已修改','pause':'提醒已暂停，保留计划和名额','resume':'提醒已恢复，从未来时间继续'})[operation]:'提醒内容或状态没有变化')
}
function appendReminderManagement(card,item,group=false){
  if(!state.overview?.capabilities.reminder_management||!Number.isInteger(item.revision)||item.series_id)return
  const eligible=item.daily_at?['active','paused'].includes(item.state):['pending','claimed','paused'].includes(item.state)
  if(!eligible)return
  const actions=node('div','binding-actions')
  const edit=node('button','secondary','修改提醒');edit.type='button';edit.addEventListener('click',()=>openReminderEditor(item,group))
  const action=item.state==='paused'?'resume':'pause',toggle=node('button','secondary',action==='pause'?'暂停提醒':'恢复提醒');toggle.type='button'
  toggle.addEventListener('click',()=>{toggle.disabled=true;void guard(()=>manageReminder(item,group,action)).finally(()=>{toggle.disabled=false})})
  actions.append(edit,toggle);card.append(actions)
  if(item.state==='paused')card.append(node('p','muted',item.daily_at?'暂停中保留名额；恢复只安排下一个未来轮次，不补发。':'暂停中保留名额；原时间已过时，先修改为未来时间再恢复。'))
}
function reminderHistoryLine(item){
  const stateLabel={active:'运行中',pending:'待发送',claimed:'待发送',paused:'已暂停',cancelled:'已停止',completed:'已完成'}[item.state]||item.state
  const time=item.daily_at?reminderRecurrence(item)+' '+item.daily_at+'（北京时间）':reminderDate(item.due_at)
  return stateLabel+' · '+time+reminderBounds(item)+' · '+item.text
}
function appendReminderHistory(container,data){
  if(!Array.isArray(data.changes)||!data.changes.length)return
  const details=node('details','reminder-change-history');details.append(node('summary','','修改记录（最近 '+data.changes.length+' 次）'))
  const owner=container.id==='group-reminder-list'?groupReminderState:reminderState,key=data.bot_id+':'+(data.group_id||data.user_id)
  details.open=owner.historyScope===key&&owner.historyOpen===true
  details.addEventListener('toggle',()=>{if(details.isConnected){owner.historyScope=key;owner.historyOpen=details.open}})
  for(const entry of data.changes){
    const record=node('article','memory-entry')
    record.append(node('strong','',({'edit':'修改','pause':'暂停','resume':'恢复'})[entry.operation]+' · '+entry.reminder_id+' · 版本 '+entry.revision),
      node('small','muted',reminderDate(entry.created_at)),node('p','','之前：'+reminderHistoryLine(entry.before)),node('p','','之后：'+reminderHistoryLine(entry.after)))
    details.append(record)
  }
  container.append(details)
}
$('reminder-edit-mode').addEventListener('change',reminderEditFields)
$('reminder-edit-close').addEventListener('click',()=>{if(!reminderEditor.busy)reminderDialog.close()})
reminderDialog.addEventListener('cancel',event=>{if(reminderEditor.busy)event.preventDefault()})
$('reminder-edit-form').addEventListener('submit',event=>{
  event.preventDefault();if(reminderEditor.busy||!reminderEditor.target)return
  void (async()=>{
    const target=reminderEditor.target,mode=$('reminder-edit-mode').value,days=editDays()
    $('reminder-edit-error').hidden=true
    if(mode==='monthly'&&state.overview?.capabilities.monthly_reminders!==true){$('reminder-edit-error').textContent='每月提醒后台尚未加载';$('reminder-edit-error').hidden=false;return}
    if(mode==='yearly'&&state.overview?.capabilities.yearly_reminders!==true){$('reminder-edit-error').textContent='年度提醒后台尚未加载';$('reminder-edit-error').hidden=false;return}
    if(mode==='weekly'&&!days.length){$('reminder-edit-error').textContent='每周提醒请至少选择一天';$('reminder-edit-error').hidden=false;return}
    const textValue=$('reminder-edit-text').value.trim(),unchanged=editScheduleKey()===reminderEditor.initial
    const schedule=unchanged?null:mode==='once'?{at:$('reminder-edit-at').value}:repeatSchedule(mode,true)
    reminderEditor.busy=true;reminderDialog.querySelectorAll('input,select,textarea,button').forEach(input=>{input.disabled=true})
    try{await manageReminder(target.item,target.group,'edit',{text:textValue,schedule},target.scope);reminderDialog.close()}
    catch(error){$('reminder-edit-error').textContent=error.message+'；未自动重试。可关闭后刷新列表重新打开。';$('reminder-edit-error').hidden=false}
    finally{reminderEditor.busy=false;reminderDialog.querySelectorAll('input,select,textarea,button').forEach(input=>{input.disabled=false});
      const recurring=Boolean(target.item.daily_at);for(const option of $('reminder-edit-mode').options)option.disabled=(recurring?option.value==='once':option.value!=='once')||(option.value==='monthly'&&state.overview?.capabilities.monthly_reminders!==true)||(option.value==='yearly'&&state.overview?.capabilities.yearly_reminders!==true)}
  })()
})

const reminderView = node('section', 'view'); reminderView.id='view-reminders'; reminderView.hidden=true
reminderView.innerHTML = `<article class="card"><h2>好友私聊定时提醒</h2>
<p class="muted">仅向你选择的已有白名单好友发送固定文字，不调用模型，不发语音、引用或表情。可在QQ私聊使用：/提醒 20分钟 喝水、/提醒 18:30 吃饭、/提醒列表、/取消提醒 r_编号。</p>
<label class="media-field">提醒会话<select id="reminder-scope"></select></label><p id="reminder-scope-info" class="muted"></p>
<div id="reminder-natural-settings" hidden><label class="toggle"><input id="reminder-natural" type="checkbox">理解这位好友的自然语言提醒（默认关闭）</label><p class="muted">打开后，可在普通聊天说“半小时后提醒我喝水”“我还有哪些提醒”“取消刚才那个喝水提醒”。随同一次正常回复解释，不增加独立识别请求，但使用正常聊天额度并增加少量提醒上下文。只处理本次明确的新请求；时间、内容或对象不清楚时先问清，只在明确要求每天、每周、每月或每年重复时创建对应计划，不自动推测重复。引用、附件、网页和旧聊天不会自行排程。角色只参考、查看和取消自己创建的提醒；控制台与 /提醒列表 可管理这位好友的全部预约。关闭此开关不取消已有提醒；/提醒指令仍不调用模型。</p><p id="reminder-natural-weekly" class="muted" role="status">正在读取每周自然语言提醒能力…</p></div>
<p class="muted">时间均为北京时间。QQ网关约每20秒检查；电脑、Amadeus和QQ需运行。暂停、免打扰和回复队列忙时顺延，超过预约时间15分钟则标记过期，不补发旧提醒。发送结果未确认不自动重发；进入发送阶段后可能无法取消。</p></article>
<article class="card"><h2>创建好友私聊提醒</h2><p id="reminder-management-status" class="muted" role="status"></p><p id="reminder-weekly-note" class="muted" role="status" hidden>每周提醒后台尚未加载；当前仍可使用原单次和每日提醒。新版加载后刷新控制台即可。</p><form id="reminder-create"><div class="option-grid"><label>时间方式<select id="reminder-mode"><option value="relative">多少分钟后</option><option value="at">指定北京时间</option><option value="daily">每天固定时间</option><option id="reminder-weekly-option" value="weekly" disabled>每周指定日期</option><option id="reminder-monthly-option" value="monthly" disabled>每月固定日期</option><option id="reminder-yearly-option" value="yearly" disabled>每年／生日</option></select></label><label id="reminder-minutes-field">几分钟后<input id="reminder-minutes" type="number" value="20" min="1" max="43200" step="1" required></label><label id="reminder-at-field" hidden>北京时间<input id="reminder-at" type="datetime-local"></label></div>
<fieldset id="reminder-weekdays-field" hidden><legend>每周哪几天（至少选一天）</legend><div class="option-grid"><label class="toggle"><input type="checkbox" name="reminder-weekday" value="1">周一</label><label class="toggle"><input type="checkbox" name="reminder-weekday" value="2">周二</label><label class="toggle"><input type="checkbox" name="reminder-weekday" value="3">周三</label><label class="toggle"><input type="checkbox" name="reminder-weekday" value="4">周四</label><label class="toggle"><input type="checkbox" name="reminder-weekday" value="5">周五</label><label class="toggle"><input type="checkbox" name="reminder-weekday" value="6">周六</label><label class="toggle"><input type="checkbox" name="reminder-weekday" value="7">周日</label></div></fieldset><label id="reminder-monthday-field" hidden>日期<select id="reminder-monthday">${monthDayOptions()}</select></label><label id="reminder-year-field" hidden>年度月份<select id="reminder-year">${yearMonthOptions()}</select></label>${limitFields("reminder")}<p id="reminder-monthly-note" class="muted"></p><label id="reminder-daily-field" hidden>重复提醒的北京时间<input id="reminder-daily" type="time" value="20:00" step="60"></label><label class="media-field">提醒内容<textarea id="reminder-text" maxlength="200" rows="3" required placeholder="例如：该喝水了"></textarea></label><p class="muted">单次预约最多提前30天，内容200字；每好友最多5条、每机器人最多20条待办。每天、每周、每月或每年计划可设置结束条件，未设置时持续到手动停止，其他方式只发送一次；每项重复计划占一个待办名额。每周仅在勾选日期提醒；每月可选1～31日或月末，无此日期跳过该月，错过不积压，创建后可查看下次时间。</p><button id="reminder-save" class="primary" type="submit">创建提醒</button></form></article>
<article class="card"><h2>好友待办与最近记录</h2><p id="reminder-count" class="muted" role="status"></p><div id="reminder-list" class="memory-list"></div></article>`
document.querySelector('main').insertBefore(reminderView,document.querySelector('main>footer'))
const reminderState={scope:'',data:null,busy:false,request:0,creation:null}
function reminderDate(value){return new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(new Date(value*1000))+'（北京时间）'}
function reminderFields(){const [bot_id,user_id]=reminderState.scope.split(':');return {bot_id,user_id}}
function reminderControls(){
  const disabled=reminderState.busy||!reminderState.data
  reminderView.querySelectorAll('input,textarea,select,button').forEach(n=>{if(!n.closest('#group-reminder-card'))n.disabled=disabled})
  $('reminder-scope').disabled=reminderState.busy
  $('reminder-weekly-option').disabled=state.overview?.capabilities.weekly_reminders!==true
  $('reminder-weekly-note').hidden=state.overview?.capabilities.weekly_reminders===true
  $('reminder-yearly-option').disabled=state.overview?.capabilities.yearly_reminders!==true
  $('reminder-monthly-option').disabled=state.overview?.capabilities.monthly_reminders!==true
  text('reminder-monthly-note',state.overview?.capabilities.monthly_reminders?calendarHint($('reminder-mode').value):'每月提醒后台尚未加载，原单次/每天/每周功能保留。')
  text('reminder-management-status',state.overview?.capabilities.reminder_management?'已支持修改、暂停和恢复。暂停保留名额；修改记录保留，旧版本冲突时先重新读取。也可在原自然语言开关开启时提出明确的新请求。':'修改、暂停和恢复尚未加载；原创建和停止仍可用，新版后台加载后刷新即可。')
  const peer=reminderFields().user_id
  $('reminder-save').disabled=disabled||!state.overview?.settings.allowed_users.includes(peer)
}
function naturalWeeklyHint(){
  return (state.overview?.capabilities.yearly_reminders?'已支持每年／生日，例如“每年5月20日晚上八点提醒我祝妈妈生日快乐”；2月29日跳过非闰年。重复提醒可明确说明截止日期或发送次数，以回执为准。 ':'')+(state.overview?.capabilities.monthly_reminders?'已支持每月自然语言提醒，例如“每月15日晚上八点提醒我回顾”或“每月最后一天晚上八点提醒我回顾”。须明确日期/北京时间/内容，原开关仍需开启；以保存回执为准。 ':'')+(state.overview?.capabilities.natural_weekly_reminders===true
    ?'已支持每周自然语言创建：打开上方开关后，可说“每周一、三、五晚上八点提醒我休息”。需明确星期、北京时间和内容；信息不全时先询问，以保存回执为准。使用正常聊天额度，不另加识别调用。群里仍需本人原生 @。'
    :'每周自然语言创建尚未加载；现有单次和每日自然语言提醒不变，每周仍可用明确指令或下方表单创建。新版后台加载后刷新即可。')
}
function renderReminders(){
  const data=reminderState.data;if(!data)return
  $('reminder-natural-settings').hidden=typeof data.natural_enabled!=='boolean'
  $('reminder-natural').checked=data.natural_enabled===true
  text('reminder-natural-weekly',naturalWeeklyHint())
  const pending=data.active_count??data.entries.filter(n=>['pending','claimed','sending'].includes(n.state)).length
  text('reminder-count','待办（含暂停） '+pending+' / '+data.pending_limit+' 条；显示当前待办和最近记录（最多35条）。')
  text('reminder-scope-info',state.overview?.settings.allowed_users.includes(data.user_id)?'只向当前选择的好友发送，不会转发到群聊。':'此好友已不在白名单：可查看和取消，不能新增或发送。')
  const labels={pending:'待提醒',claimed:'准备发送',sending:'正在发送',sent:'已送达',cancelled:'已取消',expired:'已过期',uncertain:'结果未确认，不自动重发',paused:'已暂停'}
  $('reminder-list').replaceChildren(...data.entries.map(item=>{
    const card=node('article','memory-entry')
    card.append(node('strong','',labels[item.state]||item.state),node('p','',item.text),node('p','muted',reminderDate(item.due_at)),node('small','muted',item.id+' · 创建时角色：'+role(item.character_id)))
    if(item.series_id)card.append(node('small','muted','重复计划的一次记录 · '+item.series_id))
    if(item.source_kind)card.append(node('p','muted','创建方式：'+({natural:'聊天请求',command:'QQ指令',console:'控制台'})[item.source_kind]))
    if(item.series_id&&!item.source_kind)card.append(node('small','muted','重复计划的一次记录 · '+item.series_id))
    if(item.source_quote)card.append(node('small','muted','依据本次原话'),node('blockquote','quoted-message',item.source_quote))
    if(item.reason)card.append(node('p','muted',item.reason))
    if(item.sent_message_id)card.append(node('small','muted','QQ发送编号：'+item.sent_message_id))
    if(!item.series_id&&['pending','claimed','paused'].includes(item.state)){
      const cancel=node('button','secondary','取消这条提醒');cancel.type='button';cancel.addEventListener('click',()=>void reminderChange('cancel',{id:item.id}));card.append(cancel)
    }
    appendReminderManagement(card,item,false)
    return card
  }))
  $('reminder-list').prepend(...dailySeriesCards(data,ident=>void reminderChange('cancel',{id:ident})))
  appendReminderHistory($('reminder-list'),data)
  if(!data.entries.length&&!data.series?.length)$('reminder-list').append(node('p','empty','还没有提醒。查看此页不调用模型，也不会发送消息。'))
  reminderControls()
}
async function loadReminders(){
  await loadGroupReminders()
  if(reminderState.busy)return
  const request=++reminderState.request
  reminderState.busy=true;reminderControls()
  try{
    const {conversations:items}=await api('conversations'),seen=new Set(),options=[]
    for(const item of items){const key=item.bot_id+':'+item.user_id;if(seen.has(key))continue;seen.add(key);options.push(new Option('好友 QQ '+item.user_id+' · 机器人 '+item.bot_id,key))}
    if(!seen.has(reminderState.scope))reminderState.scope=options[0]?.value||''
    $('reminder-scope').replaceChildren(...options);$('reminder-scope').value=reminderState.scope
    if(!reminderState.scope){reminderState.data=null;$('reminder-list').replaceChildren();text('reminder-count','先使用白名单QQ与机器人私聊，再选择已有会话。');return}
    const data=await api('reminders?'+new URLSearchParams(reminderFields()))
    if(request!==reminderState.request)return
    reminderState.data=data;renderReminders()
  }finally{reminderState.busy=false;reminderControls()}
}
async function reminderChange(operation,fields){
  if(reminderState.busy||!reminderState.data)return
  reminderState.busy=true;reminderControls()
  try{await guard(async()=>{
    const result=await api('reminders',{...reminderFields(),operation,...fields})
    reminderState.data=result.view;renderReminders()
    if(operation==='create'){reminderState.creation=null;$('reminder-text').value='';notify('提醒已保存；需保持电脑与QQ运行，暂停和免打扰期间不发送。')}
    else if(operation==='configure')notify(result.view.natural_enabled?'已开启这位好友的自然语言提醒，使用正常聊天额度':'已关闭自然语言提醒，已预约提醒仍保留')
    else notify(result.cancelled?'提醒已取消，记录保留':'提醒已进入发送阶段或状态变化，请核对列表。')
  })}finally{reminderState.busy=false;reminderControls();$('reminder-natural').checked=reminderState.data?.natural_enabled===true}
}
$('reminder-scope').addEventListener('change',()=>{reminderState.scope=$('reminder-scope').value;void guard(loadReminders)})
$('reminder-natural').addEventListener('change',()=>void reminderChange('configure',{revision:reminderState.data.revision,natural_enabled:$('reminder-natural').checked}))
$('reminder-mode').addEventListener('change',()=>{
  const mode=$('reminder-mode').value
  for(const [kind,field,input] of [['relative','reminder-minutes-field','reminder-minutes'],['at','reminder-at-field','reminder-at']]){$(field).hidden=mode!==kind;$(input).required=mode===kind}
  $('reminder-daily-field').hidden=!['daily','weekly','monthly','yearly'].includes(mode);$('reminder-daily').required=['daily','weekly','monthly','yearly'].includes(mode)
  $('reminder-weekdays-field').hidden=mode!=='weekly'
  $('reminder-monthday-field').hidden=!['monthly','yearly'].includes(mode)
  $('reminder-year-field').hidden=mode!=='yearly'
  text('reminder-monthly-note',['monthly','yearly'].includes(mode)?calendarHint(mode):'')
  $('reminder-limits').hidden=!['daily','weekly','monthly','yearly'].includes(mode)||!state.overview?.capabilities.reminder_end_conditions
})
$('reminder-create').addEventListener('submit',event=>{
  event.preventDefault()
  const mode=$('reminder-mode').value,days=[...reminderView.querySelectorAll('[name=reminder-weekday]:checked')].map(n=>Number(n.value))
  if(mode==='yearly'&&state.overview?.capabilities.yearly_reminders!==true){error('年度提醒后台尚未加载，请刷新后再试');return}
  if(mode==='monthly'&&state.overview?.capabilities.monthly_reminders!==true){error('每月提醒后台尚未加载，请刷新后再试');return}
  if(mode==='weekly'&&state.overview?.capabilities.weekly_reminders!==true){error('每周提醒后台尚未加载，请刷新后再试');return}
  if(mode==='weekly'&&!days.length){error('每周提醒请至少选择一天');return}
  const fields={text:$('reminder-text').value.trim(),schedule:['daily','weekly','monthly','yearly'].includes(mode)?repeatSchedule(mode):mode==='at'?{at:$('reminder-at').value}:{minutes:Number($('reminder-minutes').value)}}
  const signature=JSON.stringify({...reminderFields(),...fields})
  if(reminderState.creation?.signature!==signature)reminderState.creation={signature,key:crypto.randomUUID().replaceAll('-','')}
  void reminderChange('create',{...fields,request_key:reminderState.creation.key})
})

const groupReminderCard=node('article','card');groupReminderCard.id='group-reminder-card';groupReminderCard.hidden=true
groupReminderCard.innerHTML=`<h2>群聊提醒</h2><p class="muted">为指定白名单群开启后，成员可原生 @ 机器人并单独发送 /提醒 20分钟 喝水、/提醒 18:30 内容、/提醒列表、/取消提醒 r_编号。不调用模型。到点只在原群 @ 发起人；群内列表只显示本人的待办，成员只能取消自己的任务。本机控制台可查看和取消本群全部提醒。</p><label class="media-field">提醒群<select id="group-reminder-target"></select></label><label class="toggle"><input id="group-reminder-enabled" type="checkbox">启用本群定时提醒（默认关闭）</label><div id="group-reminder-natural-settings" hidden><label class="toggle"><input id="group-reminder-natural" type="checkbox">理解群内自然语言提醒（默认关闭）</label><p class="muted">同时开启本群定时提醒后，成员可原生 @ 机器人说“半小时后提醒我喝水”“我在本群有哪些提醒”“取消刚才那个喝水提醒”。随同一次正常角色回复理解，使用正常聊天额度，不增加独立识别请求。只处理当前成员的新纯文字请求，不处理引用、附件、网页或多人合并消息；模型仅参考本人在本群当前角色下的待办。以【群提醒结果】为准。关闭此开关保留已预约任务，明确指令与到点发送仍不调用模型。</p><p id="group-reminder-natural-weekly" class="muted" role="status">正在读取每周自然语言提醒能力…</p></div><p class="muted">每成员在本群最多2条、每群5条，与私聊共用每机器人20条上限。电脑、Amadeus和QQ需运行；遵守群暂停、白名单和免打扰。关闭此开关会停止新建及到点发送，保留已有任务供查看和取消；超过预约15分钟过期。发送未确认不自动重发，进入发送后可能无法取消。切换群角色不改变预约，固定文字仍发往原群。支持每天或每周固定时间提醒：原生 @ 后发 /提醒 每周 一,三,五 20:00 内容；查看和停止仍用原指令。每周自然语言创建需开启上方开关，并以当前后台能力提示为准。支持 /提醒 每月 15日 20:00 内容 或 /提醒 每月 月末 20:00 内容；无此日的月份跳过。支持 /提醒 每年 5月20日 20:00 生日祝福；2月29日跳过非闰年。重复指令可在时间后、内容前加“共3次”或“截至2026-12-31”。不能替别人预约。</p><p id="group-reminder-count" class="muted" role="status"></p><div id="group-reminder-list" class="memory-list"></div>`
reminderView.prepend(groupReminderCard)
const groupReminderState={bot:'',group:'',data:null,busy:false,request:0}
function groupReminderControls(){groupReminderCard.querySelectorAll('input,button,select').forEach(n=>{n.disabled=groupReminderState.busy||!groupReminderState.data});$('group-reminder-natural').disabled=groupReminderState.busy||!groupReminderState.data?.enabled}
function renderGroupReminders(){
  const data=groupReminderState.data;if(!data)return
  $('group-reminder-enabled').checked=data.enabled
  $('group-reminder-natural-settings').hidden=typeof data.natural_enabled!=='boolean'
  $('group-reminder-natural').checked=data.natural_enabled===true
  text('group-reminder-natural-weekly',naturalWeeklyHint())
  text('group-reminder-count','本群待办（含暂停） '+(data.active_count??data.entries.filter(e=>['pending','claimed','sending'].includes(e.state)).length)+' / '+data.pending_limit+' 条；显示最多35条记录。')
  const labels={pending:'待提醒',claimed:'准备发送',sending:'正在发送',sent:'已送达',cancelled:'已取消',expired:'已过期',uncertain:'结果未确认，不自动重发',paused:'已暂停'}
  $('group-reminder-list').replaceChildren(...data.entries.map(item=>{
    const card=node('article','memory-entry');card.append(node('strong','',labels[item.state]||item.state),node('p','',item.text),node('p','muted',reminderDate(item.due_at)),node('small','muted',item.id+' · 发起人 QQ '+item.user_id+' · 创建时角色：'+role(item.character_id)))
    if(item.series_id&&!item.source_kind)card.append(node('small','muted','重复计划的一次记录 · '+item.series_id))
    if(item.source_quote)card.append(node('small','muted','依据本次原话'),node('blockquote','quoted-message',item.source_quote))
    if(item.reason)card.append(node('p','muted',item.reason))
    if(item.sent_message_id)card.append(node('small','muted','QQ发送编号：'+item.sent_message_id))
    if(!item.series_id&&['pending','claimed','paused'].includes(item.state)){const cancel=node('button','secondary','取消这条群提醒');cancel.type='button';cancel.addEventListener('click',()=>void changeGroupReminder('cancel',{id:item.id}));card.append(cancel)}
    appendReminderManagement(card,item,true)
    return card
  }))
  $('group-reminder-list').prepend(...dailySeriesCards(data,ident=>void changeGroupReminder('cancel',{id:ident}),true))
  appendReminderHistory($('group-reminder-list'),data)
  if(!data.entries.length&&!data.series?.length)$('group-reminder-list').append(node('p','empty','本群还没有提醒。查看此页不调用模型，也不会发送消息。'))
  groupReminderControls()
}
async function loadGroupReminders(){
  if(groupReminderState.busy)return
  const request=++groupReminderState.request
  groupReminderState.busy=true;groupReminderControls()
  try{
    const overview=await api('group-overview');groupReminderCard.hidden=!overview.capabilities?.reminders
    if(groupReminderCard.hidden)return
    const bot=state.overview?.gateway?.botId||overview.conversations[0]?.bot_id||'',groups=overview.settings.allowed_groups
    groupReminderState.bot=bot
    if(!groups.includes(groupReminderState.group))groupReminderState.group=groups[0]||''
    $('group-reminder-target').replaceChildren(...groups.map(id=>new Option('群 '+id,id)));$('group-reminder-target').value=groupReminderState.group
    if(!bot||!groupReminderState.group){groupReminderState.data=null;$('group-reminder-list').replaceChildren();$('group-reminder-enabled').checked=false;text('group-reminder-count','请先登录机器人QQ，并在群聊页保存目标群白名单。');return}
    const data=await api('group-reminders?'+new URLSearchParams({bot_id:bot,group_id:groupReminderState.group}));if(request!==groupReminderState.request)return
    groupReminderState.data=data;renderGroupReminders()
  }catch(error){groupReminderState.data=null;groupReminderCard.hidden=false;$('group-reminder-list').replaceChildren();$('group-reminder-enabled').checked=false;text('group-reminder-count','群提醒暂不可用：'+error.message)}
  finally{groupReminderState.busy=false;groupReminderControls()}
}
async function changeGroupReminder(operation,fields){
  if(groupReminderState.busy||!groupReminderState.data)return
  groupReminderState.busy=true;groupReminderControls()
  try{await guard(async()=>{
    const result=await api('group-reminders',{bot_id:groupReminderState.bot,group_id:groupReminderState.group,operation,...fields})
    groupReminderState.data=result.view;renderGroupReminders()
    notify(operation==='configure'?(Object.hasOwn(fields,'natural_enabled')?(result.view.natural_enabled?'已开启本群自然语言提醒，使用正常聊天额度':'已关闭本群自然语言提醒，已有预约保留'):(result.view.enabled?'本群定时提醒已开启':'本群定时提醒已关闭，预约记录保留')):(result.cancelled?'群提醒已取消':'任务状态已变化或已进入发送，请核对列表'))
  })}finally{groupReminderState.busy=false;groupReminderControls();$('group-reminder-enabled').checked=groupReminderState.data?.enabled===true;$('group-reminder-natural').checked=groupReminderState.data?.natural_enabled===true}
}
$('group-reminder-target').addEventListener('change',()=>{groupReminderState.group=$('group-reminder-target').value;void guard(loadGroupReminders)})
$('group-reminder-enabled').addEventListener('change',()=>void changeGroupReminder('configure',{enabled:$('group-reminder-enabled').checked,revision:groupReminderState.data.revision}))

$('group-reminder-natural').addEventListener('change',()=>void changeGroupReminder('configure',{enabled:groupReminderState.data.enabled,natural_enabled:$('group-reminder-natural').checked,revision:groupReminderState.data.revision}))

function reminderBounds(item){return (item.end_date?' · 截至'+item.end_date:'')+(item.max_occurrences?' · 已尝试 '+(item.attempted_count||0)+' / '+item.max_occurrences+' 次':'')}
function dailySeriesCards(data,cancel,group=false){
  return (data.series||[]).map(item=>{
    const card=node('article','memory-entry'),active=item.state==='active'
    const weekly=Array.isArray(item.weekdays)&&item.weekdays.length>0,kind=item.year_month!=null?'年度提醒':item.month_day!=null?'每月提醒':weekly?'每周提醒':'每日提醒'
    const recurrence=reminderRecurrence(item)
    card.append(node('strong','',kind+(active?' · 进行中':item.state==='paused'?' · 已暂停':item.state==='completed'?' · 已完成':' · 已停止')),node('p','',recurrence+' '+item.daily_at+'（北京时间）'+reminderBounds(item)+' · '+item.text),node('small','',item.id+(group?' · 发起人 QQ '+item.user_id:'')+' · 创建时角色：'+role(item.character_id)))
    if(active)card.append(node('p','muted','下次 '+reminderDate(item.due_at)+' · 已确认送达 '+item.sent_count+' 次'))
    if(item.source_quote)card.append(node('blockquote','quoted-message',item.source_quote))
    appendReminderManagement(card,item,group)
    if(active||item.state==='paused'){const stop=node('button','secondary',group?'停止这项群'+kind:'停止这项'+kind);stop.type='button';stop.addEventListener('click',()=>cancel(item.id));card.append(stop)}
    return card
  })
}
