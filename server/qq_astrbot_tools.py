"""Call the explicitly connected, read-only AstrBot tools over loopback."""
import base64,json,re
from pathlib import Path
from urllib.parse import urlsplit
import httpx

NAME='astrbot_world_time'
STEAM='astrbot_steam_price'
IMAGE = 'astrbot_image_source'
BANGUMI = 'astrbot_bangumi'
MUSIC = 'astrbot_netease_music'
PORTRAIT = 'astrbot_portrait'
DRAGON = 'character-fbdc90360efc47c990f1f1f1fa5f15d0'
MEDIA = {IMAGE: 'amadeus_image_source', BANGUMI: 'amadeus_bangumi_lookup', MUSIC: 'amadeus_netease_song'}
PORTRAIT_FAILURES = {
    'configuration_required': '角色插画需要先在 AstrBot 启用并选择生图服务。',
    'reference_required': '角色插画需要先在 AstrBot 上传一张白龙娘参考图。',
    'qq_reference_invalid': '我没读到一张可用的参考图。把图和想画的内容一起发给我吧。',
    'codex_private_only': '这套插画服务目前只在白龙娘私聊使用。',
    'codex_login_required': '请在这台电脑的 Codex 中登录 ChatGPT，再试一次。',
    'codex_unavailable': '这次没能启动 Codex 生图，可以检查本机的 Codex 登录和连接。',
    'codex_busy': '我还在画上一张，等那张画完再找我吧。',
    'codex_timeout': '这次画得太久，没等到成品。',
    'codex_usage_limit': '这次的生图额度已经用完了。',
    'codex_image_missing': '这次没拿到带参考图的成品。',
    'animation_requires_codex': '角色动图需要在 AstrBot 里选用 Codex 生图。',
    'animation_frames_missing': '这次没画出可以连起来的画格。',
}
def declines_image_lookup(text):
    return bool(re.search(r'(?:别|不用|不要|不必|不许|禁止).{0,5}(?:查|搜|找|上传|识番|联网|上网)|\b(?:don.t|do not|never)\b',text,re.I))


def is_source_request(text):
    """Network image disclosure requires an image-source request in the sender's own text."""
    statement=text.strip().rstrip('。！？!?；; ')
    if image_search_hint(statement)==statement and statement:
        return False
    return bool(re.search(r'搜图|识番|以图搜图|图片来源|哪[部一]番|(?:帮我|查|搜|找|看).{0,10}(?:出处|画师|原图|原帖|来源)|(?:谁|哪位).{0,6}画|出自|来自.{0,6}(?:哪|哪里)|哪[部一集个].{0,5}(?:动画|番剧|作品)|reverse image|image source|who drew|what anime', text, re.I)
                and not declines_image_lookup(text))


def _identity_question_match(text):
    text=text.strip()
    subject=r'(?:这|那)(?:个(?:人|角色|人物)?|位|张(?:图(?:片)?)?|里(?:面)?)?|[他她它]|(?:图(?:片)?|照片|画面)(?:里(?:面)?|中|上)(?:的.{0,8})?'
    question=r'(?:是(?:谁|哪位|哪个(?:人|角色|人物)|什么角色)|叫什么(?:名字)?)(?=$|[呀啊呢么吗嘛\s?？。！，、!,.])'
    return (re.search(rf'(?:{subject})(?:里的?|中的?|上的?)?\s*(?:{question})|\bwho is (?:this|that|she|he|in the (?:image|picture))\b',text,re.I)
            or re.fullmatch(r'是谁[呀啊呢么吗\s?？。]*',text))


def is_identity_question(text):
    """Eligible only after the Host binds an actual image to this question."""
    return _identity_question_match(text) is not None


def is_bare_lookup_followup(text):
    """An explicit request to look something up with no newly named subject."""
    text=text.strip()
    return len(text)<=60 and bool(re.fullmatch(
        r'(?:那|要不)?(?:你)?(?:能不能|可以|能|麻烦|请)?(?:帮我)?(?:再|也|继续)?'
        r'(?:去|在)?(?:网上|上网|联网)?(?:帮我)?'
        r'(?:搜搜|查查|找找|搜索|查找|搜|查|找)(?:一下|下|一次|看看|看)?(?:吗|嘛|吧|呢)?[。？！!?\s]*',text))


def is_identity_lookup(text):
    """An explicit lookup request attached to a question about who is shown."""
    text=text.strip()
    match=_identity_question_match(text)
    if not match or declines_image_lookup(text):
        return False
    prefix,suffix=text[:match.start()],text[match.end():]
    return (is_bare_lookup_followup(prefix.rstrip('，、：,: '))
            or is_bare_lookup_followup(re.sub(r'^[呀啊呢么吗嘛。？！?！，、,\s]+','',suffix)))


def is_image_clue_request(text):
    """Search words describing the picture when the sender explicitly asks for that approach."""
    return (not declines_image_lookup(text)
            and bool(re.match(r'(?:(?:那|要不)[，,\s]*)?(?:你)?(?:请|可以|能不能|能|麻烦)?(?:帮我)?(?:再|继续)?\s*'
                              r'(?:按(?:照)?|根据|用)(?:一下)?\s*(?:这张|那张)?(?:图(?:片)?|画面)(?:里(?:面)?|上|中)?的?\s*'
                              r'(?:线索|特征|细节).{0,8}(?:搜|查|找)',text.strip())))


def image_search_hint(text):
    """Recognize a short lead, without treating a statement as a search request."""
    clause=re.split(r'[，,。！？!?；;\n]',text.strip(),maxsplit=1)[0]
    if (not 4<=len(clause)<=100 or '://' in clause or '@' in clause or declines_image_lookup(text)):
        return ''
    if re.match(r'^(?:(?:这|那)张图(?:片)?\s*)?(?:我(?:记得|印象里|好像|大概|可能|猜|怀疑|感觉|觉得)'
                r'(?:以前|之前|当时)?\s*(?:是|在|来自|出自|像)'
                r'|(?:看着|看起来)像|(?:可能|好像|大概|疑似)(?:是|出自|来自|在)).+',clause):
        return clause
    return ''


def is_image_hint_lookup(text):
    """A search direction can continue a picture exchange with user-provided clues."""
    text=text.strip()
    if declines_image_lookup(text):
        return False
    hint=image_search_hint(text)
    action=text[len(hint):].lstrip(' ，,。！？!?；;\n\t') if hint else text
    if hint and (is_bare_lookup_followup(action) or is_image_clue_request(action) or is_identity_lookup(action)):
        return True
    return bool(re.match(r'^(?:那|要不)?(?:你)?(?:可以|能不能|能|请|麻烦)?(?:帮我)?(?:再|继续)?'
        r'(?:沿着|顺着|按(?:照)?|根据|结合|用)\s*(?:我(?:刚才?)?(?:说的|给的|提供的)(?:方向|线索|提示)?'
        r'|[这那](?:条|个|些)?的?(?:方向|线索|提示)).{0,8}(?:搜|查|找)',action))


REGION_WORDS = {
    '左上角':'upper_left','右上角':'upper_right','左下角':'lower_left','右下角':'lower_right',
    '左上':'upper_left','右上':'upper_right','左下':'lower_left','右下':'lower_right',
    '左边':'left','左侧':'left','右边':'right','右侧':'right','中间':'center',
    '上边':'upper','上面':'upper','上半':'upper','下边':'lower','下面':'lower','下半':'lower',
}


def image_lookup_region(text):
    """A directional selection in the sender's explicit image lookup."""
    text=text.strip()
    if not text or declines_image_lookup(text):
        return ''
    location='|'.join(REGION_WORDS)
    picture=r'(?:(?:(?:这|那)张)?(?:图(?:片)?|画面)(?:里(?:面)?|中|上)?的?\s*)?'
    request=r'(?:反向搜图|反搜|搜图|搜索|查找|帮我找|搜|查|找)'
    opening=r'^(?:(?:你|麻烦|请|能不能|可以|帮我|给我|只|就)\s*){0,6}'
    match=(re.match(rf'{opening}{request}(?:一下|下)?\s*{picture}({location})',text)
           or re.match(rf'{picture}({location})[^。！？!?\n]{{0,25}}(?:帮我|给我|请)\s*{request}',text))
    if match and match[1] in ('上面','下面') and not re.search(r'图|画面',text[:match.start(1)]):
        return ''
    return REGION_WORDS[match[1]] if match else ''


def follow_time(text, title):
    if (title.casefold() not in text.casefold()
            or not re.search(r'提醒我|叫我|通知我', text)
            or not re.search(r'更新|下一集|播出|放送|开播|追番', text)
            or re.search(r'(?:别|不用|不要|不必|取消|停止|关闭).{0,5}(?:提醒|叫我|通知)', text)):
        return None
    times = re.findall(r'(?<!\d)([01]?\d|2[0-3])[:：]([0-5]\d)(?!\d)', text)
    if len(times) > 1 or not times and re.search(r'\d\s*[点时:：]|[零〇一二三四五六七八九十两]{1,4}点|早上|上午|中午|下午|晚上', text):
        return None
    return f'{int(times[0][0]):02d}:{times[0][1]}' if times else '20:00'
ROOT=Path(__file__).resolve().parents[1]
CONFIG=ROOT/'runtime/qq-channel/integrations/astrbot-qq-tools.json'

async def world_time(scope, value, *, actor_id, config_path=CONFIG, transport=None):
    if not isinstance(value,str) or not 1<=len(value)<=64:return {'state':'invalid','tool':NAME,'text':'时区参数无效'}
    return await execute(scope, NAME, 'amadeus_world_time', {'timezone':value},
                         actor_id=actor_id, config_path=config_path, transport=transport)


def steam_arguments(value):
    country, separator, game = value.partition(' ') if isinstance(value,str) else ('','','')
    game = game.strip()
    if (not separator or not re.fullmatch(r'[A-Z]{2}',country) or not 1<=len(game)<=120
        or any(ord(char)<32 or ord(char)==127 for char in game)):
        return None
    if '://' in game:
        try:
            url = urlsplit(game)
        except ValueError:
            return None
        match = re.fullmatch(r'/app/([0-9]+)(?:/[^\s?#]*)?',url.path)
        if url.scheme != 'https' or url.netloc != 'store.steampowered.com' or not match:
            return None
        game = match[1]
    return {'game':game,'country':country}


async def steam_price(scope, value, *, actor_id, config_path=CONFIG, transport=None):
    args = steam_arguments(value)
    if args is None:
        return {'state':'invalid','tool':STEAM,'text':'请提供地区和 Steam 游戏名称或商店链接。'}
    return await execute(scope, STEAM, 'steam_price_query', args,
                         actor_id=actor_id, config_path=config_path, transport=transport)


async def media_lookup(scope, kind, value, *, actor_id, jpeg=None, config_path=CONFIG, transport=None):
    if kind == IMAGE:
        if value not in ('art', 'anime') or not isinstance(jpeg, str) or not 4 <= len(jpeg) <= 1048576:
            return {'state': 'invalid', 'tool': kind, 'text': '没有选到可用于搜索的 QQ 图片。'}
        args = {'mode': value, 'jpeg': jpeg}
    else:
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= 120 or not value.isprintable() or '://' in value:
            return {'state': 'invalid', 'tool': kind, 'text': '请提供作品名、标签、歌名或歌手。'}
        args = {'query': value.strip()}
    return await execute(scope, kind, MEDIA[kind], args, actor_id=actor_id,
                         config_path=config_path, transport=transport)


async def portrait(scope, value, *, actor_id, reference_jpeg=None, config_path=CONFIG, transport=None):
    if scope[3] != DRAGON or not isinstance(value,str) or not 1 <= len(value.strip()) <= 300 or not value.isprintable() or '://' in value:
        return {'state':'invalid', 'text':'这次没有有效的白龙娘插画描述。'}
    if (value.startswith('动图 ') or reference_jpeg is not None) and scope[0] != 'private':
        return {'state':'invalid', 'text':'请在白龙娘私聊生成动图或使用 QQ 参考图。'}
    args = {'scene':value.strip()}
    if reference_jpeg is not None:
        if not isinstance(reference_jpeg, str) or not 4 <= len(reference_jpeg) <= 1040000:
            return {'state':'invalid', 'text':PORTRAIT_FAILURES['qq_reference_invalid']}
        args['reference_jpeg'] = reference_jpeg
    return await execute(scope, PORTRAIT, 'amadeus_character_portrait', args,
                         actor_id=actor_id, config_path=config_path, transport=transport)


async def execute(scope, name, native, args, *, actor_id, config_path, transport):
    timeout = 110 if name == PORTRAIT else 17 if name == STEAM or name in MEDIA else 6
    try:
        config=json.loads(Path(config_path).read_text(encoding='utf-8'))
        token=config['token']
        if config.get('enabled') is not True or not isinstance(token,str) or not re.fullmatch(r'[a-f0-9]{64}',token):raise ValueError()
        kind,bot,target,role=scope
        async with httpx.AsyncClient(transport=transport,trust_env=False,follow_redirects=False,timeout=httpx.Timeout(timeout,connect=1)) as client:
            response=await client.post('http://127.0.0.1:18186/execute',headers={'Authorization':'Bearer '+token},json={
                'scope':{'kind':kind,'bot_id':bot,'target_id':target,'character_id':role,'actor_id':actor_id},
                'tool':native,**args})
        if response.status_code!=200:raise ValueError()
        result=response.json()['result']
        if name == PORTRAIT and isinstance(result,dict) and result.get('tool') == native:
            reason = result.get('reason')
            if isinstance(reason, str) and reason in PORTRAIT_FAILURES:
                return {'state':'unavailable', 'text': PORTRAIT_FAILURES[reason]}
            animated = args['scene'].startswith('动图 ')
            image = result.get('gif' if animated else 'jpeg')
            if result.get('state') == 'ready' and isinstance(image,str) and 4 <= len(image) <= 4*1024*1024:
                data = base64.b64decode(image,validate=True)
                if animated and not data.startswith((b'GIF87a', b'GIF89a')):
                    return {'state':'unavailable', 'text': PORTRAIT_FAILURES['animation_frames_missing']}
                return {'state':'ready', 'image_bytes':data, 'title':'白龙娘动图' if animated else '白龙娘插画'}
            raise ValueError()
        if name in MEDIA:
            if name == IMAGE and isinstance(result,dict) and result.get('tool')==native and result.get('state')=='unavailable':
                return {'state':'unavailable','tool':name,'text':'搜图那边这次没回音，我也还认不准。',
                        'details':{'reason':'image_source_provider_unavailable'}}
            if (not isinstance(result, dict) or result.get('tool') != native
                    or result.get('state') not in ('ready', 'empty') or not isinstance(result.get('items'), list)
                    or bool(result['items']) != (result['state'] == 'ready')):
                raise ValueError()
            return {**result, 'tool': name}
        if not isinstance(result,dict) or result.get('tool')!=native or result.get('state')!='ready':raise ValueError()
        if name == STEAM:
            data = result.get('text')
            if not isinstance(data,str) or not 1<=len(data.strip())<=4096:raise ValueError()
            return {'state':'ready','tool':name,'source':'AstrBot Steam 价格查询','text':data}
        from server.integration_character_chat import validate_plugin_result
        validate_plugin_result(result,args['timezone'])
        # Structured time evidence remains data; no plugin protocol receipt is
        # appended to the user's natural final reply.
        return {**result,'tool':name,'source':'AstrBot 世界时钟'}
    except (OSError,ValueError,KeyError,TypeError,httpx.HTTPError):
        if name == IMAGE:
            return {'state':'unavailable','tool':name,'text':'搜图那边暂时连不上，这次没查成。',
                    'details':{'reason':'image_source_bridge_request_failed'}}
        return {'state':'unavailable','tool':name,'text':'本机AstrBot工具未连接或暂不可用，本次没有自动重试。'}
