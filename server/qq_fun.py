"""Scoped settings and administrator routes for local QQ play features."""
from contextlib import closing
from fastapi import HTTPException, Request
from server.qq_episodes import scope_key


def turn_scope(turn):
    return scope_key('group' if turn.get('group_id') else 'private', turn['bot_id'],
                     turn.get('group_id') or turn['user_id'], turn['character_id'])


class FeatureSettings:
    def __init__(self, private, feature):
        self.private, self.feature = private, feature
        with closing(private.store.connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS qq_fun_settings (
                feature TEXT,kind TEXT,bot_id TEXT,target_id TEXT,character_id TEXT,
                enabled INTEGER NOT NULL,revision INTEGER NOT NULL,
                PRIMARY KEY(feature,kind,bot_id,target_id,character_id))''')

    def read(self, db, scope):
        row = db.execute('SELECT enabled,revision FROM qq_fun_settings WHERE feature=? AND kind=? AND bot_id=? AND target_id=? AND character_id=?',
                         (self.feature, *scope_key(*scope))).fetchone()
        return {'enabled': bool(row['enabled']), 'revision': row['revision']} if row else {'enabled': False, 'revision': 0}

    def settings(self, scope):
        with closing(self.private.store.connect()) as db:
            return self.read(db, scope)

    def configure(self, scope, revision, enabled):
        if type(revision) is not int or revision < 0 or type(enabled) is not bool:
            raise ValueError('开关或版本无效')
        with closing(self.private.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if self.read(db, scope)['revision'] != revision:
                raise HTTPException(409, '设置已变化，请重新读取')
            db.execute('INSERT OR REPLACE INTO qq_fun_settings VALUES (?,?,?,?,?,?,?)',
                       (self.feature, *scope_key(*scope), int(enabled), revision + 1))


def register_fun_routes(app, service, *, group=False):
    target = 'group_id' if group else 'user_id'

    def context(request, bot, ident, feature):
        cfg, owner = service(request, administration=True)
        private = owner.private if group else owner
        identity = owner.identity(bot, ident)
        scope = scope_key('group' if group else 'private', bot, ident, identity['character_id'])
        return cfg, owner, getattr(private, feature), scope, identity

    def view_data(cfg, owner, feature, scope, identity):
        return {**feature.view(scope, cfg), 'character_id': scope[3],
                'character_name': identity.get('short_name') or identity.get('display_name') or scope[3],
                'conversation_note': '按当前会话和角色独立保存；仍遵守原自动回复、白名单、暂停、免打扰及群冷却设置。'}

    def install(feature_name, path):
        async def view(request: Request, bot_id: str, user_id: str = '', group_id: str = ''):
            if set(request.query_params) != {'bot_id', target}:
                raise HTTPException(400, '会话查询范围无效')
            try:
                return view_data(*context(request, bot_id, group_id if group else user_id, feature_name))
            except ValueError as error:
                raise HTTPException(400, str(error)) from None

        async def change(request: Request):
            service(request, administration=True)
            if len(await request.body()) > 4096:
                raise HTTPException(413, '内容过长')
            try:
                body = await request.json()
                bot, ident, role, operation = (body.pop(key) for key in ('bot_id', target, 'character_id', 'operation'))
                cfg, owner, feature, scope, identity = context(request, bot, ident, feature_name)
                if role != scope[3]:
                    raise HTTPException(409, '当前角色已变化，请重新读取')
                if operation == 'configure' and set(body) == {'revision', 'enabled'}:
                    feature.configure(scope, **body)
                    return view_data(cfg, owner, feature, scope, identity)
                if feature_name == 'memes' and operation == 'preview' and set(body) == {'template', 'caption'}:
                    return {'image': feature.preview(**body), 'saved': False}
                raise ValueError('操作无效')
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                raise HTTPException(400, str(error) if isinstance(error, ValueError) else '参数无效') from None
        prefix = '/qq/group/' if group else '/qq/'
        app.add_api_route(prefix + path, view, methods=['GET'])
        app.add_api_route(prefix + path, change, methods=['POST'])

    install('memes', 'meme-studio')
    install('games', 'games')
