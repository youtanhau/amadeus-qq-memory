/** Portable generic sticker data; no settings, account IDs or source messages. */
export const BACKUP_BYTES=32*1024*1024
const AUTO={title:40,tags:80,use_when:120,avoid_when:120}
const keys=(value,names)=>value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).length===names.length&&names.every(key=>Object.hasOwn(value,key))
const text=(value,max,empty=false,controls=false)=>typeof value==='string'&&[...value].length<=max&&(empty||value.trim())&&(controls||!/[\x00-\x1f]/.test(value))
export function validateBackupEntry(value){
  if(!keys(value,['id','manual','automatic','image'])||!(/^[a-f0-9]{64}$/).test(value.id)||(!value.manual&&!value.automatic))throw Error('备份条目格式或图片编号无效')
  if(value.manual!==null&&(!keys(value.manual,['title','tags'])||!text(value.manual.title,100)||!text(value.manual.tags,120,true,true)))throw Error('备份手动收藏资料无效')
  if(value.automatic!==null&&(!(keys(value.automatic,[...Object.keys(AUTO),'enabled'])||keys(value.automatic,[...Object.keys(AUTO),'enabled','category']))||!['art','sticker'].includes(value.automatic.category??'sticker')||typeof value.automatic.enabled!=='boolean'||Object.entries(AUTO).some(([key,max])=>!text(value.automatic[key],max,key==='tags'))))throw Error('备份自动收藏使用条件无效')
  if(typeof value.image!=='string'||value.image.length>4*1024*1024+64||!/^data:image\/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(value.image))throw Error('备份图片格式或大小无效')
  return value
}
export function backupMetadata(value){return {id:value.id,manual:value.manual,automatic:value.automatic}}
async function verifyBackupImage(row){
  validateBackupEntry(row)
  let decoded
  try{decoded=atob(row.image.slice(row.image.indexOf(',')+1))}catch{throw Error('备份图片编码无效')}
  if(decoded.length>3*1024*1024)throw Error('备份单张图片不能超过 3 MB')
  const digest=await crypto.subtle.digest('SHA-256',Uint8Array.from(decoded,c=>c.charCodeAt(0)))
  if(Array.from(new Uint8Array(digest),v=>v.toString(16).padStart(2,'0')).join('')!==row.id)throw Error('备份图片校验失败，文件可能损坏')
}
export async function parseStickerBackup(source,onProgress=()=>{}){
  if(typeof source!=='string'||new Blob([source]).size>BACKUP_BYTES)throw Error('备份文件不能超过 32 MB')
  let value
  try{value=JSON.parse(source)}catch{throw Error('请选择本应用的 JSON 备份包；HTML 表情册不能恢复导入')}
  if(!keys(value,['format','version','exported_at','entries'])||value.format!=='amadeus.qq-stickers'||value.version!==1||typeof value.exported_at!=='string'||!Number.isFinite(Date.parse(value.exported_at))||!Array.isArray(value.entries)||!value.entries.length||value.entries.length>1000)throw Error('备份格式或版本不支持，单包须有 1～1000 张图片')
  const ids=new Set()
  for(const [index,row] of value.entries.entries()){
    validateBackupEntry(row)
    if(ids.has(row.id))throw Error('备份包内出现重复图片编号')
    ids.add(row.id);onProgress(index+1,value.entries.length)
    await verifyBackupImage(row)
  }
  return value
}
export async function createStickerBackup(manual,automatic,bot,readImage,onProgress=()=>{}){
  if(!/^[1-9]\d{4,11}$/.test(bot||''))throw Error('请先登录当前机器人 QQ 再备份')
  const entries=new Map()
  for(const row of manual)entries.set(row.id,{id:row.id,manual:{title:row.title,tags:row.tags},automatic:null,image:''})
  for(const row of automatic.filter(row=>row.scope===bot+':shared')){
    const value=entries.get(row.asset_id)||{id:row.asset_id,manual:null,automatic:null,image:''}
    value.automatic={...Object.fromEntries(Object.keys(AUTO).map(key=>[key,row[key]])),enabled:Boolean(row.enabled),category:row.category??'sticker'};entries.set(row.asset_id,value)
  }
  if(!entries.size||entries.size>1000)throw Error('当前筛选在此机器人下须有 1～1000 张图片；可清空筛选或分批备份')
  let size=0,index=0
  for(const row of entries.values()){
    onProgress(++index,entries.size);row.image=await readImage(row.id);await verifyBackupImage(row)
    size+=new Blob([JSON.stringify(row)]).size
    if(size>BACKUP_BYTES-1024)throw Error('备份超过 32 MB，请筛选后分批备份')
  }
  const result=JSON.stringify({format:'amadeus.qq-stickers',version:1,exported_at:new Date().toISOString(),entries:[...entries.values()]})
  if(new Blob([result]).size>BACKUP_BYTES)throw Error('备份超过 32 MB，请筛选后分批备份')
  return result
}
