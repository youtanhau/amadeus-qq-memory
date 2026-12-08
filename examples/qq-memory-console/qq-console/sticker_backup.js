'use strict'
let stickerBackupPackage=null,stickerBackupPreview=null,stickerBackupBusy=false,stickerBackupStop=false
const backupBot=()=>state.overview?.gateway?.botId||''
function backupLock(busy){
  stickerBackupBusy=busy
  for(const id of ['sticker-backup-export','sticker-backup-file','sticker-backup-preview','sticker-backup-import'])$(id).disabled=busy
  document.querySelectorAll('#sticker-backup-entries input').forEach(input=>{input.disabled=busy})
}
function renderBackupPreview(){
  const list=$('sticker-backup-entries');list.replaceChildren()
  let added=0,conflicts=0,kept=0
  const labels={new:'新增',duplicate:'已有相同资料；保留本地，仅补原图',conflict:'资料冲突；保留本地，仅补原图',removed:'本机已移出或仅缓存；勾选重新收藏，保留本地资料'}
  for(const row of stickerBackupPackage.entries){
    const current=stickerBackupPreview.entries.find(item=>item.id===row.id)
    const card=node('div','memory-entry'),image=node('img');image.src=row.image;image.alt=row.manual?.title||row.automatic.title;image.className='backup-image';image.loading='lazy'
    card.append(image,node('strong','',image.alt))
    for(const name of ['manual','automatic'])if(current[name]){
      const incoming=row[name],status=current[name].status,input=node('input'),label=node('label','toggle')
      input.type='checkbox';input.dataset.id=row.id;input.dataset.library=name;input.dataset.removed=String(status==='removed')
      input.checked=status==='new'||(current.image_missing&&status!=='removed')
      label.append(input,document.createTextNode((name==='manual'?'手动共用：':'QQ 自动：')+labels[status]+(name==='automatic'&&status==='new'&&!incoming.enabled?'（导入后停用）':'')))
      card.append(label)
      const describe=value=>Object.entries(value).map(([key,value])=>({title:'名称',tags:'标签',use_when:'适合',avoid_when:'避免',enabled:'启用状态'}[key]||key)+'：'+String(value)).join(' · ')
      const detail=node('details'),summary=node('summary','','查看备份与本地资料');detail.append(summary,node('p','muted','备份：'+describe(incoming)))
      if(current[name].current)detail.append(node('p','muted','本地：'+describe(current[name].current)))
      card.append(detail)
      if(status==='new')added++;else if(status==='conflict')conflicts++;else kept++
    }
    if(current.image_missing)card.append(node('small','muted','本机缺少原图；勾选资料时会同时补回图片。'))
    list.append(card)
  }
  text('sticker-backup-summary',`${stickerBackupPackage.entries.length} 张图片 · 新增资料 ${added} 项 · 冲突 ${conflicts} 项 · 已有或已移出 ${kept} 项。已有编辑与自动停用状态均保留；请核对勾选后导入。`)
  $('sticker-backup-preview').hidden=false;$('sticker-backup-import').hidden=false
}
async function previewStickerBackup(){
  const bot=backupBot()
  stickerBackupPreview=null;$('sticker-backup-import').hidden=true;$('sticker-backup-preview').hidden=false
  const {backupMetadata}=await import('/sticker_backup_file.mjs')
  const result=await api('stickers',{operation:'backup_preview',expected_bot_id:bot,entries:stickerBackupPackage.entries.map(backupMetadata)})
  stickerBackupPreview={...result,bot};renderBackupPreview()
}
$('sticker-backup-export').addEventListener('click',()=>guard(async()=>{
  if(stickerBackupBusy)return
  backupLock(true)
  try{
    const {createStickerBackup}=await import('/sticker_backup_file.mjs'),catalog=state.stickerCatalog
    if(!catalog)throw Error('请先刷新表情库')
    const {manual,automatic}=filteredStickers(catalog)
    const body=await createStickerBackup(manual,automatic,backupBot(),async id=>(await api('stickers',{operation:'image',id})).image,(current,total)=>text('sticker-backup-status',`正在读取本机原图 ${current} / ${total}…`))
    const link=node('a');link.href=URL.createObjectURL(new Blob([body],{type:'application/json;charset=utf-8'}));link.download='Amadeus-表情库备份-'+new Date().toISOString().slice(0,10)+'.json'
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);text('sticker-backup-status','备份已生成，请在浏览器下载位置查看。恢复时选择此 JSON 文件。')
  }catch(error){text('sticker-backup-status','备份未生成：'+error.message)}finally{backupLock(false)}
}))
$('sticker-backup-file').addEventListener('change',()=>guard(async()=>{
  if(stickerBackupBusy)return
  const file=$('sticker-backup-file').files[0]
  stickerBackupPackage=null;stickerBackupPreview=null;$('sticker-backup-entries').replaceChildren();text('sticker-backup-summary','')
  $('sticker-backup-preview').hidden=true;$('sticker-backup-import').hidden=true
  if(!file)return
  backupLock(true)
  try{
    const {parseStickerBackup,BACKUP_BYTES}=await import('/sticker_backup_file.mjs')
    if(file.size>BACKUP_BYTES)throw Error('备份文件不能超过 32 MB')
    stickerBackupPackage=await parseStickerBackup(await file.text(),(current,total)=>text('sticker-backup-status',`正在校验原图 ${current} / ${total}…`))
    await previewStickerBackup();text('sticker-backup-status','校验与预览完成，尚未写入收藏。')
  }catch(error){text('sticker-backup-status','未导入：'+error.message)}finally{backupLock(false)}
}))
$('sticker-backup-preview').addEventListener('click',()=>guard(async()=>{
  if(stickerBackupBusy||!stickerBackupPackage)return
  backupLock(true)
  try{await loadStickers();await previewStickerBackup();text('sticker-backup-status','已重新读取本机状态，尚未导入。')}
  catch(error){text('sticker-backup-status','预览失败：'+error.message)}finally{backupLock(false)}
}))
$('sticker-backup-import').addEventListener('click',()=>guard(async()=>{
  if(stickerBackupBusy||!stickerBackupPreview)return
  const selected=[]
  for(const row of stickerBackupPackage.entries){
    const choices=[...document.querySelectorAll('#sticker-backup-entries input')].filter(input=>input.dataset.id===row.id&&input.checked)
    if(choices.length)selected.push({row,choices:choices.map(input=>({name:input.dataset.library,removed:input.dataset.removed==='true'}))})
  }
  if(!selected.length){text('sticker-backup-status','请至少勾选一项资料。');return}
  const bot=stickerBackupPreview.bot;stickerBackupStop=false;backupLock(true);$('sticker-backup-stop').hidden=false
  let completed=0,changed=0,retained=0,repaired=0,failed=''
  try{
    for(const {row,choices} of selected){
      if(stickerBackupStop)break
      text('sticker-backup-status',`正在导入 ${completed+1} / ${selected.length} 张；已完成 ${completed} 张…`)
      const result=await api('stickers',{operation:'backup_restore',expected_bot_id:bot,entry:{id:row.id,manual:choices.some(c=>c.name==='manual')?row.manual:null,automatic:choices.some(c=>c.name==='automatic')?row.automatic:null},image:row.image,restore_removed:choices.some(c=>c.name==='manual'&&c.removed)})
      completed++;changed+=['manual','automatic'].filter(key=>['added','restored'].includes(result[key])).length;retained+=['manual','automatic'].filter(key=>result[key]==='kept').length;repaired+=Number(result.image_repaired)
    }
  }catch(error){failed=error.message}
  finally{
    $('sticker-backup-stop').hidden=true
    try{await loadStickers();await previewStickerBackup()}catch(error){failed+=(failed?'；':'')+'状态重读失败：'+error.message}
    text('sticker-backup-status',`已确认完成 ${completed} / ${selected.length} 张，新增或重新收藏 ${changed} 项，保留已有 ${retained} 项，补回原图 ${repaired} 张。`+(failed?'已停止：'+failed+'；当前失败项可能尚未确认，请重新预览，不会自动重试。':stickerBackupStop?'已停止后续导入；已完成的项目保留。':'导入完成。'))
    backupLock(false)
  }
}))
$('sticker-backup-stop').addEventListener('click',()=>{stickerBackupStop=true;text('sticker-backup-status','等待当前图片返回后停止，已完成项目保留…')})
