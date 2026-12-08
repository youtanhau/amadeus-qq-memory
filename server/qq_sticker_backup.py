"""Administrator-only, additive restore of generic sticker metadata and bytes.

The backup has no chat identities. The console gateway fixes the target bot;
existing metadata wins even if it changes between preview and application.
Each image's two library memberships commit in one SQLite transaction.
"""
import base64
from contextlib import closing
import hashlib
import os
import re
import tempfile
import time

from server.chat_stickers import MAX_BYTES, MAX_LIBRARY, inspect_image, short_text
from server.qq_sticker_learning import FIELDS, LIMIT

MAX_ENTRIES = 1000


def entry(value):
    if (not isinstance(value, dict) or set(value) != {'id', 'manual', 'automatic'}
            or not isinstance(value['id'], str) or not re.fullmatch(r'[a-f0-9]{64}', value['id'])):
        raise ValueError('备份图片编号或资料无效')
    manual, automatic = value['manual'], value['automatic']
    if manual is None and automatic is None:
        raise ValueError('每张图片至少选择一种收藏资料')
    if manual is not None:
        if not isinstance(manual, dict) or set(manual) != {'title', 'tags'}:
            raise ValueError('手动收藏资料无效')
        short_text(manual['title'])
        if not isinstance(manual['tags'], str) or len(manual['tags']) > 120:
            raise ValueError('手动收藏标签无效')
    if automatic is not None:
        if (not isinstance(automatic, dict) or set(automatic) not in ({*FIELDS, 'enabled'},{*FIELDS,'enabled','category'})
                or automatic.get('category','sticker') not in ('art','sticker')
                or type(automatic['enabled']) is not bool
                or any(not isinstance(automatic[key], str) or len(automatic[key]) > limit
                       or any(ord(c) < 32 for c in automatic[key])
                       or (key != 'tags' and not automatic[key].strip()) for key, limit in FIELDS.items())):
            raise ValueError('自动收藏使用条件或状态无效')
    return value


class QQStickerBackup:
    def __init__(self, service):
        self.service = service
        self.images = service.media.stickers

    @staticmethod
    def target(value):
        bot = value.get('bot_id')
        if not isinstance(bot, str) or not re.fullmatch(r'[1-9][0-9]{4,11}', bot):
            raise ValueError('请先登录机器人 QQ，再预览或导入备份')
        return bot + ':shared'

    def preview(self, value):
        if set(value) != {'operation', 'bot_id', 'entries'} or value['operation'] != 'backup_preview':
            raise ValueError('备份预览参数无效')
        scope = self.target(value)
        rows = value['entries']
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ENTRIES:
            raise ValueError('单包须包含 1～1000 张图片')
        for row in rows:
            entry(row)
        if len({row['id'] for row in rows}) != len(rows):
            raise ValueError('备份包内图片编号不能重复')
        results = []
        with closing(self.images.connect()) as images, closing(self.service.store.connect()) as notes:
            for row in rows:
                asset = images.execute('SELECT * FROM assets WHERE id=?', (row['id'],)).fetchone()
                note = notes.execute('SELECT * FROM qq_sticker_notes WHERE asset_id=? AND scope=?', (row['id'], scope)).fetchone()
                result = {'id': row['id'], 'image_missing': not (self.images.root / row['id']).is_file()}
                for name, existing, keys in (('manual', asset, ('title', 'tags')), ('automatic', note, (*FIELDS, 'enabled'))):
                    incoming = row[name]
                    if name=='automatic' and incoming is not None and 'category' in incoming:keys=(*keys,'category')
                    if incoming is None:
                        result[name] = None
                    elif existing is None:
                        result[name] = {'status': 'new', 'current': None}
                    else:
                        current = {key: bool(existing[key]) if key == 'enabled' else existing[key] for key in keys}
                        status = 'removed' if name == 'manual' and not existing['favorite'] else 'duplicate' if current == incoming else 'conflict'
                        result[name] = {'status': status, 'current': current}
                results.append(result)
        return {'entries': results, 'limits': {'manual': MAX_LIBRARY, 'automatic_enabled': LIMIT}, 'additive_only': True}

    def restore(self, value):
        if (set(value) != {'operation', 'bot_id', 'entry', 'image', 'restore_removed'}
                or value['operation'] != 'backup_restore' or type(value['restore_removed']) is not bool):
            raise ValueError('备份导入参数无效')
        scope = self.target(value)
        row = entry(value['entry'])
        if value['restore_removed'] and row['manual'] is None:
            raise ValueError('重新收藏只用于已选择的手动资料')
        image = value['image']
        if not isinstance(image, str) or len(image) > (MAX_BYTES + 2) // 3 * 4 + 64:
            raise ValueError('备份单张图片超过 3 MB')
        match = re.fullmatch(r'data:(image/(?:png|jpeg|gif|webp));base64,([A-Za-z0-9+/]+={0,2})', image)
        if not match:
            raise ValueError('备份图片须为 PNG、JPG、GIF 或 WebP')
        data = base64.b64decode(match[2], validate=True)
        if hashlib.sha256(data).hexdigest() != row['id']:
            raise ValueError('备份图片校验失败，编号与原图不一致')
        mime, width, height = inspect_image(data)
        if mime != match[1]:
            raise ValueError('备份图片类型与原图不一致')
        result = {'id': row['id'], 'manual': 'none', 'automatic': 'none', 'image_repaired': False}
        # ATTACH uses the existing local ledger path, never a path in the backup.
        with closing(self.images.connect()) as db:
            db.execute('ATTACH DATABASE ? AS qq', (str(self.service.store.path.resolve()),))
            with db:
                db.execute('BEGIN IMMEDIATE')
                old = db.execute('SELECT * FROM assets WHERE id=?', (row['id'],)).fetchone()
                note = db.execute('SELECT * FROM qq.qq_sticker_notes WHERE asset_id=? AND scope=?', (row['id'], scope)).fetchone()
                add_manual = row['manual'] is not None and (old is None or (not old['favorite'] and value['restore_removed']))
                add_auto = row['automatic'] is not None and note is None
                if add_manual and db.execute('SELECT count(*) FROM assets WHERE favorite=1').fetchone()[0] >= MAX_LIBRARY:
                    raise ValueError('手动共用收藏已达 80 张，请先缩小导入范围')
                if add_auto and row['automatic']['enabled'] and db.execute("SELECT count(*) FROM qq.qq_sticker_notes WHERE enabled=1 AND scope LIKE '%:shared'").fetchone()[0] >= LIMIT:
                    raise ValueError('QQ 自动收藏已达 80 张启用上限，请先调整导入范围')
                if old is None:
                    manual = row['manual']
                    db.execute('INSERT INTO assets VALUES (?,?,?,?,?,?,?,?)', (row['id'], manual['title'].strip() if manual else 'QQ自动收藏', manual['tags'] if manual else '', mime, '', int(add_manual), width, height))
                elif add_manual:
                    db.execute('UPDATE assets SET favorite=1 WHERE id=?', (row['id'],))
                if row['manual'] is not None:
                    result['manual'] = 'added' if old is None else 'restored' if add_manual else 'kept'
                if add_auto:
                    fields = row['automatic']
                    db.execute('INSERT INTO qq.qq_sticker_notes (asset_id,scope,title,tags,use_when,avoid_when,source_turn_id,created_at,enabled,revision,category) VALUES (?,?,?,?,?,?,?,?,?,1,?)', (row['id'], scope, *(fields[key].strip() for key in FIELDS), '', time.time(), int(fields['enabled']),fields.get('category','sticker')))
                if row['automatic'] is not None:
                    result['automatic'] = 'added' if add_auto else 'kept'
                path = self.images.root / row['id']
                if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != row['id']:
                    temporary = None
                    try:
                        with tempfile.NamedTemporaryFile(dir=self.images.root, delete=False) as file:
                            temporary = file.name
                            file.write(data)
                        os.replace(temporary, path)
                    finally:
                        if temporary and os.path.exists(temporary):
                            os.unlink(temporary)
                    result['image_repaired'] = old is not None
        return result
