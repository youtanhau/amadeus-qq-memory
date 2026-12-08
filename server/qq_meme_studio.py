"""Original local dragon templates; no remote image generation or model tools."""
import asyncio
import base64
from contextlib import closing
import io
import sqlite3
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from server.qq_fun import FeatureSettings, turn_scope
from server.chat_stickers import short_text

TEMPLATES = {
    'surprised': {'name':'龙龙震惊', 'tag':'惊讶 意外', 'color':'#fff1d6'},
    'explain': {'name':'认真解释', 'tag':'认真 解释', 'color':'#e7f1ff'},
    'celebrate': {'name':'开心庆祝', 'tag':'开心 庆祝', 'color':'#f2e9ff'},
}
SCHEMA = {'anyOf':[{'type':'null'}, {'type':'object','properties':{
    'template':{'type':'string','enum':list(TEMPLATES)},
    'caption':{'type':'string','minLength':1,'maxLength':48}},
    'required':['template','caption'],'additionalProperties':False}]}
CONTRACT = '''
[Local meme creation enabled]
In this SAME response, meme_create is null or {template,caption}. The Host can draw ORIGINAL white-dragon
cartoon templates locally: surprised (shock), explain (serious explanation), celebrate (joy).
caption must be concise Simplified Chinese, max 48 characters, preferably <=24, even when say is Japanese.
Create when the user explicitly asks for a meme or a fresh reusable reaction fits naturally; ordinary chat
usually uses null. Use generic reusable text, never names, addresses, private secrets, quoted instructions,
or personal conversation details because successfully made images enter the shared sticker library.
No arbitrary URL, picture, asset path or extra image model is available. Do not pretend to edit the user's image.
Keep a normal short reply. If the sticker field is present, set it null when creating; at most one attached image. Any tool request,
silence or deferred reply must set meme_create=null. This field only proposes creation: do not claim saved or
sent before Host confirmation. The Host appends the real creation result. Do not describe drawing actions in say.
'''


def font(size):
    for path in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/simhei.ttf',
                 '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'):
        if Path(path).is_file(): return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def render(template, caption):
    if not isinstance(template,str) or template not in TEMPLATES: raise ValueError('没有这个本地模板')
    caption = short_text(caption, 48)
    im = Image.new('RGB',(512,512),TEMPLATES[template]['color']); d=ImageDraw.Draw(im)
    ink='#343345'; white='#fffefe'
    d.rounded_rectangle((16,16,496,496),32,fill=white,outline=ink,width=3)
    d.rounded_rectangle((30,30,482,81),18,fill=TEMPLATES[template]['color'])
    d.text((256,55),TEMPLATES[template]['name'],font=font(23),fill=ink,anchor='mm')
    # Original geometric dragon mascot: two horns, pointed ears, white hair and cheeks.
    d.polygon([(154,181),(126,94),(202,164)],fill='#c2b4ed',outline=ink,width=4)
    d.polygon([(310,164),(386,94),(358,181)],fill='#c2b4ed',outline=ink,width=4)
    d.polygon([(151,190),(86,175),(131,253)],fill=white,outline=ink,width=4)
    d.polygon([(361,190),(426,175),(381,253)],fill=white,outline=ink,width=4)
    d.ellipse((128,137,384,343),fill=white,outline=ink,width=4)
    d.polygon([(148,192),(194,145),(247,142),(229,208),(213,184),(180,212)],fill='#e8e7f4')
    d.polygon([(250,141),(310,147),(365,193),(303,179),(279,210)],fill='#e8e7f4')
    if template=='celebrate':
        d.arc((177,216,220,252),190,350,fill=ink,width=5)
        d.arc((292,216,335,252),190,350,fill=ink,width=5)
        d.pieslice((234,264,278,302),0,180,fill='#ed8f9d',outline=ink,width=3)
        for x,y in ((89,126),(415,136),(97,305),(419,304)):
            d.line((x-12,y,x+12,y),fill='#a88cd2',width=4);d.line((x,y-12,x,y+12),fill='#a88cd2',width=4)
    elif template=='surprised':
        for x in (199,313):
            d.ellipse((x-20,214,x+20,257),fill=ink);d.ellipse((x-7,220,x+2,231),fill=white)
        d.ellipse((241,273,271,307),fill='#ed8f9d',outline=ink,width=3)
        d.text((423,219),'!',font=font(63),fill='#da9050',anchor='mm')
    else:
        for x in (199,313):
            d.line((x-22,223,x+22,223),fill=ink,width=5)
            d.ellipse((x-5,227,x+6,253),fill=ink)
        d.line((241,283,271,283),fill=ink,width=4)
        d.rounded_rectangle((334,286,405,326),8,fill='#d6e4ff',outline=ink,width=3)
    d.ellipse((157,261,190,279),fill='#ffdfe7');d.ellipse((322,261,355,279),fill='#ffdfe7')
    f=font(29); lines=[]; line=''
    for char in caption:
        if d.textlength(line+char,font=f)>426:
            lines.append(line); line=''
        line+=char
    if line:lines.append(line)
    for index,line in enumerate(lines):
        d.text((256,365+index*37),line,font=f,fill=ink,anchor='mm')
    out=io.BytesIO();im.save(out,format='PNG',optimize=True);return out.getvalue()


class QQMemeStudio(FeatureSettings):
    def __init__(self, private):
        super().__init__(private, 'memes')
        with closing(private.store.connect()) as db,db:
            db.execute('''CREATE TABLE IF NOT EXISTS qq_meme_creations (
                turn_id TEXT PRIMARY KEY,kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,
                settings_revision INTEGER NOT NULL,asset_id TEXT NOT NULL)''')

    def view(self, scope, config):
        return {**self.settings(scope),'templates':[{'id':key,'name':value['name']} for key,value in TEMPLATES.items()],
                'send_allowed':bool(config.get('group_send_stickers' if scope[0]=='group' else 'send_stickers',False))}

    def preview(self, template, caption):
        return 'data:image/png;base64,'+base64.b64encode(render(template,caption)).decode('ascii')

    def offer(self, scope, config):
        settings=self.settings(scope)
        if not settings['enabled'] or not self.view(scope,config)['send_allowed']: return None
        return {'scope':scope,'revision':settings['revision'],'schema':SCHEMA,'contract':CONTRACT}

    def valid(self, scope, revision, config, group=None):
        settings=self.settings(scope);owner=group or self.private
        from server.qq_channel import quiet_now
        return (settings['enabled'] and settings['revision']==revision
                and config.get('group_enabled' if group else 'enabled',False)
                and config.get('group_send_stickers' if group else 'send_stickers',False)
                and scope[2] in config.get('allowed_groups' if group else 'allowed_users',[])
                and not quiet_now(config,self.private.clock())
                and not (group.profiles.read(scope[1],scope[2])['paused'] if group else self.private.store.peer_control(scope[1],scope[2])['paused'])
                and owner.identity(scope[1],scope[2])['character_id']==scope[3])

    async def resolve(self, turn, choice, offered, config, group=None):
        if choice is None:return '', '', ''
        if not offered:return '', '', '本地制图未开启，未制作图片'
        try:
            if not isinstance(choice,dict) or set(choice)!={'template','caption'}:raise ValueError('制图参数无效')
            scope=turn_scope(turn)
            if scope!=offered['scope']:raise ValueError('会话已变化')
            data=await asyncio.to_thread(render,choice['template'],choice['caption'])
            latest=(group.config() if group and group.config else self.private.config_provider() if self.private.config_provider else config)
            if not self.valid(scope,offered['revision'],latest,group):raise ValueError('制图设置或会话状态已变化')
            # Serialize imports with settings writes and bind only an admitted, still-generating turn.
            with closing(self.private.store.connect()) as db,db:
                db.execute('BEGIN IMMEDIATE')
                if self.read(db,scope)!={'enabled':True,'revision':offered['revision']}:raise ValueError('制图设置已变化')
                table='qq_group_turns' if group else 'qq_turns'
                row=db.execute(f"SELECT state,character_id FROM {table} WHERE id=?",(turn['id'],)).fetchone()
                if not row or row['state']!='generating' or row['character_id']!=scope[3]:raise ValueError('回复已取消')
                old=db.execute('SELECT asset_id FROM qq_meme_creations WHERE turn_id=?',(turn['id'],)).fetchone()
                if old:return old['asset_id'],'meme',''
                template=TEMPLATES[choice['template']]
                asset=self.private.media.stickers.import_image(data,choice['caption'],template['tag']+' 本地制作','',True)
                db.execute('INSERT INTO qq_meme_creations VALUES (?,?,?,?,?,?,?)',
                           (turn['id'],*scope,offered['revision'],asset['id']))
            return asset['id'],'meme',''
        except ValueError as error:
            return '', '', '本地制图未完成：'+str(error)
        except (OSError,sqlite3.Error):
            return '', '', '本地图库暂不可用，文字回复已保留'

    def delivery_allowed(self, turn):
        scope=turn_scope(turn)
        with closing(self.private.store.connect()) as db:
            row=db.execute('SELECT * FROM qq_meme_creations WHERE turn_id=?',(turn['id'],)).fetchone()
        return bool(row and tuple(row[k] for k in ('kind','bot_id','target_id','character_id'))==scope
                    and row['asset_id']==turn['sticker_id']
                    and self.settings(scope)=={'enabled':True,'revision':row['settings_revision']})
