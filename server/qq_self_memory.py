"""Fresh explicit self-memory commands, never model-selected targets or writes."""
from contextlib import closing
import re

from core.personal_memory import MAX_TEXT_CHARS, MemoryConflict

COMMANDS={'/我的记忆':'self_memory_list','/记住':'self_memory_save','/忘记记忆':'self_memory_forget'}
HELP='用法：/我的记忆（可加页码1或2）；/记住 1～200字的一条备注；/忘记记忆 完整编号。只管理你在当前会话、当前角色下的记忆，不含桌面共享记忆、候选、阅读摘要或短期聊天。群内须原生@，只处理新纯文字；不调用模型。'


def requested_memory(value):
    if any(value.get(key) for key in ('file_info','reply_to','image_url','image_urls','record_file','video_url')):return None
    words=value['text'].strip().split(maxsplit=1)
    name=COMMANDS.get(words[0]) if words else None
    return (name,words[1].strip() if len(words)>1 else '') if name else None


class QQSelfMemory:
    def __init__(self,private,group=None):self.private,self.group=private,group

    def command(self,turn,name,argument):
        if (name not in COMMANDS.values() or not isinstance(argument,str)
                or name=='self_memory_list' and argument not in ('','1','2')
                or name=='self_memory_save' and (not 1<=len(argument)<=MAX_TEXT_CHARS or any(ord(c)<32 for c in argument))
                or name=='self_memory_forget' and not re.fullmatch(r'[a-f0-9]{32}',argument)):
            return self.complete(turn,'【自己的记忆】'+HELP+'\n本次未修改记忆。')
        return self.group_command(turn,name,argument) if self.group else self.private_command(turn,name,argument)

    def complete(self,turn,reply):
        store=self.group.store if self.group else self.private.store
        store.complete_command(turn['id'],reply)
        return reply

    @staticmethod
    def listing(notes,enabled,page,*,group=False):
        page=int(page or '1');start=(page-1)*10;selected=notes[start:start+10]
        reply='【自己的记忆】'+('本群当前角色' if group else '本好友当前角色')+'\n聊天中使用记忆：'+('开启' if enabled else '关闭；已有记录仍保留')
        reply+=f'\n共 {len(notes)} 条 · 第 {page} 页'
        if not selected:reply+='\n这一页没有记忆。'
        for note in selected:reply+='\n\n编号：'+note['id']+('（停用）' if not note.get('enabled',True) else '')+'\n'+note['text']
        if len(notes)>10 and page==1:reply+='\n\n下一页：/我的记忆 2'
        return reply+'\n\n仅你的本会话当前角色记忆，不含其他范围；按完整编号 /忘记记忆。'

    def private_command(self,turn,name,argument):
        memory=self.private.peer_memory(turn['bot_id'],turn['user_id'])
        snapshot=memory.snapshot(turn['character_id'])
        if name=='self_memory_list':return self.complete(turn,self.listing(snapshot['entries'],snapshot['enabled'],argument))
        if name=='self_memory_save' and not snapshot['enabled']:
            return self.complete(turn,'【自己的记忆】本好友当前角色的个人记忆尚未启用，请在控制台“个人记忆”选择好友范围后开启；未保存，也未改变开关。')
        if not memory.path.exists():return self.complete(turn,'【自己的记忆】未找到你在本会话当前角色的这条记忆，未删除。')
        with closing(memory._connect(write=True)) as db,db:
            db.execute('ATTACH DATABASE ? AS qq_history',(str(self.private.store.path.resolve()),))
            db.execute('BEGIN IMMEDIATE')
            self.source(db,turn,'qq_history.qq_turns')
            current=memory._snapshot(db,turn['character_id'])
            try:
                if name=='self_memory_save':
                    if not current['enabled']:raise MemoryConflict('memory_disabled')
                    same=next((n for n in current['entries'] if n['text']==argument),None)
                    if same:reply='【自己的记忆】已有相同备注，未重复保存。编号：'+same['id']
                    else:
                        updated=memory.save_in_transaction(db,turn['character_id'],current['revision'],argument)
                        old={n['id'] for n in current['entries']};uid=next(n['id'] for n in updated['entries'] if n['id'] not in old)
                        reply='【自己的记忆】已保存你的本会话备注。\n编号：'+uid+'\n'+argument
                else:
                    memory._apply_change(db,turn['character_id'],current['revision'],'delete',entry_id=argument,text=None,enabled=None)
                    reply='【自己的记忆】已忘记你的这条本会话备注。\n编号：'+argument+'\n历史聊天和其他记忆范围保留。'
            except (MemoryConflict,ValueError) as error:
                reply='【自己的记忆】未修改记忆：'+({'memory_limit_reached':'已达到20条上限，请先整理或删除。','memory_not_found':'未找到你在本会话当前角色的这条记忆。','memory_disabled':'本好友当前角色的记忆已关闭。'}.get(str(error),'记忆已变化，请先发送 /我的记忆 后重试。'))
            if not self.private.store.generated_in_transaction(db,turn['id'],'',reply,namespace='qq_history'):raise ValueError('记忆指令确认未保存')
        return reply

    def group_command(self,turn,name,argument):
        memory=self.group.memory;scope=memory.scope(turn['bot_id'],turn['group_id'],turn['character_id'])
        with closing(self.group.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE');self.source(db,turn,'qq_group_turns')
            view=memory._view(db,scope);own=[n for n in view['notes'] if n['user_id']==turn['user_id']]
            if name=='self_memory_list':reply=self.listing(own,view['enabled'],argument,group=True)
            elif name=='self_memory_save' and not view['enabled']:reply='【自己的记忆】本群当前角色的群友记忆尚未启用，未保存，也未改变开关。请由本机控制台管理。'
            elif name=='self_memory_forget' and not any(n['id']==argument for n in own):reply='【自己的记忆】未找到你在本群当前角色的这条记忆，未删除。'
            elif name=='self_memory_save' and any(n['text']==argument for n in own):reply='【自己的记忆】已有相同备注，未重复保存。编号：'+next(n['id'] for n in own if n['text']==argument)
            else:
                try:
                    value={'id':'','user_id':turn['user_id'],'text':argument} if name=='self_memory_save' else {'id':argument}
                    updated=memory.change_in_transaction(db,scope,view['revision'],'put' if name=='self_memory_save' else 'remove',value,source=(argument,turn['message_id']))
                    if name=='self_memory_save':
                        old={n['id'] for n in view['notes']};uid=next(n['id'] for n in updated['notes'] if n['id'] not in old)
                        reply='【自己的记忆】已保存你在本群当前角色的备注。\n编号：'+uid+'\n'+argument
                    else:reply='【自己的记忆】已忘记你在本群当前角色的这条备注。\n编号：'+argument+'\n群聊历史和其他成员记忆保留。'
                except ValueError as error:reply='【自己的记忆】未修改记忆：'+str(error)
            if not self.group.store.finish_in_transaction(db,turn['id'],'',reply):raise ValueError('记忆指令确认未保存')
        return reply

    @staticmethod
    def source(db,turn,table):
        current=db.execute(f"SELECT * FROM {table} WHERE id=? AND state='generating' AND turn_kind='command'",(turn['id'],)).fetchone()
        keys=('bot_id','user_id','character_id','message_id','text','reply_to','image_key','video_key')+(('group_id','mentioned') if table=='qq_group_turns' else ('record_key',))
        if not current or any(current[key]!=turn[key] for key in keys):raise ValueError('记忆指令来源已改变')
