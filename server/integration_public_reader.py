"""Narrow local public-reading interface; no conversation, memory or send access."""
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from server.qq_diagnostics import processing_facts
from server.qq_public_reader import HOSTS, page_url
from server.qq_http_reader import public_url
from server.qq_video import evidence
from server.integration_local import authorize_local


def register_public_reader_routes(app, *, ready, active, service, config_path, idle_check):
    def authorize(request):
        return authorize_local(request, config_path, ready)

    @app.get('/integrations/public-reader/status')
    async def status(request: Request):
        authorize(request)
        if request.query_params:
            raise HTTPException(400, '阅读状态不接受查询参数')
        return {'ready': True, 'capability': 'public_page_read', 'writes_memory': False,
                'uses_role_model': False, 'sends_messages': False, 'video_mode': 'metadata_only'}

    @app.post('/integrations/public-reader/read')
    async def read(request: Request):
        config = authorize(request)
        if request.query_params or len(await request.body()) > 2048:
            raise HTTPException(400, '阅读请求范围或大小无效')
        try:
            body = await request.json()
            if (not isinstance(body, dict) or set(body) != {'url', 'images'}
                    or type(body['images']) is not bool or not isinstance(body['url'], str)):
                raise ValueError()
            url = page_url(body['url']) if urlsplit(body['url']).hostname in HOSTS else public_url(body['url'])
        except (ValueError, TypeError):
            raise HTTPException(400, '仅接受当前公开网页地址和图片开关') from None
        private = service()
        if private.lock.locked() or not await idle_check() or private.lock.locked():
            raise HTTPException(409, '当前聊天、播放或任务正在使用后台，请空闲后再读')
        async with private.lock:
            role = active()['character_id']
            current = private.config_provider() if private.config_provider else {}
            result = await private.reading.read(url, role, images=body['images'] and current.get('receive_images', True), video=False)
            latest = authorize(request)
            if latest != config or active()['character_id'] != role:
                raise HTTPException(409, '阅读连接或当前角色已变化，本次结果未采用')
            visual = result.get('visual') or {}
            frames = visual.get('frames') or ([visual['frame']] if visual.get('frame') else [])
            current = private.config_provider() if private.config_provider else {}
            if frames and (not body['images'] or not current.get('receive_images', True)):
                raise HTTPException(409, '图片读取权限已变化，本次图片结果未采用')
            return {'state': result['state'], 'evidence': evidence(result), 'images': frames,
                    'processing': processing_facts(result.get('_processing'))}
