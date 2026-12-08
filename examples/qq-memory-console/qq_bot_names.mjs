/** Own-account QQ nickname and per-group card, read from the existing OneBot client. */
const uin=value=>/^[1-9]\d{4,11}$/.test(String(value))
const name=value=>typeof value==='string'&&value.trim()&&value.trim().length<=100?value.trim():''
export class QQBotNames {
  constructor(onebot,policy,clock=()=>Date.now()/1000){this.onebot=onebot;this.policy=policy;this.clock=clock;this.groups=new Map();this.pending=new Map();this.bot='';this.login=null;this.loginPending=null}
  bind(){
    const bot=this.onebot.selfId||''
    if(bot!==this.bot){this.bot=bot;this.groups.clear();this.pending.clear();this.login=null;this.loginPending=null}
    return bot
  }
  names(group){
    const bot=this.bind();if(!bot||!this.policy().allowed_groups?.includes(String(group)))return []
    const row=this.groups.get(String(group)),login=this.login?.bot===bot?this.login.nickname:name(this.onebot.selfInfo?.nickname)
    return [...new Set([login,...(row&&this.clock()-row.at<120?row.names:[])].filter(Boolean))]
  }
  async ensure(group){
    group=String(group);const bot=this.bind()
    if(!this.onebot.connected||!uin(bot)||!uin(group)||!this.policy().allowed_groups?.includes(group))return []
    const row=this.groups.get(group)
    if(row&&this.clock()-row.at<60)return this.names(group)
    if(this.pending.has(group))return this.pending.get(group)
    const promise=(async()=>{
      let names=[]
      try{
        const value=await this.onebot.call('get_group_member_info',{group_id:Number(group),user_id:Number(bot)},2000)
        if(String(value?.user_id)!==bot||(value.group_id!=null&&String(value.group_id)!==group))throw Error('identity_mismatch')
        names=[name(value.card),name(value.nickname)].filter(Boolean)
      }catch{}
      if(this.bind()===bot)this.groups.set(group,{at:this.clock(),names})
      return this.names(group)
    })()
    this.pending.set(group,promise)
    try{return await promise}finally{if(this.pending.get(group)===promise)this.pending.delete(group)}
  }
  async refresh(){
    const bot=this.bind();if(!this.onebot.connected||!uin(bot))return
    if(!this.login||this.clock()-this.login.at>=60){
      if(!this.loginPending){
        const pending=(async()=>{
          try{
            const value=await this.onebot.call('get_login_info',{},2000)
            if(String(value?.user_id)===bot&&this.bind()===bot)this.login={bot,nickname:name(value.nickname),at:this.clock()}
          }catch{if(this.bind()===bot)this.login={bot,nickname:name(this.onebot.selfInfo?.nickname),at:this.clock()}}
        })()
        this.loginPending=pending
        void pending.finally(()=>{if(this.loginPending===pending)this.loginPending=null})
      }
      await this.loginPending
    }
    await Promise.allSettled((this.policy().allowed_groups||[]).slice(0,20).map(group=>this.ensure(group)))
  }
}
export function nameCalled(text,names){return names.some(value=>name(value)&&text.toLowerCase().includes(value.toLowerCase()))}
