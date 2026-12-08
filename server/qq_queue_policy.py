"""Explicit local queue preferences; absent keys preserve the existing behavior."""
from fastapi import HTTPException

PRIORITIES=('fifo','direct_first')
GROUP_TTLS=(0,30,60,120,180)


def queue_settings(config):
    priority=config.get('queue_priority','fifo')
    ttl=config.get('queue_group_idle_ttl_seconds',0)
    latest=config.get('queue_group_follow_latest',False)
    if priority not in PRIORITIES or type(ttl) is not int or ttl not in GROUP_TTLS or type(latest) is not bool:
        raise ValueError('队列优先级或群文字等待时限无效')
    return {'priority':priority,'group_idle_ttl_seconds':ttl,'follow_latest':latest}


def save_queue_settings(path,value):
    from server.qq_channel import read_config,write_config
    if not isinstance(value,dict) or not {'priority','group_idle_ttl_seconds','previous'}<=value.keys() or value.keys()-{'priority','group_idle_ttl_seconds','previous','follow_latest'}:
        raise ValueError('队列规则参数无效')
    previous=value['previous']
    if not isinstance(previous,dict) or not {'priority','group_idle_ttl_seconds'}<=previous.keys() or previous.keys()-{'priority','group_idle_ttl_seconds','follow_latest'}:
        raise ValueError('请先读取当前队列规则')
    queue_settings({'queue_priority':previous['priority'],'queue_group_idle_ttl_seconds':previous['group_idle_ttl_seconds'],'queue_group_follow_latest':previous.get('follow_latest',False)})
    current=read_config(path)
    actual=queue_settings(current)
    if any(actual[k]!=v for k,v in previous.items()):
        raise HTTPException(409,'队列规则已变化，请重新读取后保存')
    proposed=queue_settings({'queue_priority':value['priority'],'queue_group_idle_ttl_seconds':value['group_idle_ttl_seconds'],'queue_group_follow_latest':value.get('follow_latest',actual['follow_latest'])})
    current.update(queue_priority=proposed['priority'],queue_group_idle_ttl_seconds=proposed['group_idle_ttl_seconds'],queue_group_follow_latest=proposed['follow_latest'])
    write_config(path,current)
    return proposed
