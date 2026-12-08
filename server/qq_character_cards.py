"""Local QQ authoring surface over the existing shared CharacterStore.

Cards are inert character data. Authoring never selects a desktop role, binds a
QQ recipient, runs a tool, or mutates the immutable startup character.
"""
from importlib.resources import files
import json

from fastapi import HTTPException, Request

from core.character_profiles import CharacterStore, CharacterLoadError, CharacterRevisionConflict
from llm.character_prompts import MAX_CHARACTER_NAME_CHARS, MAX_CHARACTER_PERSONA_CHARS, load_fresh


def templates():
    return json.loads(files('characters').joinpath('qq_agent_cards.json').read_text(encoding='utf-8'))


def catalog():
    cards = []
    for record in CharacterStore().list():
        card = dict(record)
        if card['valid']:
            role = load_fresh(card['character_id'])
            # Advanced/built-in roles can be copied without carrying tool or Host templates.
            card['card_text'] = role.persona or '\n\n'.join(role.values[k].strip() for k in
                ('ja_identity', 'ja_character_rule', 'en_identity', 'en_character_rule') if role.values[k].strip())
            card['copyable'] = len(card['card_text']) <= MAX_CHARACTER_PERSONA_CHARS
        else:
            card.update(card_text=card.get('persona', ''), copyable=False)
        cards.append(card)
    return {'cards': cards, 'templates': templates(), 'versions_available':True,
            'template_notice': files('characters').joinpath('QQ-agent-LICENSE.txt').read_text(encoding='utf-8'),
            'limits': {'name_max_chars': MAX_CHARACTER_NAME_CHARS, 'persona_max_chars': MAX_CHARACTER_PERSONA_CHARS}}


def register_card_routes(app, *, authorize):
    @app.get('/qq/character-cards')
    async def list_cards(request: Request):
        authorize(request, administration=True, allow_paused=True)
        if request.query_params:
            raise HTTPException(400, '人物卡列表不接受查询参数')
        return catalog()

    @app.post('/qq/character-cards')
    async def save_card(request: Request):
        _, service = authorize(request, administration=True, allow_paused=True)
        if len(await request.body()) > 65536:
            raise HTTPException(413, '人物卡内容过长')
        try:
            value = await request.json()
            if not isinstance(value, dict):
                raise ValueError('无效的人物卡')
            operation = value.get('operation')
            store = CharacterStore()
            if operation == 'versions' and set(value) == {'operation','character_id'}:
                return store.versions(value['character_id'])
            if operation in ('compare_version','restore_version'):
                if set(value) != {'operation','character_id','version_revision','revision'}:
                    raise ValueError('无效的人物卡历史字段')
                if not isinstance(value['revision'],str) or len(value['revision']) != 64:
                    raise ValueError('请重新读取人物卡版本')
                if operation == 'compare_version':
                    return store.compare_version(value['character_id'],value['version_revision'],expected_revision=value['revision'])
                if service.lock.locked():
                    raise HTTPException(409, 'QQ 正在处理回复，请等待结束后恢复人物卡')
                async with service.lock:
                    return {'card':store.restore_version(value['character_id'],value['version_revision'],expected_revision=value['revision'])}
            fields = {'operation', 'name', 'persona'}
            if operation == 'update':
                fields |= {'character_id', 'revision'}
            if set(value) != fields or operation not in ('create', 'update'):
                raise ValueError('无效的人物卡字段')
            if service.lock.locked():
                raise HTTPException(409, 'QQ 正在处理回复，请等待结束后保存人物卡')
            async with service.lock:
                if operation == 'create':
                    card = store.create(name=value['name'], persona=value['persona'])
                else:
                    if not isinstance(value['revision'], str) or len(value['revision']) != 64:
                        raise ValueError('请重新读取人物卡版本')
                    card = store.update(value['character_id'], name=value['name'], persona=value['persona'],
                                        expected_revision=value['revision'])
            return {'card': card}
        except CharacterRevisionConflict as error:
            raise HTTPException(409, str(error)) from None
        except (CharacterLoadError, ValueError, TypeError, KeyError) as error:
            raise HTTPException(400, str(error)) from None
        except OSError:
            raise HTTPException(400, '人物卡或历史文件读写失败；请检查本机目录，当前保存版本仍可重新读取') from None
