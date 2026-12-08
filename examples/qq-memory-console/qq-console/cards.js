'use strict'
const cardState={catalog:null,current:null,dirty:false,busy:false,editRevision:0}
const cardHistory={epoch:0,busy:false,preview:null}
const historyPanel=node('details','card-versions')
historyPanel.innerHTML=`<summary>人物卡版本历史</summary>
  <p id="card-versions-note" class="muted" role="status"></p>
  <button id="load-card-versions" type="button" class="secondary">读取历史版本</button>
  <label class="media-field">修改前保存的版本<select id="card-version-select" disabled></select></label>
  <button id="compare-card-version" type="button" class="secondary" disabled>比较当前保存版本</button>
  <div id="card-version-preview" hidden><p id="card-version-summary" class="muted"></p><pre id="card-version-diff"></pre>
  <label class="toggle"><input id="confirm-card-version" type="checkbox">已核对差异，用这个版本替换当前人物卡；先保留当前版本</label>
  <button id="restore-card-version" type="button" class="secondary" disabled>保留当前版本并恢复所选旧版</button></div>
  <p class="muted">从启用后的下一次正常修改开始留存，不追溯之前的编辑。只恢复名称和人设文字，不改变角色身份、QQ绑定、头像、声线、历史或记忆。记录不自动删除，页面显示最近100个不同内容版本；内置和高级角色保持只读。编辑草稿时先保存或重新读取，再比较恢复。</p>`
$('card-editor').append(historyPanel)
function cardDirty(value=true){cardState.editRevision++;cardState.dirty=value;text('card-draft-state',value?'有未保存的修改':'');updateCardCount();invalidateCardComparison()}
function cardHistoryControls(){
  const c=cardState.current,available=cardState.catalog?.versions_available&&c&&!c.readonly&&!c.isNew&&!cardState.dirty&&!cardState.busy&&!cardHistory.busy
  $('load-card-versions').disabled=!available
  $('card-version-select').disabled=!available||!$('card-version-select').options.length
  $('compare-card-version').disabled=!available||!$('card-version-select').value
  $('confirm-card-version').disabled=!available||!cardHistory.preview?.has_changes
  $('restore-card-version').disabled=!available||!cardHistory.preview?.has_changes||!$('confirm-card-version').checked
}
function invalidateCardComparison(){
  cardHistory.epoch++;cardHistory.preview=null;$('card-version-preview').hidden=true;$('confirm-card-version').checked=false
  cardHistoryControls()
}
function resetCardHistory(){
  invalidateCardComparison();historyPanel.open=false;$('card-version-select').replaceChildren()
  text('card-versions-note',!cardState.catalog?.versions_available?'版本功能已安装，当前后台尚未加载。':cardState.current?.readonly||cardState.current?.isNew?'保存后的可编辑人物卡支持版本历史。':'修改前自动保留旧版；点击读取历史版本查看。')
  cardHistoryControls()
}
function cardBusy(value){
  cardState.busy=value
  for(const id of ['card-name','card-persona','new-card','reload-cards','copy-card','import-card','export-card'])$(id).disabled=value
  $('save-card').disabled=value||!!cardState.current?.readonly;cardHistoryControls()
}
function updateCardCount(){text('card-length',[...$('card-persona').value].length+' / 7900 字')}
function cardCanLeave(){return !cardState.dirty||confirm('放弃这张人物卡尚未保存的修改？')}
function showCard(card){
  cardState.current=card
  const readonly=!!card.readonly
  $('card-name').value=card.name;$('card-persona').value=card.persona
  $('card-name').readOnly=readonly;$('card-persona').readOnly=readonly
  $('save-card').disabled=readonly||cardState.busy
  $('copy-card').disabled=card.copyable===false||cardState.busy
  $('export-card').disabled=card.copyable===false||cardState.busy
  text('card-editor-title',card.isNew?'新人物卡':card.name)
  text('card-source',card.source||'Amadeus 共用角色库 · '+card.character_id)
  text('card-readonly-note',readonly?(card.error||'内置或高级角色只读。可复制为新人物卡，再编辑名称、性格、语气及对话示例。'):'编辑的是共用角色资料。新建卡保存后可立即在 QQ 中绑定；修改已经使用过的角色卡，需要在任务结束后重启 Amadeus 才能让所有通道加载新设定。')
  $('card-editor').hidden=false;cardDirty(false);renderCardList();resetCardHistory()
}
function renderCardList(){
  if(!cardState.catalog)return
  const filter=$('card-filter').value.trim().toLocaleLowerCase(),rows=[]
  for(const card of cardState.catalog.cards){
    rows.push({...card,key:card.character_id,persona:card.card_text,readonly:!card.editable||!card.valid,
      source:'Amadeus 共用角色库 · '+card.character_id})
  }
  for(const template of cardState.catalog.templates){
    rows.push({...template,key:template.template_id,readonly:true,copyable:true,
      source:template.source+' · '+template.license+' · 原文 '+template.source_revision})
  }
  const matches=rows.filter(c=>!filter||[c.name,c.key,c.persona].join(' ').toLocaleLowerCase().includes(filter))
  $('card-list').replaceChildren(...matches.map(card=>{
    const button=node('button','conversation'+(cardState.current?.key===card.key?' selected':'')),title=node('strong','',card.name)
    button.type='button';button.append(title,node('small','',card.template_id?'QQ-agent 原版模板 · 只读':card.valid?(card.editable?'已安装 · 可编辑':'已安装 · 只读'):'角色不可用'))
    button.addEventListener('click',()=>{if(!cardState.busy&&cardCanLeave())showCard(card)})
    return button
  }))
  text('card-list-count',matches.length+' / '+rows.length)
  if(!matches.length)$('card-list').append(node('p','empty','没有匹配的人物卡'))
}
async function loadCards(force=false){
  if(cardState.busy)return
  if(cardState.dirty&&!force){notify('人物卡有未保存的修改，已保留草稿；需要丢弃时点击“重新读取人物卡”');return}
  const editRevision=cardState.editRevision,catalog=await api('character-cards');cardState.catalog=catalog
  state.characters=catalog.cards.filter(c=>c.valid).map(c=>({character_id:c.character_id,name:c.name}))
  renderCardList()
  if(editRevision!==cardState.editRevision){notify('列表已更新，正在编辑的人物卡草稿已保留');return}
  const key=cardState.current?.key,selected=catalog.cards.find(c=>c.character_id===key)
  if(selected)showCard({...selected,key:selected.character_id,persona:selected.card_text,readonly:!selected.editable||!selected.valid})
  else if(catalog.templates.some(c=>c.template_id===key)){const c=catalog.templates.find(c=>c.template_id===key);showCard({...c,key:c.template_id,readonly:true,source:c.source+' · '+c.license+' · 原文 '+c.source_revision})}
  else if(catalog.cards.length){const c=catalog.cards.find(c=>c.character_id===state.overview?.character.character_id)||catalog.cards[0];showCard({...c,key:c.character_id,persona:c.card_text,readonly:!c.editable||!c.valid})}
}
function newCard(name='',persona='',source='本机新建'){
  showCard({key:'draft',isNew:true,readonly:false,name,persona,source,copyable:true});cardDirty()
  $('card-name').focus()
}
$('card-filter').addEventListener('input',renderCardList)
for(const id of ['card-name','card-persona'])$(id).addEventListener('input',()=>cardDirty())
$('new-card').addEventListener('click',()=>{if(!cardState.busy&&cardCanLeave())newCard()})
$('copy-card').addEventListener('click',()=>{const c=cardState.current;if(!cardState.busy&&c&&cardCanLeave())newCard([...$('card-name').value].slice(0,122).join('')+'（副本）',$('card-persona').value,c.source||'本机角色副本')})
$('reload-cards').addEventListener('click',()=>{if(cardCanLeave())void guard(()=>loadCards(true))})
$('card-form').addEventListener('submit',event=>{
  event.preventDefault();const current=cardState.current;if(!current||current.readonly||cardState.busy)return
  const data={operation:current.isNew?'create':'update',name:$('card-name').value,persona:$('card-persona').value,
    ...(!current.isNew?{character_id:current.character_id,revision:current.revision}:{})}
  cardBusy(true)
  void guard(async()=>{
    const {card}=await api('character-cards',data)
    showCard({...card,key:card.character_id,persona:card.persona,readonly:!card.editable})
    cardState.busy=false;await loadCards(true)
    notify(current.isNew?'人物卡已保存；到会话记录或群聊选择并保存回复角色后使用。声音和头像需另行配置。':'人物卡已保存；已使用角色请在当前任务结束后重启 Amadeus，加载新设定。')
  }).finally(()=>cardBusy(false))
})
$('export-card').addEventListener('click',()=>{void guard(async()=>{
  const c=cardState.current;if(!c)return
  const {cardFile}=await import('/character_card_file.mjs')
  const notice='\n\nQQ-agent-derived material notice:\n'
  const source=String(c.source||'Amadeus 本机人物卡').split(notice)[0].slice(0,1500)+notice+(cardState.catalog?.template_notice||'MIT; Copyright (c) 2026 Kondius')
  const blob=new Blob([cardFile({name:$('card-name').value,persona:$('card-persona').value,source})],{type:'application/json;charset=utf-8'})
  const link=node('a');link.href=URL.createObjectURL(blob);link.download='Amadeus-character-card.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)
  notify('已导出当前编辑框内容；不包含声音、头像、聊天历史或 QQ 绑定')
})})

$('load-card-versions').addEventListener('click',()=>void guard(async()=>{
  if($('load-card-versions').disabled)return
  invalidateCardComparison();const epoch=cardHistory.epoch,c=cardState.current
  cardHistory.busy=true;cardHistoryControls()
  try{
    const data=await api('character-cards',{operation:'versions',character_id:c.character_id})
    if(epoch!==cardHistory.epoch)return
    if(data.current_revision!==c.revision)throw Error('人物卡已在其他窗口修改，请重新读取人物卡；现有草稿未改动')
    $('card-version-select').replaceChildren(...data.entries.map(entry=>{
      const option=node('option','',date(entry.captured_at)+' · '+entry.name+' · '+entry.persona_chars+'字 · '+entry.revision.slice(0,8));option.value=entry.revision;return option
    }))
    text('card-versions-note',data.entries.length?'显示 '+data.entries.length+' / '+data.total_files+' 个留存版本；损坏或不可读 '+data.unreadable+' 个。':data.total_files?'未读到可用旧版；检测到 '+data.total_files+' 个历史文件，其中损坏或不可读 '+data.unreadable+' 个，请保留原文件并检查版本目录。':'暂无历史版本；首次正常修改后会保留修改前的人设。')
  }finally{cardHistory.busy=false;cardHistoryControls()}
}))
$('card-version-select').addEventListener('change',invalidateCardComparison)
$('confirm-card-version').addEventListener('change',cardHistoryControls)
$('compare-card-version').addEventListener('click',()=>void guard(async()=>{
  if($('compare-card-version').disabled)return
  invalidateCardComparison();const epoch=cardHistory.epoch,c=cardState.current,version=$('card-version-select').value
  cardHistory.busy=true;cardHistoryControls()
  try{
    const data=await api('character-cards',{operation:'compare_version',character_id:c.character_id,version_revision:version,revision:c.revision})
    if(epoch!==cardHistory.epoch)return
    cardHistory.preview=data;$('card-version-preview').hidden=false
    text('card-version-summary',data.has_changes?'当前保存版本 → '+date(data.captured_at)+' 留存版本。减号是将被替换的内容，加号是恢复后的内容。':'所选版本与当前名称、人设一致，无需恢复。')
    text('card-version-diff',data.diff||'没有内容差异。')
  }finally{cardHistory.busy=false;cardHistoryControls()}
}))
$('restore-card-version').addEventListener('click',()=>void guard(async()=>{
  if($('restore-card-version').disabled)return
  const c=cardState.current,preview=cardHistory.preview
  invalidateCardComparison();cardBusy(true)
  try{
    const {card}=await api('character-cards',{operation:'restore_version',character_id:c.character_id,version_revision:preview.version_revision,revision:preview.current_revision})
    showCard({...card,key:card.character_id,persona:card.persona,readonly:!card.editable})
    cardState.busy=false;await loadCards(true)
    notify('人物卡旧版已恢复，恢复前的人设已留存；已使用角色请在任务结束后重启 Amadeus 加载。')
  }finally{cardBusy(false)}
}))
$('import-card').addEventListener('change',()=>{void guard(async()=>{
  const file=$('import-card').files[0];$('import-card').value='';if(!file||cardState.busy||!cardCanLeave())return
  if(file.size>65536)throw Error('请选择不超过 64 KB 的人物卡 JSON')
  const {parseCardFile}=await import('/character_card_file.mjs'),value=parseCardFile(JSON.parse(await file.text()))
  newCard(value.name,value.persona,value.source);notify('人物卡已读入草稿，点击保存后才创建新角色；不覆盖原卡')
})})
