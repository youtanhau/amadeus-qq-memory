/** Local waiting-message journal. Started requests are never replayed after a crash. */
import fs from 'node:fs'
import path from 'node:path'
export const inboxKey=v=>(v.group_id?'group:'+v.bot_id+':'+v.group_id:v.bot_id+':'+v.user_id)+':'+v.message_id
const portraitKey=receipt=>receipt.bot_id+':'+receipt.id
const validPortraitReceipt=receipt=>receipt && Object.keys(receipt).length===4
  && typeof receipt.bot_id==='string' && /^[1-9]\d{4,11}$/.test(receipt.bot_id)
  && typeof receipt.id==='string' && /^[a-f0-9]{32}$/.test(receipt.id)
  && typeof receipt.message_id==='string' && /^-?[1-9]\d{0,19}$/.test(receipt.message_id)
  && typeof receipt.portrait_image==='boolean'

export class QQInbox {
  constructor(file){
    this.file=file;this.entries=[];this.recovered=0
    this.portraitReceipts=[]
    if(fs.existsSync(file)){
      if(fs.statSync(file).size>8*1024*1024)throw Error('inbox_file_too_large')
      const data=JSON.parse(fs.readFileSync(file,'utf8'))
      if(data.version!==1||!Array.isArray(data.entries)||data.entries.length>384)throw Error('invalid_inbox_file')
      this.entries=data.entries
      if(data.portrait_receipts!==undefined){
        const receipts=data.portrait_receipts
        if(!Array.isArray(receipts)||receipts.length>384||!receipts.every(validPortraitReceipt)
          ||new Set(receipts.map(portraitKey)).size!==receipts.length)throw Error('invalid_portrait_receipts')
        this.portraitReceipts=receipts
      }
      const seen=new Set()
      for(const entry of this.entries){
        if(!entry?.value||entry.key!==inboxKey(entry.value)||!Number.isFinite(entry.arrival)||!['waiting','started','uncertain'].includes(entry.state))throw Error('invalid_inbox_entry')
        if(seen.has(entry.key))throw Error('duplicate_inbox_entry');seen.add(entry.key)
        if(entry.state==='started')entry.state='uncertain'
      }
      this.save()
    }
  }
  save(entries=this.entries,portraitReceipts=this.portraitReceipts){
    const data=JSON.stringify({version:1,entries,portrait_receipts:portraitReceipts});if(Buffer.byteLength(data)>8*1024*1024)throw Error('inbox_file_too_large')
    fs.mkdirSync(path.dirname(this.file),{recursive:true})
    const temporary=this.file+'.'+process.pid+'.tmp',fd=fs.openSync(temporary,'w')
    try{fs.writeFileSync(fd,data);fs.fsyncSync(fd)}finally{fs.closeSync(fd)}
    fs.renameSync(temporary,this.file)
    this.entries=entries
    this.portraitReceipts=portraitReceipts
  }
  enqueue(value,arrival){
    const key=inboxKey(value),old=this.entries.find(e=>e.key===key)
    if(old){if(JSON.stringify(old.value)!==JSON.stringify(value))throw Error('inbox_identity_conflict');return false}
    const kept=this.entries.filter(e=>e.state!=='uncertain'||e.value.timestamp>=arrival-300)
    if(kept.length>=384)throw Error('inbox_capacity')
    this.save([...kept,{key,value,arrival,state:'waiting'}]);return true
  }
  start(values){const keys=new Set(values.map(inboxKey));if([...keys].some(key=>!this.entries.some(e=>e.key===key)))throw Error('inbox_entry_missing');this.save(this.entries.map(e=>keys.has(e.key)?{...e,state:'started'}:e))}
  finish(values){const keys=new Set(values.map(inboxKey));this.save(this.entries.filter(e=>!keys.has(e.key)))}
  recordPortraitReceipt(receipt){
    if(!validPortraitReceipt(receipt))throw Error('invalid_portrait_receipt')
    const existing=this.portraitReceipts.find(item=>portraitKey(item)===portraitKey(receipt))
    if(existing){
      if(existing.message_id!==receipt.message_id||existing.portrait_image!==receipt.portrait_image)throw Error('portrait_receipt_conflict')
      return
    }
    if(this.portraitReceipts.length>=384)throw Error('portrait_receipts_full')
    this.save(this.entries,[...this.portraitReceipts,receipt])
  }
  finishPortraitReceipt(bot,id){
    const keep=this.portraitReceipts.filter(item=>item.bot_id!==bot||item.id!==id)
    if(keep.length!==this.portraitReceipts.length)this.save(this.entries,keep)
  }
  pendingPortraitReceipts(bot){return this.portraitReceipts.filter(item=>item.bot_id===bot)}
  recover(bot,validate,now){
    const recovered=[]
    const entries=this.entries.map(entry=>{
      if(entry.state!=='waiting')return entry
      if(entry.value.bot_id!==bot||entry.value.timestamp<now-300||!validate(entry.value,now))return {...entry,state:'uncertain'}
      recovered.push(entry);return entry
    })
    this.save(entries);this.recovered+=recovered.length;return recovered
  }
  snapshot(){return {enabled:true,waiting:this.entries.filter(e=>e.state==='waiting').length,started:this.entries.filter(e=>e.state==='started').length,uncertain:this.entries.filter(e=>e.state==='uncertain').length,recovered:this.recovered}}
}
