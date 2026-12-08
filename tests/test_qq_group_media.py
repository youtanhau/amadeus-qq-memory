import asyncio
from contextlib import closing
import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from test_qq_groups import setup, event, sent, GROUP, BOT
from test_qq_media import png, URL
from server.chat_stickers import StickerStore
from server.qq_channel import register_qq_routes
from server.qq_groups import QQGroupStore, group_media_settings, group_settings, incoming_group
from server.qq_media import QQMedia


def fixture(tmp_path):
    group, private, query, secret, active, config, public=setup(tmp_path)
    downloads=[]
    media=QQMedia(StickerStore(tmp_path/'stickers'),downloader=lambda url:downloads.append(url) or png())
    private.media=media
    return group,private,query,secret,active,config,downloads,media


def test_new_media_defaults_are_off_and_do_not_follow_private_flags():
    settings=group_settings({'receive_images':True,'send_stickers':True,'sticker_online':True})
    assert settings['group_receive_images'] is False and settings['group_send_stickers'] is False
    assert group_media_settings({'group_send_stickers':True,'sticker_online':True})=={'send_stickers':True,'sticker_online':False}


@pytest.mark.parametrize('key',['group_receive_images','group_send_stickers'])
def test_media_flags_are_exact_booleans(key):
    with pytest.raises(ValueError):group_settings({key:1})


def test_image_only_mention_current_pixels_once_no_signed_url_persistence_or_private_notes(tmp_path):
    group,private,query,secret,active,config,downloads,media=fixture(tmp_path)
    config['group_receive_images']=True
    value=event(text='',image_url=URL)
    first=asyncio.run(group.reply(value,config))
    assert query.call_args.kwargs['visual_context']['frame']['mime']=='image/jpeg'
    assert URL not in json.dumps(query.call_args.args)
    assert downloads==[URL] and query.await_count==1
    assert asyncio.run(group.reply(value,config))['duplicate']
    assert downloads==[URL] and query.await_count==1
    with pytest.raises(ValueError):asyncio.run(group.reply({**value,'image_url':URL+'changed'},config))
    secret.assert_not_awaited()
    assert URL.encode() not in group.store.path.read_bytes()
    sent(group,first)
    asyncio.run(group.reply(event('101',reply_to='100'),config))
    assert 'visual_context' not in query.call_args.kwargs
    prompt=json.dumps(query.call_args.args,ensure_ascii=False)
    assert 'no historical image pixels' in prompt and '历史像素未保留' in prompt
    assert 'dataBase64' not in prompt and URL not in prompt and downloads==[URL]
    page=group.store.browse(BOT,GROUP,active['character_id'])
    assert page['turns'][1]['image_state']=='ready'


@pytest.mark.parametrize('url',['file:///secret.png','https://localhost/a','http://gchat.qpic.cn/a','https://gchat.qpic.cn.evil.test/a','https://gchat.qpic.cn:1234/a',None])
def test_group_image_source_rejected_before_download_or_model(tmp_path,url):
    group,_,query,_,_,config,downloads,_=fixture(tmp_path)
    config['group_receive_images']=True
    with pytest.raises(ValueError):asyncio.run(group.reply(event(image_url=url),config))
    assert not downloads;query.assert_not_awaited()


def test_disabled_or_failed_image_reports_missing_pixels_and_keeps_text(tmp_path):
    group,_,query,_,_,config,downloads,media=fixture(tmp_path)
    result=asyncio.run(group.reply(event(image_url=URL),config))
    assert not downloads and 'disabled' in query.call_args.kwargs['visual_context']['error']
    assert group.store.turn(result['id'])['image_state']=='disabled'
    config['group_receive_images']=True;media.downloader=lambda url:b'broken'
    result=asyncio.run(group.reply(event('101',image_url=URL),config))
    assert 'error' in query.call_args.kwargs['visual_context'] and 'frame' not in query.call_args.kwargs['visual_context']
    assert result['reply'] and group.store.turn(result['id'])['image_state']=='failed'


def test_group_cooldown_and_revocation_precede_image_io(tmp_path):
    group,_,query,_,_,config,downloads,_=fixture(tmp_path)
    config.update(group_receive_images=True,group_reply_interval_seconds=15)
    first=asyncio.run(group.reply(event(),config));sent(group,first)
    assert asyncio.run(group.reply(event('101',image_url=URL),config))['state']=='cooldown'
    config['group_enabled']=False
    with pytest.raises(PermissionError):asyncio.run(group.reply(event('102',image_url=URL),config))
    assert not downloads and query.await_count==1


def test_group_sticker_uses_shared_favorites_only_in_same_generation(tmp_path):
    group,_,query,_,_,config,_,media=fixture(tmp_path)
    asset=media.stickers.import_image(png(),'开心','happy')
    config.update(group_send_stickers=True,send_stickers=False,sticker_online=True)
    query.return_value=json.dumps({'action':None,'say':'こんにちは','translation':'你好','sticker':{'kind':'library','value':asset['id']}})
    result=asyncio.run(group.reply(event(),config));turn=group.store.turn(result['id'])
    assert query.await_count==1 and turn['sticker_id']==asset['id']
    assert 'sticker' in query.call_args.kwargs['response_schema']['required']
    assert asyncio.run(media.delivery(turn,group_media_settings(config))).startswith('data:image/png;base64,')
    assert asyncio.run(media.delivery(turn,group_media_settings({}))) is None
    media.stickers.update(asset['id'],favorite=False)
    assert asyncio.run(media.delivery(turn,group_media_settings(config))) is None


@pytest.mark.parametrize('choice',[{'kind':'search','value':'happy cat'},{'kind':'library','value':'https://evil.test/image'},None])
def test_group_sticker_failure_or_no_choice_keeps_reply_and_never_searches(tmp_path,choice):
    group,_,query,_,_,config,_,media=fixture(tmp_path)
    media.stickers.import_image(png(),'开心');config['group_send_stickers']=True
    media.search=lambda q:pytest.fail('Group cannot inherit private online search')
    query.return_value=json.dumps({'action':None,'say':'はい','translation':'好的','sticker':choice})
    result=asyncio.run(group.reply(event(),config));turn=group.store.turn(result['id'])
    assert result['reply']=='好的' and not turn['sticker_id']
    assert bool(turn['media_error'])==(choice is not None)


def test_old_group_table_migration_retains_every_original_column_and_turn(tmp_path):
    group,_,_,_,active,config,_,_=fixture(tmp_path)
    turn,created=group.store.claim(incoming_group(event(),config,time.time()),active['character_id'],time.time())
    assert created and group.store.finish(turn['id'],'はい','好')
    sent(group,turn)
    columns=('image_key','image_state','sticker_id','sticker_kind','media_error')
    with closing(group.store.connect()) as db,db:
        for column in columns:db.execute(f'ALTER TABLE qq_group_turns DROP COLUMN {column}')
        db.execute('ALTER TABLE qq_group_turns DROP COLUMN extra_message_ids')
        db.execute('ALTER TABLE qq_group_turns DROP COLUMN message_breaks')
        db.execute('ALTER TABLE qq_group_turns DROP COLUMN sent_message_parts')
        before=dict(db.execute('SELECT * FROM qq_group_turns').fetchone())
    restored=QQGroupStore(group.store.path);after=restored.turn(turn['id'])
    assert {k:after[k] for k in before}==before
    assert all(after[k]=='' for k in columns)
    assert after['extra_message_ids']=='[]'
    assert after['message_breaks']=='[]'
    assert after['sent_message_parts']=='[]'


@pytest.mark.parametrize('revoke',['none','setting','favorite'])
def test_group_delivery_claim_gets_trusted_image_and_respects_latest_library_policy(tmp_path,monkeypatch,revoke):
    group,private,query,_,active,config,_,media=fixture(tmp_path)
    asset=media.stickers.import_image(png(),'开心');config['group_send_stickers']=True
    async def answer(*args,**kwargs):
        obj={key:None for key in kwargs['response_schema']['required']}
        obj.update(action=None,say='はい',translation='好',sticker={'kind':'library','value':asset['id']})
        return json.dumps(obj)
    query.side_effect=answer
    # Routes construct a fresh channel before receiving any turns, exactly like production.
    file=tmp_path/'config.json';file.write_text(json.dumps(config))
    monkeypatch.setattr('server.qq_groups.group_reference',AsyncMock(return_value='Public lore'))
    app=FastAPI();register_qq_routes(app,ready=lambda:True,active=lambda:active,persona=lambda r:'',config_path=file,channel=private)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1',headers={'Authorization':'Bearer '+config['token']}) as c:
            result=await c.post('/qq/group/reply',json=event());assert result.status_code==200
            if revoke=='setting':config['group_send_stickers']=False;file.write_text(json.dumps(config))
            if revoke=='favorite':media.stickers.update(asset['id'],favorite=False)
            receipt=await c.post('/qq/group/delivery',json={'id':result.json()['id'],'state':'sending'})
            assert receipt.status_code==200 and receipt.json()['changed']
            assert bool(receipt.json()['sticker'])==(revoke=='none')
            assert receipt.json()['quote_message_id']=='100'
    asyncio.run(run())
