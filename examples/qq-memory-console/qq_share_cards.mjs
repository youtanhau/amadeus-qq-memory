/** Project known QQ share-card schemas into bounded user-supplied link data. */
const heyboxHosts=new Set(['xiaoheihe.cn','www.xiaoheihe.cn','api.xiaoheihe.cn','xiaoheihe.com','www.xiaoheihe.com'])
const bilibiliHosts=new Set(['bilibili.com','www.bilibili.com','b23.tv'])

export function shareCardParts(parts){
  if(!Array.isArray(parts))return null
  const cards=parts.filter(p=>p?.type==='json')
  if(!cards.length)return parts
  if(cards.length!==1||parts.some(p=>!['text','at','reply','json'].includes(p?.type)))return null
  let card=cards[0].data?.data
  if(typeof card!=='string'||card.length>32768)return null
  try{card=JSON.parse(card)}catch{return null}
  let label,hosts,target,title
  if(card?.app==='com.tencent.tuwen.lua'&&card.view==='news'){
    label='小黑盒';hosts=heyboxHosts;target=card.meta?.news?.jumpUrl;title=card.meta?.news?.title
  }else if(card?.app==='com.tencent.miniapp_01'&&card.view==='view_8C8E89B49BE609866298ADDFF2DBABA4'
      &&card.meta?.detail_1?.appid==='1109937557'){
    // This observed Bilibili template puts the public video URL in qqdocurl;
    // detail_1.url opens the QQ mini-app, and preview is only a decorative cover.
    label='B站';hosts=bilibiliHosts;target=card.meta.detail_1.qqdocurl;title=card.meta.detail_1.desc
  }else return null
  if(typeof target!=='string'||target.length>1500||/[\s\x00-\x1f\x7f\\]/.test(target))return null
  let url
  try{url=new URL(target)}catch{return null}
  if(url.protocol!=='https:'||!hosts.has(url.hostname)||url.username||url.password||url.port)return null
  // A card's decorative title/thumbnail is not an extra browse target or image evidence.
  title=typeof title==='string'?title.replace(/[\x00-\x1f\x7f]/g,' ').trim().slice(0,200):''
  if(/https?:\/\//i.test(title))title=''
  const text='【QQ'+label+'分享卡片；标题仅为分享资料】'+(title?'\n标题：'+title:'')+'\n链接：'+url.href
  return parts.map(p=>p.type==='json'?{type:'text',data:{text}}:p)
}
