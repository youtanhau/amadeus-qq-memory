"""Authentication for independently scoped loopback integrations."""
import hmac
import json
from pathlib import Path
import re

from fastapi import HTTPException


def local_config(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        if (set(value) != {'enabled', 'token'} or type(value['enabled']) is not bool
                or not isinstance(value['token'], str) or not re.fullmatch(r'[a-f0-9]{64}', value['token'])):
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError):
        raise HTTPException(503, '本机独立连接尚未配置') from None


def authorize_local(request, path, ready):
    if (request.client is None or request.client.host not in ('127.0.0.1', '::1')
            or request.headers.get('origin')):
        raise HTTPException(403, '仅允许本机独立连接')
    config = local_config(path)
    if not hmac.compare_digest(request.headers.get('authorization', ''), 'Bearer ' + config['token']):
        raise HTTPException(401, '独立连接认证失败')
    if not config['enabled'] or not ready():
        raise HTTPException(503, '独立连接未开启或后台尚未就绪')
    return config
