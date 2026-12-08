import asyncio
from contextlib import closing
import json
import sqlite3
from unittest.mock import AsyncMock

import pytest

from server.qq_web import QQWeb
from test_qq_channel import fixture,console_fixture,message,BOT,PEER,console_settings
from test_qq_groups import setup,event,GROUP
from test_qq_reading import ARTICLE,page,ROLE,OTHER_ROLE

QUERY='噬血代码2 最近更新'
EVIDENCE='Title: Official update\nURL: https://example.com/update\nContent: New public update.'


def reply(**extra):return json.dumps({'action':None,'say':'確認したよ。','translation':'查到了公开更新。',**extra},ensure_ascii=False)
def plan(kind,value):return reply(say='',translation='',web_request={'kind':kind,'value':value})


def enabled(tmp_path):
    private,store,query,_,active,config=fixture(tmp_path)
    config.update(auto_web=True,web_search=True)
    search=AsyncMock(return_value={'text':EVIDENCE});private.web=QQWeb(search,bilibili_search=AsyncMock(return_value=[]))
    private.reading.reader.read=AsyncMock(return_value=page())
    return private,store,query,active,config,search


def test_normal_chat_remains_one_generation_and_disabled_mode_has_no_new_field(tmp_path):
    private,_,query,_,config,search=enabled(tmp_path)
    query.return_value=reply(web_request=None)
    asyncio.run(private.reply(message(text='你好'),config))
    assert query.await_count==1 and search.await_count==0
    config['auto_web']=False;query.reset_mock();query.return_value=reply()
    asyncio.run(private.reply(message('101','你好'),config))
    assert query.await_count==1 and 'web_request' not in query.call_args.kwargs['response_schema']['properties']


def test_search_is_once_then_grounded_final_with_real_source_receipt(tmp_path):
    from test_qq_bounded_search import scripted,action
    private,store,query,_,config,search=enabled(tmp_path)
    scripted(query,[action(query=QUERY),action('finish')])
    result=asyncio.run(private.reply(message(text='帮我查 '+QUERY),config))
    assert query.await_count==4 and search.await_count==1
    assert 'https://example.com/update' in store.turn(result['id'])['search_sources'] and '本次搜索来源' not in result['reply']
    assert 'web_request' not in query.call_args.kwargs['response_schema']['properties']
    assert 'New public update' in str(query.call_args.args[0])
    assert store.turn(result['id'])['search_state']=='ready'


@pytest.mark.parametrize('kind,value,text',[
    ('search','test nickname only','帮我搜索公开游戏资料'),
    ('read',ARTICLE,'只是打个招呼'),
    ('read','https://127.0.0.1/private','读取 https://127.0.0.1/private'),
])
def test_history_arguments_or_unsupported_links_never_reach_network(tmp_path,kind,value,text):
    private,_,query,_,config,search=enabled(tmp_path)
    if kind=='search':
        from test_qq_bounded_search import scripted,action
        scripted(query,[action('clarify')])
    else:query.side_effect=[plan(kind,value),reply()]
    result=asyncio.run(private.reply(message(text=text),config))
    assert query.await_count==2 and search.await_count==0
    private.reading.reader.read.assert_not_awaited()
    assert private.store.turn(result['id'])['search_state']=='invalid'
    assert '本次自主查询未执行：' not in result['reply']


@pytest.mark.parametrize('change',['switch','role','peer'])
def test_revocation_during_plan_stops_before_network_or_second_generation(tmp_path,change):
    private,store,query,active,config,search=enabled(tmp_path)
    async def first(*_a,**_kw):
        if change=='switch':config['auto_web']=False
        if change=='role':active['character_id']='kurisu'
        if change=='peer':config['allowed_users']=[]
        return plan('search',QUERY)
    query.side_effect=first
    result=asyncio.run(private.reply(message(text=QUERY),config))
    assert query.await_count==1 and search.await_count==0 and not result['reply']
    assert store.turn(result['id'])['state']=='cancelled'


def test_revocation_during_fetch_stops_the_followup_and_never_retries(tmp_path):
    from test_qq_bounded_search import scripted,action
    private,_,query,_,config,search=enabled(tmp_path)
    scripted(query,[action(query=QUERY)])
    async def fetched(*_a):config['auto_web']=False;return {'text':EVIDENCE}
    search.side_effect=fetched
    result=asyncio.run(private.reply(message(text=QUERY),config))
    assert query.await_count==2 and search.await_count==1 and not result['reply']


def test_failed_search_is_explained_and_not_retried(tmp_path):
    from test_qq_bounded_search import scripted,action
    private,_,query,_,config,search=enabled(tmp_path)
    search.return_value={'is_error':True};scripted(query,[action(query=QUERY),action('finish')],final='这次联网搜索失败，没有拿到资料。')
    result=asyncio.run(private.reply(message(text=QUERY),config))
    assert query.await_count==4 and search.await_count==1 and '联网搜索失败' in result['reply']


def test_final_cannot_start_another_tool_chain(tmp_path):
    from test_qq_bounded_search import action,output
    private,store,query,_,config,search=enabled(tmp_path)
    steps=iter([action(query=QUERY),action('finish')])
    async def respond(*_,response_schema,**__):
        if 'search_action' in response_schema['properties']:return json.dumps(next(steps))
        if 'web_request' in response_schema['properties']:return plan('search',QUERY)
        return json.dumps({**json.loads(output(response_schema)),'web_request':{'kind':'search','value':QUERY}})
    query.side_effect=respond
    with pytest.raises(ValueError):asyncio.run(private.reply(message(text=QUERY),config))
    assert query.await_count==4 and search.await_count==1


def test_reading_note_is_saved_atomically_only_in_its_conversation_and_can_be_removed(tmp_path):
    private,_,query,_,config,search=enabled(tmp_path)
    private.reading.store.change(ROLE,'memory',enabled=True,revision=0)
    query.side_effect=[plan('read',ARTICLE),reply(reading_note='公开网页介绍周末试玩活动。')]
    result=asyncio.run(private.reply(message(text='请读这篇 '+ARTICLE),config))
    assert query.await_count==2 and search.await_count==0 and private.reading.reader.read.await_count==1
    assert result['reply']=='查到了公开更新。'
    memory=private.reading.store
    assert '周末试玩' in memory.reference(ROLE,scope=f'{BOT}:private:{PEER}')
    assert '周末试玩' not in memory.reference(ROLE,scope=f'{BOT}:group:{GROUP}')
    assert '周末试玩' not in memory.reference(ROLE,scope=f'{BOT}:private:111111111')
    assert '周末试玩' not in memory.reference(OTHER_ROLE,scope=f'{BOT}:private:{PEER}')
    assert not memory.seen(ROLE,ARTICLE)
    entry=memory.view(ROLE)['entries'][0]
    memory.change(OTHER_ROLE,'remove_note',id=entry['id'])
    assert len(memory.view(ROLE)['entries'])==1
    memory.change(ROLE,'remove_note',id=entry['id'])
    assert not memory.view(ROLE)['entries']


def test_failed_reply_write_rolls_back_the_reading_note(tmp_path):
    private,store,query,_,config,_=enabled(tmp_path)
    private.reading.store.change(ROLE,'memory',enabled=True,revision=0)
    query.side_effect=[plan('read',ARTICLE),reply(reading_note='公开资料摘要。')]
    with closing(store.connect()) as db,db:
        db.execute("CREATE TRIGGER fail_ack BEFORE UPDATE OF state ON qq_turns WHEN NEW.state='generated' BEGIN SELECT RAISE(ABORT,'synthetic'); END")
    with pytest.raises(sqlite3.IntegrityError):asyncio.run(private.reply(message(text='阅读 '+ARTICLE),config))
    assert not private.reading.store.view(ROLE)['entries']


def test_group_search_requires_native_mention_and_does_not_depend_on_private_switch(tmp_path):
    from test_qq_bounded_search import scripted,action
    group,private,query,_,_,config,_=setup(tmp_path)
    config.update(group_auto_web=True,group_web_search=True,group_response_tier=4,enabled=False)
    search=AsyncMock(return_value={'text':EVIDENCE});private.web=QQWeb(search)
    query.return_value=reply(respond=True)
    asyncio.run(group.reply(event(text=QUERY,mentioned=False),config))
    assert query.await_count==1 and search.await_count==0
    query.reset_mock();scripted(query,[action(query=QUERY),action('finish')])
    result=asyncio.run(group.reply(event('101',text=QUERY),config))
    assert query.await_count==4 and search.await_count==1 and 'https://example.com/update' in group.store.turn(result['id'])['search_sources']


def test_explicit_search_stays_on_its_original_single_generation_path(tmp_path):
    private,_,query,_,config,search=enabled(tmp_path);query.return_value=reply()
    result=asyncio.run(private.reply(message(text='/搜索 '+QUERY),config))
    assert query.await_count==1 and search.await_count==1 and '本次搜索来源' in result['reply']


def test_settings_keep_existing_flags_and_credentials_and_link_changes_keep_note_preference(tmp_path):
    from server.qq_channel import save_console_settings,read_config
    app,store,query,_,config,file,_=console_fixture(tmp_path)
    saved=save_console_settings(file,{**console_settings(config),'auto_web':True})
    legacy={k:v for k,v in saved.items() if k!='auto_web'}
    assert save_console_settings(file,legacy)['auto_web']
    assert read_config(file)['token']==config['token']
    from server.qq_reading import ReadingStore
    memory=ReadingStore(store)
    memory.change(ROLE,'memory',enabled=True,revision=0)
    assert memory.change(ROLE,'links',enabled=False,revision=1)['link_memory']
    query.assert_not_awaited()


def test_group_reading_note_stays_in_the_original_group(tmp_path):
    group,private,query,_,_,config,_=setup(tmp_path)
    config['group_auto_web']=True
    private.reading.store.change(ROLE,'memory',enabled=True,revision=0)
    private.reading.reader.read=AsyncMock(return_value=page())
    query.side_effect=[plan('read',ARTICLE),reply(reading_note='本页介绍周末的公开试玩活动。')]
    result=asyncio.run(group.reply(event(text='请阅读 '+ARTICLE),config))
    assert result['reply']=='查到了公开更新。' and query.await_count==2
    assert '公开试玩' in private.reading.store.reference(ROLE,scope=f'{BOT}:group:{GROUP}')
    assert '公开试玩' not in private.reading.store.reference(ROLE,scope=f'{BOT}:private:{PEER}')


def test_disabling_note_storage_during_final_generation_prevents_the_write(tmp_path):
    private,_,query,_,config,_=enabled(tmp_path)
    private.reading.store.change(ROLE,'memory',enabled=True,revision=0)
    async def final(*_a,**_kw):
        private.reading.store.change(ROLE,'memory',enabled=False,revision=1)
        return reply(reading_note='这条不应保存。')
    async def respond(*args,**kwargs):
        return plan('read',ARTICLE) if query.await_count==1 else await final(*args,**kwargs)
    query.side_effect=respond
    result=asyncio.run(private.reply(message(text='阅读 '+ARTICLE),config))
    assert '保存到本会话' not in result['reply'] and not private.reading.store.view(ROLE)['entries']


def test_group_setting_is_independent_revisioned_and_legacy_saves_keep_it(tmp_path):
    from server.qq_groups import group_settings,save_group_settings
    app,_,query,_,config,file,_=console_fixture(tmp_path)
    config.update(group_enabled=True,allowed_groups=[GROUP]);file.write_text(json.dumps(config),encoding='utf-8')
    saved=save_group_settings(file,{**group_settings(config),'group_auto_web':True})
    legacy={k:v for k,v in saved.items() if k!='group_auto_web'}
    assert save_group_settings(file,legacy)['group_auto_web']
    with pytest.raises(ValueError):save_group_settings(file,{**saved,'group_auto_web':'yes'})
    assert not json.loads(file.read_text()).get('auto_web',False)
    query.assert_not_awaited()
