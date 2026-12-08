/** Format only the records already selected and loaded by the local console. */
const statuses = {generating:'正在生成',generated:'已生成，未发送',held:'暂存，等待发送许可',sending:'正在发送',sent:'已发送',failed:'回复失败',uncertain:'结果未确认',cancelled:'已取消，未发送',observed:'本地观察，未发送',silent:'模型决定不发言'}

function literal(value) {
  // A Markdown file must display messages, never reinterpret their HTML or
  // headings as part of the document. Fences are longer than any in the text.
  const text = String(value ?? '').replace(/\r\n?/g,'\n')
  const runs = text.match(/`+/g) || []
  const fence = '`'.repeat(Math.max(3, ...runs.map(run=>run.length+1)))
  return fence + '\n' + text + '\n' + fence
}

export function historyExport(payload, format) {
  if (format === 'json') return {body:JSON.stringify(payload,null,2),mime:'application/json',extension:'json'}
  if (format !== 'markdown') throw Error('不支持的导出格式')
  const c=payload.conversation,group=Boolean(c.group_id)
  const lines=[group?'# Amadeus QQ 群聊天记录':'# Amadeus QQ 聊天记录','',
    '导出时间：'+payload.exported_at, '导出范围：'+payload.scope,
    '机器人 QQ：'+c.bot_id,(group?'群号：'+c.group_id:'好友 QQ：'+c.user_id),'角色：'+c.character_id,
    '记录数：'+payload.turns.length,'','此文件只包含当前已加载并匹配搜索条件的记录。','']
  for (const turn of payload.turns) {
    lines.push('---','', '## '+new Date(turn.created_at*1000).toISOString(),'',
      '发送状态：'+(statuses[turn.state]||turn.state),'',group?'### 群成员 QQ '+turn.user_id:'### 你','',
      literal(turn.text || (turn.record_state?'[QQ 语音]':group&&!turn.image_state&&!turn.image_key?'[仅 @ 角色]':'[图片]')),'')
    if(group)lines.push('原消息编号：'+turn.message_id,'')
    if (turn.messages?.length > 1) {
      lines.push('连发合并：'+turn.messages.length+' 条原消息，一次'+(group?'处理。':'回复。'),'')
      for (const message of turn.messages) lines.push('原消息 #'+message.message_id+(group?' · 群成员 QQ '+message.user_id:'')+' · '+new Date(message.timestamp*1000).toISOString(),'',literal(message.text),'')
    }
    if (turn.transcript) lines.push('语音转写：','',literal(turn.transcript),'')
    if (turn.reply_to) lines.push('引用：','',literal(group?'引用群消息编号：'+turn.reply_to+'；本次未另外读取引用原文。':turn.quote ? (turn.quote.speaker==='assistant'?'角色：':'你：')+turn.quote.text : '引用内容不在此好友与角色的本机记录内。'),'')
    if (turn.reply) lines.push(turn.turn_kind==='command'?'### 本地指令回复（不调用模型）':'### 角色 · 中文回复','',literal(turn.reply),'')
    if(group&&turn.state==='observed')lines.push(turn.trigger_reason==='superseded'?'已有更新群消息，本条没有发出；可能在生成前跳过，也可能已生成后取消。':'本次仅在本地记录，未调用模型或发送回复。','')
    if(group&&turn.state==='silent')lines.push('模型已阅读并选择保持沉默，未发送回复。','')
    if (turn.original) lines.push('### 日语原文','',literal(turn.original),'')
    if(group&&turn.image_state)lines.push('图片识别状态：'+(({ready:'已提交模型',failed:'读取失败',disabled:'功能关闭'})[turn.image_state]||turn.image_state)+'；本文件不含原图。','')
    if(group&&turn.sticker_id)lines.push('已选择收藏表情：'+turn.sticker_id+'；是否发送以发送状态为准，本文件不含图片。','')
    if (turn.voice_state) lines.push('语音发送状态：'+turn.voice_state,'')
    if (turn.search_state) lines.push((turn.search_state.startsWith('recall_')?'本地阅读回忆状态：':'联网查询状态：')+turn.search_state,'')
    if (turn.media_error || turn.voice_error || turn.error) lines.push('处理提示：','',literal([turn.media_error,turn.voice_error,turn.error].filter(Boolean).join('\n')),'')
  }
  return {body:lines.join('\n'),mime:'text/markdown;charset=utf-8',extension:'md'}
}
