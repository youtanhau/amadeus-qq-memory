"""Synthetic-only collection: no external downloads, models or QQ sends."""
import asyncio
from contextlib import closing
import io
import json

from fastapi import FastAPI, HTTPException
import httpx
from PIL import Image
import pytest
from unittest.mock import AsyncMock

from test_qq_channel import message, PEER, BOT, console_fixture
from test_qq_media import fixture, png, URL
from test_qq_group_media import fixture as group_fixture
from test_qq_groups import event, GROUP, OTHER
from server.qq_channel import console_settings, save_console_settings, register_qq_routes
from server.qq_groups import group_settings, save_group_settings, group_media_settings
from server.qq_sticker_learning import FIELDS, scope_of

NOTE={'title':'开心小猫','tags':'开心、庆祝','use_when':'轻松闲聊或庆祝好消息','avoid_when':'难过、严肃求助或不合适时不发'}


def response(note=NOTE, **extra):
    return json.dumps({'action':None,'say':'かわいいね。','translation':'好可爱。','sticker_collect':note,**extra})


def setup(tmp_path):
    channel,media,query,downloads,config=fixture(tmp_path)
    config.update(enabled=True,auto_collect_stickers=True)
    channel.config_provider=lambda:config
    query.return_value=response()
    return channel,media,query,downloads,config


def current(channel,uid):
    with closing(channel.store.connect()) as db:return dict(db.execute('SELECT * FROM qq_turns WHERE id=?',(uid,)).fetchone())


def capture(channel,config,mid='100'):
    result=asyncio.run(channel.reply({**message(mid,text=''), 'image_url':URL},config))
    return current(channel,result['id'])


def test_one_vision_one_download_persists_real_gif_not_url_or_shared_favorite(tmp_path):
    channel,media,query,downloads,config=setup(tmp_path)
    data=io.BytesIO();Image.new('RGB',(20,20),'red').save(data,'GIF',save_all=True,append_images=[Image.new('RGB',(20,20),'blue')],duration=100)
    raw=data.getvalue();media.downloader=lambda url:downloads.append(url) or raw
    turn=capture(channel,config)
    entry=channel.sticker_learning.view()['entries'][0]
    assert {key:entry[key] for key in FIELDS}==NOTE
    assert entry['scope']==BOT+':shared' and entry['source_turn_id']==turn['id']
    assert query.await_count==1 and downloads==[URL]
    assert 'sticker_collect' in query.call_args.kwargs['response_schema']['required']
    properties=query.call_args.kwargs['response_schema']['properties']['sticker_collect']['anyOf'][1]['properties']
    assert all('简体中文' in field['description'] for key,field in properties.items() if key in FIELDS)
    assert 'SAME normal vision' in json.dumps(query.call_args.args)
    assert media.stickers.image(entry['asset_id']).startswith('data:image/gif;')
    assert not media.stickers.asset(entry['asset_id'])['favorite'] and not media.stickers.snapshot()['items']
    assert URL.encode() not in channel.store.path.read_bytes()
    assert asyncio.run(channel.reply({**message(text=''),'image_url':URL},config))['duplicate']
    assert query.await_count==1 and downloads==[URL]
    assert len(channel.sticker_learning.view()['entries'])==1


@pytest.mark.parametrize('mode',['off','vision-off','failed-image','no-image','null'])
def test_unavailable_or_unapproved_images_never_collect(tmp_path,mode):
    channel,media,query,downloads,config=setup(tmp_path)
    value={**message(text='你好'),'image_url':URL}
    if mode=='off':config['auto_collect_stickers']=False
    if mode=='vision-off':config['receive_images']=False
    if mode=='failed-image':media.downloader=lambda _:b'broken'
    if mode=='no-image':value.pop('image_url')
    if mode=='quoted':value['reply_to']='900'
    query.return_value=response(None) if mode=='null' else json.dumps({'action':None,'say':'はい','translation':'好'})
    result=asyncio.run(channel.reply(value,config))
    assert result['reply'] and not channel.sticker_learning.view()['entries']
    assert query.await_count==1
    assert ('sticker_collect' in query.call_args.kwargs['response_schema']['required'])==(mode=='null')
    if mode=='vision-off':assert not downloads


def test_failed_generation_and_midflight_pause_or_toggle_do_not_commit(tmp_path):
    channel,media,query,_,config=setup(tmp_path)
    query.side_effect=ValueError('synthetic failure')
    with pytest.raises(ValueError):capture(channel,config)
    assert not channel.sticker_learning.view()['entries'] and not media.stickers.snapshot()['items']
    async def revoked(*args,**kw):config['auto_collect_stickers']=False;return response()
    query.side_effect=revoked
    capture(channel,config,'101')
    assert not channel.sticker_learning.view()['entries']
    config['auto_collect_stickers']=True
    async def paused(*args,**kw):
        channel.store.set_peer_control(BOT,PEER,True,channel.store.peer_control(BOT,PEER)['revision'])
        return response()
    query.side_effect=paused
    capture(channel,config,'102')
    assert not channel.sticker_learning.view()['entries']


def test_shared_catalog_and_delivery_work_across_friends_and_groups_but_not_other_bots(tmp_path):
    channel,media,query,_,config=setup(tmp_path);turn=capture(channel,config)
    entry=channel.sticker_learning.view()['entries'][0];asset=entry['asset_id']
    public=asyncio.run(media.catalog({**config,'send_stickers':True}))
    catalog=channel.sticker_learning.catalog(turn,public)
    assert catalog['items'][0]['use_when']==NOTE['use_when']
    choice={'kind':'library','value':asset}
    assert asyncio.run(media.resolve(choice,catalog))[:2]==(asset,'library')
    outgoing={**turn,'sticker_id':asset,'sticker_kind':'library'}
    assert asyncio.run(media.delivery(outgoing,{'send_stickers':True},learning=channel.sticker_learning))
    for alien in [{**turn,'user_id':'222222222'},{**turn,'group_id':GROUP}]:
        assert channel.sticker_learning.catalog(alien,public)['items'][0]['id']==asset
        assert asyncio.run(media.delivery({**outgoing,**{key:alien[key] for key in ('user_id','group_id') if key in alien}}, {'send_stickers':True},learning=channel.sticker_learning))
    foreign={**turn,'bot_id':'111111111'}
    assert not channel.sticker_learning.catalog(foreign,public)['items']
    assert asyncio.run(media.delivery({**outgoing,'bot_id':'111111111'},{'send_stickers':True},learning=channel.sticker_learning)) is None
    assert not asyncio.run(media.resolve(choice,public))[0]
    assert asyncio.run(media.delivery(outgoing,{'send_stickers':False},learning=channel.sticker_learning)) is None


def test_disabled_entry_stays_disabled_on_resend_and_optimistic_edit_protects_conditions(tmp_path):
    channel,media,query,_,config=setup(tmp_path);turn=capture(channel,config)
    entry=channel.sticker_learning.view()['entries'][0]
    patch={'operation':'learned_update','asset_id':entry['asset_id'],'scope':entry['scope'],'revision':entry['revision'],**NOTE,'use_when':'分享喜讯时','enabled':False}
    view=channel.sticker_learning.change(patch);assert view['entries'][0]['use_when']=='分享喜讯时'
    with pytest.raises(HTTPException):channel.sticker_learning.change(patch)
    capture(channel,config,'101');assert not channel.sticker_learning.view()['entries'][0]['enabled']
    assert len(channel.sticker_learning.view()['entries'])==1
    outgoing={**turn,'sticker_id':entry['asset_id'],'sticker_kind':'library'}
    assert asyncio.run(media.delivery(outgoing,{'send_stickers':True},learning=channel.sticker_learning)) is None


@pytest.mark.parametrize('note',[{**NOTE,'scope':'other'},{**NOTE,'title':''},{**NOTE,'use_when':'x'*121},{**NOTE,'tags':'x\nprivate'}])
def test_invalid_metadata_does_not_discard_text_or_persist(note,tmp_path):
    channel,media,query,_,config=setup(tmp_path);query.return_value=response(note)
    assert capture(channel,config)['state']=='generated'
    assert not channel.sticker_learning.view()['entries']


def test_public_manual_favorite_and_metadata_are_preserved(tmp_path):
    channel,media,query,_,config=setup(tmp_path)
    original=media.stickers.import_image(png(),'手工名称','手工标签')
    turn=capture(channel,config)
    assert media.stickers.asset(original['id'])['title']=='手工名称'
    assert media.stickers.snapshot()['items'][0]['tags']=='手工标签'
    catalog=channel.sticker_learning.catalog(turn,asyncio.run(media.catalog({'send_stickers':True})))
    assert len(catalog['items'])==1 and catalog['items'][0]['title']=='手工名称'
    assert catalog['items'][0]['avoid_when']==NOTE['avoid_when']
    assert 'avoid_when' not in media.stickers.snapshot()['items'][0]


def test_capacity_and_source_integrity_are_checked_before_cache(tmp_path,monkeypatch):
    channel,media,query,_,config=setup(tmp_path)
    monkeypatch.setattr('server.qq_sticker_learning.LIMIT',0)
    turn=capture(channel,config);assert not channel.sticker_learning.view()['entries']
    with closing(media.stickers.connect()) as db:assert db.execute('SELECT count(*) FROM assets').fetchone()[0]==0
    monkeypatch.setattr('server.qq_sticker_learning.LIMIT',80)
    asyncio.run(channel.sticker_learning.collect({**turn,'text':'forged'},NOTE,png(),config))
    assert not channel.sticker_learning.view()['entries']


def test_silent_group_collection_can_be_reused_in_private_and_other_groups(tmp_path):
    group,private,query,_,_,config,downloads,media=group_fixture(tmp_path)
    config.update(group_receive_images=True,group_auto_collect_stickers=True,group_response_tier=4)
    query.return_value=response(say='',translation='',respond=False)
    result=asyncio.run(group.reply(event(text='',image_url=URL,mentioned=False),config))
    assert result['state']=='silent' and not result['reply']
    turn=group.store.turn(result['id']);entry=group.sticker_learning.view()['entries'][0]
    assert entry['scope']==BOT+':shared' and downloads==[URL] and query.await_count==1
    catalog={'enabled':True,'online':False,'items':[]}
    assert group.sticker_learning.catalog(turn,catalog)['items'][0]['id']==entry['asset_id']
    assert group.sticker_learning.catalog({**turn,'group_id':OTHER},catalog)['items'][0]['id']==entry['asset_id']
    assert private.sticker_learning.catalog({**turn,'group_id':''},catalog)['items'][0]['id']==entry['asset_id']
    outgoing={**turn,'sticker_id':entry['asset_id'],'sticker_kind':'library'}
    assert asyncio.run(media.delivery(outgoing,{'send_stickers':True},learning=group.sticker_learning))


def test_admin_management_and_legacy_settings_preserve_new_independent_flags(tmp_path):
    channel,media,query,_,cfg=setup(tmp_path/'image');capture(channel,cfg)
    _,_,_,active,config,file,_=console_fixture(tmp_path/'admin')
    config.update(auto_collect_stickers=True,group_auto_collect_stickers=True)
    file.write_text(json.dumps(config))
    legacy=console_settings(config);legacy.pop('auto_collect_stickers');saved=save_console_settings(file,legacy)
    assert saved['auto_collect_stickers'] is True
    old_group=group_settings(json.loads(file.read_text()));old_group.pop('group_auto_collect_stickers')
    assert save_group_settings(file,old_group)['group_auto_collect_stickers'] is True
    app=FastAPI();register_qq_routes(app,ready=lambda:True,active=lambda:active,persona=lambda _: '',config_path=file,channel=channel)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as client:
            client.headers['Authorization']='Bearer '+config['token']
            assert (await client.get('/qq/stickers')).status_code==401
            client.headers['Authorization']='Bearer '+config['console_token']
            entry=(await client.get('/qq/stickers')).json()['learned']['entries'][0]
            body={'operation':'learned_update','asset_id':entry['asset_id'],'scope':entry['scope'],'revision':entry['revision'],**NOTE,'enabled':False}
            assert (await client.post('/qq/stickers',json=body)).status_code==200
            assert (await client.post('/qq/stickers',json=body)).status_code==409
            assert (await client.post('/qq/stickers',json={**body,'target':'another'})).status_code==400
    asyncio.run(run())


def test_same_image_received_in_two_groups_has_one_shared_collection(tmp_path):
    group,private,query,_,_,config,downloads,media=group_fixture(tmp_path)
    config.update(group_receive_images=True,group_auto_collect_stickers=True)
    query.return_value=response()
    asyncio.run(group.reply(event(image_url=URL),config))
    asyncio.run(group.reply(event('101',group_id=OTHER,image_url=URL),config))
    rows=group.sticker_learning.view()['entries']
    assert len(rows)==1
    assert rows[0]['scope']==BOT+':shared'
    assert not media.stickers.snapshot()['items'] and query.await_count==2


def test_private_and_group_collection_flags_are_exact_independent_booleans(tmp_path):
    from server.qq_channel import validate_chat_settings, CHAT_DEFAULTS
    with pytest.raises(ValueError):validate_chat_settings({**CHAT_DEFAULTS,'auto_collect_stickers':1})
    with pytest.raises(ValueError):group_settings({'group_auto_collect_stickers':1})
    assert not group_settings({'auto_collect_stickers':True})['group_auto_collect_stickers']


def test_scoped_library_is_rechecked_on_authenticated_private_delivery(tmp_path):
    channel,media,query,_,config=setup(tmp_path/'image');turn=capture(channel,config)
    asset=channel.sticker_learning.view()['entries'][0]
    config['send_stickers']=True
    channel.store.delivery(turn['id'],'sending');channel.store.delivery(turn['id'],'sent','200')
    query.return_value=json.dumps({'action':None,'say':'うれしいね。','translation':'好开心。','sticker':{'kind':'library','value':asset['asset_id']},'image_collect':None,'interaction_preference':None})
    result=asyncio.run(channel.reply(message('101','请发表情包'),config))
    _,_,_,active,admin_cfg,file,_=console_fixture(tmp_path/'admin')
    admin_cfg.update(send_stickers=True);file.write_text(json.dumps(admin_cfg))
    app=FastAPI();register_qq_routes(app,ready=lambda:True,active=lambda:active,persona=lambda _: '',config_path=file,channel=channel)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1',headers={'Authorization':'Bearer '+admin_cfg['token']}) as client:
            receipt=await client.post('/qq/delivery',json={'id':result['id'],'state':'sending'})
            assert receipt.status_code==200 and receipt.json()['sticker'].startswith('data:image/png;')
    asyncio.run(run())


@pytest.mark.parametrize('is_group',[False,True])
def test_video_frames_replacing_attachment_cannot_be_saved_as_the_original_meme(tmp_path,is_group):
    if is_group:
        service,private,query,_,_,config,_,media=group_fixture(tmp_path)
        config.update(group_receive_images=True,group_auto_collect_stickers=True)
        value=event(image_url=URL,text='/观看 https://www.bilibili.com/video/BV1synthetic')
    else:
        service,media,query,_,config=setup(tmp_path);private=service
        value={**message(text='/观看 https://www.bilibili.com/video/BV1synthetic'),'image_url':URL}
    video_visual={'reason':'synthetic_video'}
    private.reading.read=AsyncMock(return_value={'source':'qq','kind':'video_frames','state':'ready','visual':video_visual,'sampled_times':[0],'url':'https://www.bilibili.com/video/BV1synthetic'})
    query.return_value=json.dumps({'action':None,'say':'映像です。','translation':'这是视频画面。','video_memory':{'summary':'合成画面','impression':'平静','topics':[],'highlights':[]}})
    assert asyncio.run(service.reply(value,config))['reply']
    assert query.call_args.kwargs['visual_context']==video_visual
    assert 'sticker_collect' not in query.call_args.kwargs['response_schema']['properties']
    assert not service.sticker_learning.view()['entries'] and query.await_count==1


def test_legacy_collections_merge_once_preserving_conditions_disable_and_original_rows(tmp_path):
    from server.qq_sticker_learning import QQStickerLearning
    channel,media,query,_,config=setup(tmp_path)
    asset=media.stickers.import_image(png(),'QQ自动收藏','','',False)['id']
    rows=[(asset,BOT+':private:'+PEER,'编辑过的名称','庆祝','分享好消息','严肃场合不用','source1',100,1,3),
        (asset,BOT+':group:'+GROUP,'旧群名称','开心','轻松时','求助时不用','source2',200,0,1),
        (asset,'111111111:private:'+PEER,'其他机器人','开心','轻松时','严肃时不用','source3',300,1,1)]
    with closing(channel.store.connect()) as db,db:
        db.executemany('INSERT INTO qq_sticker_notes (asset_id,scope,title,tags,use_when,avoid_when,source_turn_id,created_at,enabled,revision) VALUES (?,?,?,?,?,?,?,?,?,?)',rows)
        QQStickerLearning.schema(db)
    entries=channel.sticker_learning.view()['entries']
    assert len(entries)==2
    shared=next(row for row in entries if row['scope']==BOT+':shared')
    assert shared['title']=='编辑过的名称' and shared['use_when']=='分享好消息' and not shared['enabled']
    channel.sticker_learning.change({'operation':'learned_update','asset_id':asset,'scope':shared['scope'],'revision':shared['revision'],**NOTE,'enabled':True})
    with closing(channel.store.connect()) as db,db:
        QQStickerLearning.schema(db)
        assert {tuple(row) for row in db.execute("SELECT asset_id,scope,title,tags,use_when,avoid_when,source_turn_id,created_at,enabled,revision FROM qq_sticker_notes WHERE scope NOT LIKE '%:shared'")}==set(rows)
    assert channel.sticker_learning.allowed(asset,BOT+':shared')
    assert next(row for row in channel.sticker_learning.view()['entries'] if row['scope']==BOT+':shared')['title']==NOTE['title']


def test_private_collected_meme_is_selected_in_group_and_disable_stops_both(tmp_path):
    group,private,query,_,_,config,_,media=group_fixture(tmp_path)
    config.update(auto_collect_stickers=True,receive_images=True,group_send_stickers=True)
    query.return_value=response()
    turn=capture(private,config)
    entry=private.sticker_learning.view()['entries'][0]
    query.return_value=json.dumps({'action':None,'say':'おめでとう。','translation':'恭喜。','sticker':{'kind':'library','value':entry['asset_id']},'interaction_preference':None})
    result=asyncio.run(group.reply(event(),config));outgoing=group.store.turn(result['id'])
    assert outgoing['sticker_id']==entry['asset_id']
    assert asyncio.run(media.delivery(outgoing,group_media_settings(config),learning=group.sticker_learning))
    group.sticker_learning.change({'operation':'learned_remove','asset_id':entry['asset_id'],'scope':entry['scope'],'revision':entry['revision']})
    assert asyncio.run(media.delivery(outgoing,group_media_settings(config),learning=group.sticker_learning)) is None
    assert asyncio.run(media.delivery({**turn,'sticker_id':entry['asset_id'],'sticker_kind':'library'},{'send_stickers':True},learning=private.sticker_learning)) is None
