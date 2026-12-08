'use strict'
const videoState={role:'',data:null,bot:'',proactive:null,busy:false,request:0}
function videoTextControls(locked=false){for(const id of ['video-subtitles','video-audio-transcript'])if($(id))$(id).disabled=locked||!videoState.data?.text_features}
function setupVideoPanel(){
  const section=node('div');section.id='video-panel'
  section.innerHTML=`<details class="card reading-module"><summary>视频观看与自动记忆</summary><div class="reading-module-content"><p class="muted">观看视频时可以抽帧、读取字幕或本地转写音轨。问起 B 站视频的具体时间时，会在指定时段取画面。开启自动保存后，普通观看可随回复生成摘要和感想。</p>
  <form id="video-settings"><label>观看方式<select id="video-mode"><option value="off">关闭画面，只读简介</option><option value="auto">自动（当前使用抽帧）</option><option value="frames">抽帧观看</option></select></label><label>每个视频抽帧数<input id="video-frames" type="number" min="1" max="12" required></label><label>最长视频时长（秒）<input id="video-seconds" type="number" min="10" max="1200" required></label><label class="toggle"><input id="video-automatic" type="checkbox">自动保存观看摘要与角色感想</label><div id="video-text-settings"><label class="toggle"><input id="video-subtitles" type="checkbox">优先读取视频现有字幕</label><label class="toggle"><input id="video-audio-transcript" type="checkbox">无可用字幕时，本地转写音轨（最多60秒）</label><p id="video-text-note" class="muted">正在读取功能状态…</p><p class="muted">音轨转写默认关闭。普通观看从开头转写，按时段补读从你指定的时间开始。开启后可能加载本地识别模型并增加等待时间。字幕只取一条优先中文的字幕轨，最多4000字/200条；转写不保证准确。字幕和转写会增加聊天输入长度，仍使用同一次观看回复，不额外请求模型整理。</p></div><button type="submit">保存视频设置</button></form></div></details>
  <details class="card reading-module"><summary>长期观看记忆</summary><div class="reading-module-content"><p class="muted">可以按标题和主题找旧笔记。画面和字幕各自显示实际取得的范围。公开视频按角色使用，QQ 附件只在原会话使用。不保存原始视频、音频或整段字幕。</p><form id="video-search-form"><input id="video-search" maxlength="100" placeholder="搜索视频标题、主题或摘要…"><button type="submit">搜索记忆</button></form><div id="video-notes" class="memory-list"></div></div></details>
  <details class="card reading-module"><summary>主动开话题（群聊）</summary><div class="reading-module-content"><p class="muted">沿用原版冷场、随机间隔与概率机制，默认关闭。启用后可根据阅读／观看记忆在白名单群主动说话，也可以保持沉默。此开关与定时阅读独立。</p><form id="proactive-settings"><label class="toggle"><input id="proactive-enabled" type="checkbox">允许主动在白名单群开话题</label><label>最短检查间隔（分钟）<input id="proactive-min" type="number" min="1" max="1440" required></label><label>最长检查间隔（分钟）<input id="proactive-max" type="number" min="1" max="1440" required></label><label>群冷场时间（分钟）<input id="proactive-idle" type="number" min="5" max="1440" required></label><label>每次检查触发概率（%）<input id="proactive-probability" type="number" min="0" max="100" required></label><label>每日最多模型判断次数<input id="proactive-limit" type="number" min="1" max="6" required></label><button type="submit">保存主动设置</button></form><div id="proactive-runs" class="memory-list"></div></div></details>`
  $('reading-content').append(section)
  $('video-settings').addEventListener('submit',event=>{event.preventDefault();void videoSave()})
  $('video-search-form').addEventListener('submit',event=>{event.preventDefault();void guard(()=>loadVideoPanel(readingState.role,$('video-search').value.trim()))})
  $('proactive-settings').addEventListener('submit',event=>{event.preventDefault();void proactiveSave()})
}
async function loadVideoPanel(role,q=''){
  const request=++videoState.request
  const overview=state.overview||await api('overview'),bot=overview.gateway?.botId||''
  const [data,proactive]=await Promise.all([api('video?'+new URLSearchParams({character_id:role,...(q?{q}:{})})),bot?api('proactive?'+new URLSearchParams({bot_id:bot})):null])
  if(request!==videoState.request||role!==readingState.role)return
  Object.assign(videoState,{role,data,bot,proactive});renderVideoPanel()
}
function renderVideoPanel(){
  const d=videoState.data;if(!d)return
  $('video-mode').value=d.mode;$('video-frames').value=d.frames;$('video-seconds').value=d.max_seconds;$('video-automatic').checked=d.automatic
  $('video-subtitles').checked=d.subtitles??true;$('video-audio-transcript').checked=d.audio_transcript===true
  videoTextControls()
  text('video-text-note',d.text_features?(d.audio_limit||'当前本地识别器可用。保存后会使用这里的字幕与音轨设置。'):'后台尚未加载字幕和音轨功能，当前使用抽帧。')
  $('video-notes').replaceChildren(...d.entries.map(entry=>{
    const box=node('article','memory-entry'),remove=node('button','secondary danger','删除记忆'),basis=entry.text_basis||{}
    const coverage=[]
    if(entry.sampled_times.length)coverage.push(entry.sampled_times.length+' 张抽帧')
    if(basis.kind==='subtitles')coverage.push((basis.automatic?'自动':'')+'字幕 '+basis.language)
    if(basis.kind==='local_asr')coverage.push('本地音轨转写 '+basis.start+'～'+basis.end+' 秒')
    if(!entry.sampled_times.length&&basis.kind)coverage.push('仅视频开头的文字')
    if(basis.truncated)coverage.push('文字已截断')
    box.append(node('strong','',entry.title),node('p','muted',[date(entry.watched_at),entry.scope==='public'?'公开视频':'原 QQ 会话可见',...coverage].join(' · ')),node('p','',entry.summary),node('p','','她的感想：'+entry.impression),node('small','muted','主题：'+entry.topics.join('、')))
    const href=readingSourceLink(entry.url);if(href){const a=node('a','','打开来源');a.href=href;a.target='_blank';a.rel='noopener noreferrer';box.append(a)}
    for(const h of entry.highlights)box.append(node('p','muted',h.at+'秒：'+h.text))
    remove.type='button';const role=videoState.role
    remove.addEventListener('click',()=>{if(confirm('删除这条观看记忆？'))void videoChange('video',{character_id:role,operation:'remove',id:entry.id,revision:entry.revision},role)})
    box.append(remove);return box
  }))
  if(!d.entries.length)$('video-notes').append(node('p','empty','暂无匹配的观看记忆。'))
  const p=videoState.proactive
  $('proactive-settings').querySelectorAll('input,button').forEach(e=>e.disabled=!p)
  if(p){$('proactive-enabled').checked=p.enabled;for(const [id,key] of [['min','min_minutes'],['max','max_minutes'],['idle','idle_minutes'],['probability','probability'],['limit','daily_limit']])$('proactive-'+id).value=p[key]
    $('proactive-runs').replaceChildren(...p.entries.map(r=>node('p','muted',date(r.started_at)+' · 群'+r.group_id+' · '+({silent:'选择安静',sent:'已发送',cancelled:'已取消',uncertain:'结果未确认',generated:'等待发送',generating:'正在判断',failed:'本次失败'}[r.state]||r.state)+(r.reply?'：'+r.reply:''))))}
}
async function videoChange(path,body,role){
  if(videoState.busy||readingState.loading||role!==readingState.role)return
  videoState.busy=true;readingControls()
  try{await guard(async()=>{const value=await api(path,body);if(role!==readingState.role)return
    if(path==='video')videoState.data=value;else videoState.proactive=value
    renderVideoPanel();notify('已保存')})}finally{videoState.busy=false;readingControls()}
}
async function videoSave(){if(!videoState.data)return;return videoChange('video',{character_id:videoState.role,operation:'configure',revision:videoState.data.revision,mode:$('video-mode').value,frames:Number($('video-frames').value),max_seconds:Number($('video-seconds').value),automatic:$('video-automatic').checked,...(videoState.data.text_features?{subtitles:$('video-subtitles').checked,audio_transcript:$('video-audio-transcript').checked}:{})},videoState.role)}
async function proactiveSave(){if(!videoState.proactive)return;const body={bot_id:videoState.bot,revision:videoState.proactive.revision,enabled:$('proactive-enabled').checked};for(const [id,key] of [['min','min_minutes'],['max','max_minutes'],['idle','idle_minutes'],['probability','probability'],['limit','daily_limit']])body[key]=Number($('proactive-'+id).value);return videoChange('proactive',body,videoState.role)}
setupVideoPanel()
