/** Bounded local batch diagnostics. No text, token estimates or persistence. */
const elapsed=(start,end)=>Number.isFinite(start)&&Number.isFinite(end)?Math.max(0,end-start):null
const average=values=>values.length?values.reduce((sum,value)=>sum+value,0)/values.length:null
export class QQReplyTiming {
  constructor(){this.samples=[]}
  finish(value){
    if(!Number.isFinite(value.backend_start))return
    this.samples.push({identity:value.identity?{...value.identity}:null,ended_at:value.ended_at,scope:value.scope,kind:value.kind,outcome:value.outcome,
      originals:value.originals,queue_seconds:elapsed(value.arrived,value.backend_start),
      backend_seconds:elapsed(value.backend_start,value.backend_end),delivery_seconds:elapsed(value.delivery_start,value.end),
      total_seconds:elapsed(value.arrived,value.end)})
    if(this.samples.length>30)this.samples.shift()
  }
  forTurn(turn){
    const row=[...this.samples].reverse().find(({identity})=>identity&&identity.scope===turn.kind
      &&identity.bot_id===turn.bot_id&&identity.target_id===turn.target_id&&identity.message_id===turn.message_id
      &&(!identity.turn_id||identity.turn_id===turn.id))
    if(!row||turn.restored_at)return null
    const {identity,...sample}=row;return {...sample}
  }
  snapshot(){
    const successes=this.samples.filter(row=>row.kind==='dialogue'&&row.outcome==='sent')
    const mean=key=>average(successes.map(row=>row[key]).filter(Number.isFinite))
    const totals=successes.map(row=>row.total_seconds).filter(Number.isFinite).sort((a,b)=>a-b)
    return {capacity:30,completed_batches:this.samples.length,successful_dialogue_batches:successes.length,
      mean:{queue_seconds:mean('queue_seconds'),backend_seconds:mean('backend_seconds'),delivery_seconds:mean('delivery_seconds'),total_seconds:mean('total_seconds')},
      median_total_seconds:totals.length?(totals[Math.floor((totals.length-1)/2)]+totals[Math.floor(totals.length/2)])/2:null,
      max_total_seconds:totals.length?totals.at(-1):null,samples:this.samples.map(({identity,...row})=>({...row})).reverse()}
  }
}
