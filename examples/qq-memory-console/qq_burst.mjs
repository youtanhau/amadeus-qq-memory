/** One bounded ordinary-text burst from a single conversation. */
export const BURST={max_messages:40,private_chars:12000,group_chars:16000,idle_seconds:1}
export const ordinaryText=v=>!v.reply_to&&!v.image_url&&!v.image_urls&&!v.record_file&&!v.video_url&&!v.video_needs_url&&!v.file_info&&!v.forward&&!v.text.trimStart().startsWith('/')&&!/https?:\/\/\S/i.test(v.text)
export const opportunisticText=v=>Boolean(v.group_id)&&!v.mentioned&&!v.called_by_name&&ordinaryText(v)
export async function collectBurst(gateway,value,parts,progress){
  const group=Boolean(value.group_id),key=v=>v.group_id?'group:'+v.bot_id+':'+v.group_id:v.bot_id+':'+v.user_id
  // Link reading uses the existing standalone tool path; do not merge its source away.
  const ordinary=v=>Boolean(v.group_id)===group&&ordinaryText(v)
  const setting=group?'group_merge_window_seconds':'merge_window_seconds',window=gateway.policy()[setting]??2
  if((group&&(gateway.policy().group_response_tier??1)===1)||!Number.isInteger(window)||window<1||window>5||!ordinary(value))return parts
  const until=gateway.arrivals.get(value)+window
  let last=gateway.arrivals.get(value),length=value.text.length
  progress({phase:'collecting',collectCount:1})
  while(true){
    const config=gateway.policy()
    if((group?(config.group_enabled!==true||!(config.allowed_groups||[]).includes(value.group_id)||(config.group_response_tier??1)===1):(config.enabled===false||!config.allowed_users.includes(value.user_id)))||config[setting]===0||value.bot_id!==gateway.onebot.selfId)return parts
    const deadline=Math.min(until,last+BURST.idle_seconds);progress({collectUntil:deadline})
    const index=gateway.collectIndex(value),next=gateway.queue[index]
    if(next){
      if(key(next)!==key(value)||!ordinary(next)||gateway.arrivals.get(next)>deadline||Math.max(...parts.map(v=>v.timestamp),next.timestamp)-Math.min(...parts.map(v=>v.timestamp),next.timestamp)>window||length+2+next.text.length>(group?BURST.group_chars:BURST.private_chars))return parts
      parts.push(gateway.queue.splice(index,1)[0]);length+=2+next.text.length;last=gateway.arrivals.get(next);progress({collectCount:parts.length})
      if(parts.length===BURST.max_messages)return parts
      continue
    }
    const remaining=deadline-gateway.clock();if(remaining<=0)return parts
    await gateway.wait(Math.min(remaining*1000,100))
  }
}
