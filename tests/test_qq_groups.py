import asyncio
from contextlib import closing
import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest

from test_qq_channel import fixture, console_fixture, message, BOT, PEER
from server.qq_groups import QQGroupChannel, QQGroupStore, group_settings, incoming_group, save_group_settings

GROUP, OTHER = '222222222', '333333333'


def setup(tmp_path):
    private, store, query, secret, active, config = fixture(tmp_path)
    config.update(group_enabled=True, allowed_groups=[GROUP, OTHER], group_reply_interval_seconds=0)
    public = AsyncMock(return_value='Public character lore')
    group = QQGroupChannel(private, reference=public, config=lambda: config)
    return group, private, query, secret, active, config, public


def event(mid='100', **change):
    return {**message(mid), 'group_id': GROUP, 'mentioned': True, **change}


def sent(group, result, receipt='200'):
    assert group.store.delivery(result['id'], 'sending')
    assert group.store.delivery(result['id'], 'sent', receipt)


def group_response(raw, response_schema):
    # Optional capability fields are required to be present, even when unused.
    value = dict.fromkeys(response_schema['required']) | json.loads(raw)
    return json.dumps(value, ensure_ascii=False)


def complete_group_response(query):
    def respond(_messages, *, response_schema, **_options):
        return group_response(query.return_value, response_schema)
    query.side_effect = respond


def setup_group_responses(tmp_path):
    result = setup(tmp_path)
    complete_group_response(result[2])
    return result


@pytest.mark.parametrize('change,error', [
    ({'mentioned':False}, PermissionError), ({'mentioned':1}, PermissionError),
    ({'group_id':'444444444'}, PermissionError), ({'user_id':BOT}, PermissionError),
    ({'text':None},ValueError), ({'text':'x'*2001},ValueError), ({'timestamp':1},ValueError),
    ({'timestamp':True},ValueError), ({'message_id':'0'},ValueError), ({'image_url':'https://example.com'},ValueError),
    ({'character_id':'kurisu'},ValueError), ({'reply_to':'file'},ValueError),
])
def test_group_admission(change,error,tmp_path):
    group, _, query, _, _, config, _ = setup(tmp_path)
    with pytest.raises(error): asyncio.run(group.reply(event(**change),config))
    query.assert_not_awaited()
    assert group.store.overview()['counts']=={}


@pytest.mark.parametrize('body',['',' \n','\u3000'])
def test_native_mention_without_body_acknowledges_without_inventing_user_text(tmp_path,body):
    group,private,query,_,_,config,_=setup(tmp_path)
    private.media.visual=AsyncMock()
    result=asyncio.run(group.reply(event(text=body),config))
    assert result['state']=='generated' and result['reply']
    turn=group.store.turn(result['id'])
    assert turn['text']=='' and turn['image_key']==''
    prompt=query.call_args.args[0]
    assert '[仅 @ 当前角色，没有附带正文或图片]' in prompt[-1]['content']
    private.media.visual.assert_not_awaited()
    assert asyncio.run(group.reply(event(text=body),config))['duplicate']
    assert query.await_count==1


def test_group_messages_that_will_get_a_reply_interrupt_idle_work(tmp_path):
    group, private, model, _, _, config, _ = setup(tmp_path)

    def answer(_messages, *, response_schema, **_):
        return json.dumps(dict.fromkeys(response_schema['required']) | {
            'say': '嗯，我在。', 'translation': '嗯，我在。', 'message_breaks': [],
        })

    model.side_effect = answer

    async def run():
        first = await group.reply(event('100'), config)
        sent(group, first)
        config['group_reply_interval_seconds'] = 30
        async with private.lock.idle_opportunity() as interrupted:
            suppressed = await group.reply(event('101'), config)
            assert suppressed['state'] == 'cooldown' and not interrupted.is_set()
            config['group_reply_interval_seconds'] = 0
            accepted = await group.reply(event('102'), config)
            assert accepted['state'] == 'generated' and interrupted.is_set()

    asyncio.run(run())


def test_default_off_and_group_config_preserves_private_settings(tmp_path):
    _, _, _, _, config, file, _ = console_fixture(tmp_path)
    defaults=group_settings(config)
    assert defaults['group_enabled'] is False and defaults['allowed_groups']==[]
    with pytest.raises(PermissionError): incoming_group(event(),config,time.time())
    new=save_group_settings(file,{**defaults,'group_enabled':True,'allowed_groups':[GROUP]})
    current=json.loads(file.read_text())
    assert all(current[k]==v for k,v in config.items())
    assert new['group_enabled'] and new['group_context_turns']==4
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error: save_group_settings(file,defaults)
    assert error.value.status_code==409


@pytest.mark.parametrize('change', [
    {'group_enabled':True}, {'group_enabled':1}, {'allowed_groups':[GROUP,GROUP]},
    {'group_context_turns':True}, {'group_context_turns':9}, {'group_reply_interval_seconds':301},
    {'group_quote_replies':0}, {'allowed_groups':['../12345']},
])
def test_invalid_group_settings(change):
    with pytest.raises(ValueError): group_settings(change)


def test_group_context_public_only_and_group_role_quote_isolation(tmp_path):
    group, private, query, secret, active, config, public = setup(tmp_path)
    # A real private turn in the same SQLite database must never reach the group prompt.
    asyncio.run(private.reply(message('100','PRIVATE_SECRET'),config))
    secret.reset_mock()

    def reply_for_current_schema(_messages, *, response_schema, **_):
        reply = dict.fromkeys(response_schema['required'])
        reply.update(action=None, say='こんにちは。', translation='你好。')
        if 'respond' in reply:
            reply['respond'] = True
        return json.dumps(reply, ensure_ascii=False)

    query.side_effect = reply_for_current_schema
    first=asyncio.run(group.reply(event(text='GROUP_PUBLIC'),config))
    assert group.store.delivery(first['id'], 'sending')
    assert group.store.delivery(first['id'], 'sent', '200', message_ids=['201'])
    second=asyncio.run(group.reply(event('101',user_id='555555555',reply_to='201'),config))
    assert [row['id'] for row in group.store.context_turns(group.store.turn(second['id']), 2, quote_id='201')] == [first['id']]
    prompt=query.call_args.args[0]
    assert len(prompt)==4 and PEER in prompt[1]['content'] and '555555555' in prompt[-1]['content']
    assert '角色: 你好。' in prompt[-1]['content']
    assert 'PRIVATE_SECRET' not in json.dumps(prompt) and 'test nickname' not in json.dumps(prompt)
    assert 'Public character lore' in prompt[0]['content']
    secret.assert_not_awaited(); assert public.await_count==2
    asyncio.run(group.reply(event('102',group_id=OTHER,reply_to='201'),config))
    assert len(query.call_args.args[0])==2 and '引用内容不可用' in query.call_args.args[0][-1]['content']
    active['character_id']='lou-red-codevein2'
    asyncio.run(group.reply(event('103',reply_to='201'),config))
    assert len(query.call_args.args[0])==2 and '引用内容不可用' in query.call_args.args[0][-1]['content']
    assert len(group.store.browse(BOT,GROUP,'lou-codevein2')['turns'])==2


def test_dedup_conflict_and_failed_output_never_retry(tmp_path):
    group, _, query, _, _, config, _=setup(tmp_path)
    complete_group_response(query)
    result=asyncio.run(group.reply(event(),config))
    assert asyncio.run(group.reply(event(),config))['duplicate']
    assert query.await_count==1
    with pytest.raises(ValueError): asyncio.run(group.reply(event(text='changed'),config))
    query.return_value='{"action":{"send":"elsewhere"},"say":"x","translation":"x"}'
    with pytest.raises(ValueError): asyncio.run(group.reply(event('101'),config))
    assert asyncio.run(group.reply(event('101'),config))['state']=='failed'
    assert query.await_count==2
    assert group.store.delivery(result['id'],'sending')
    QQGroupStore(group.store.path)
    assert group.store.turn(result['id'])['state']=='uncertain'
    assert not group.store.delivery(result['id'],'sending')


def test_group_cooldown_persists_for_all_members_but_not_other_group(tmp_path):
    group, _, query, _, _, config, _=setup(tmp_path)
    complete_group_response(query)
    config['group_reply_interval_seconds']=15
    first=asyncio.run(group.reply(event(),config)); sent(group,first)
    assert asyncio.run(group.reply(event('101',user_id='555555555'),config))['state']=='cooldown'
    group.store=QQGroupStore(group.store.path)
    assert asyncio.run(group.reply(event('102'),config))['state']=='cooldown'
    assert asyncio.run(group.reply(event('103',group_id=OTHER),config))['state']=='generated'
    assert query.await_count==2


def test_group_quiet_hours_and_reread_before_model(tmp_path):
    group, _, query, _, _, config, _=setup(tmp_path)
    config.update(quiet_enabled=True,quiet_start='00:00',quiet_end='23:59')
    group.private.clock=lambda:time.mktime(time.strptime('2026-10-23 12:00:00','%Y-%m-%d %H:%M:%S'))
    assert asyncio.run(group.reply(event(timestamp=int(group.private.clock())),config))['state']=='quiet'
    config['quiet_enabled']=False
    group.config=lambda:{**config,'group_enabled':False}
    with pytest.raises(PermissionError): asyncio.run(group.reply(event(timestamp=int(group.private.clock())),config))
    query.assert_not_awaited()


def test_group_http_authority_settings_and_revoked_send(tmp_path,monkeypatch):
    monkeypatch.setattr('server.qq_groups.group_reference',AsyncMock(return_value='Public only'))
    app, _, query, active, config, file, _=console_fixture(tmp_path)
    complete_group_response(query)
    config.update(enabled=False,group_enabled=True,allowed_groups=[GROUP],group_reply_interval_seconds=0)
    file.write_text(json.dumps(config))
    admin={'Authorization':'Bearer '+config['console_token']}; gateway={'Authorization':'Bearer '+config['token']}
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as c:
            assert (await c.get('/qq/group/console',headers=gateway)).status_code==401
            assert (await c.get('/qq/group/console',headers={**admin,'Origin':'http://evil.test'})).status_code==403
            overview=await c.get('/qq/group/console',headers=admin)
            assert overview.status_code==200 and overview.json()['settings']['group_enabled']
            assert (await c.post('/qq/group/reply',json=event(),headers=admin)).status_code==401
            result=await c.post('/qq/group/reply',json=event(),headers=gateway)
            assert result.status_code==200
            uid=result.json()['id']
            for bad in ({'id':[],'state':'sending'},{'id':uid},{'id':uid,'state':{}}):
                assert (await c.post('/qq/group/delivery',json=bad,headers=gateway)).status_code==400
            active['character_id']='lou-red-codevein2'
            assert not (await c.post('/qq/group/delivery',json={'id':uid,'state':'sending'},headers=gateway)).json()['changed']
            active['character_id']='lou-codevein2'
            config['group_enabled']=False; file.write_text(json.dumps(config))
            assert not (await c.post('/qq/group/delivery',json={'id':uid,'state':'sending'},headers=gateway)).json()['changed']
            config['group_enabled']=True; file.write_text(json.dumps(config))
            claim=await c.post('/qq/group/delivery',json={'id':uid,'state':'sending'},headers=gateway)
            assert claim.json()['changed'] and claim.json()['quote_message_id']=='100'
            config['group_enabled']=False; file.write_text(json.dumps(config))
            receipt=await c.post('/qq/group/delivery',json={'id':uid,'state':'sent','message_id':'200'},headers=gateway)
            assert receipt.json()['changed']
            history=await c.get('/qq/group/history',params={'bot_id':BOT,'group_id':GROUP,'character_id':active['character_id']},headers=admin)
            assert history.json()['turns'][0]['state']=='sent'
            assert (await c.post('/qq/group/reply',json=event('102'),headers=gateway)).status_code==403
    asyncio.run(run()); assert query.await_count==1


def test_group_tier_one_can_follow_a_confirmed_quote_without_a_second_mention(tmp_path,monkeypatch):
    monkeypatch.setattr('server.qq_groups.group_reference',AsyncMock(return_value='Public only'))
    app, _, query, _, config, file, _=console_fixture(tmp_path)
    config.update(group_enabled=True,allowed_groups=[GROUP,OTHER],group_reply_interval_seconds=0,group_response_tier=1)
    file.write_text(json.dumps(config))
    gateway={'Authorization':'Bearer '+config['token']}
    question='你刚才说的新打法，是先看肩膀吗？'
    lead='这个新打法我试过几次。'
    answer='原来你看的其实是收势。'

    def generate(messages,*,response_schema,**_options):
        body=dict.fromkeys(response_schema['required'])
        text=answer if query.await_count>1 else lead+'\n'+question
        body.update(say=text,translation=text)
        if 'respond' in body:
            body['respond']=True
            assert 'confirmed message you actually sent' in messages[0]['content']
            content='\n'.join(item['content'] for item in messages)
            assert '角色: '+question in content
            assert '[被引用气泡同轮的其余内容，仅作背景]\n["'+lead+'"]' in content
        return json.dumps(body,ensure_ascii=False)

    query.side_effect=generate

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',2)),base_url='http://127.0.0.1') as c:
            async def reply(value):
                response=await c.post('/qq/group/reply',json=value,headers=gateway)
                assert response.status_code==200
                return response.json()

            async def deliver(uid,state,**details):
                return (await c.post('/qq/group/delivery',json={'id':uid,'state':state,**details},headers=gateway)).json()

            first=await reply(event())
            assert first['reply']==lead+'\n'+question
            assert (await reply(event('101',text='你说的是收势。',mentioned=False,reply_to='205')))['state']=='ignored'
            assert (await deliver(first['id'],'sending'))['changed']
            assert (await deliver(first['id'],'sent',message_id='200',message_ids=['205'],message_parts=[lead,question]))['changed']
            for mid, room, quote in (('102',OTHER,'205'),('103',GROUP,'100'),('104',GROUP,'9999')):
                assert (await reply(event(mid,group_id=room,text='你说的是收势。',mentioned=False,reply_to=quote)))['state']=='ignored'
            continued=await reply(event('105',user_id='555555555',text='我看的是收势。',mentioned=False,reply_to='205'))
            assert continued['state']=='generated' and continued['reply']==answer
            assert (await deliver(continued['id'],'sending'))['quote_message_id']=='105'
            assert (await deliver(continued['id'],'sent',message_id='201'))['changed']
    asyncio.run(run())
    assert query.await_count==2


def test_group_proactive_quote_is_valid_only_with_a_same_group_receipt(tmp_path):
    from server.qq_proactive import QQProactive

    group, private, query, _, active, config, _=setup(tmp_path)
    QQProactive(group)
    question='那段配乐开头，你们更喜欢鼓还是弦乐？'
    now=private.clock()
    with closing(group.store.connect()) as db, db:
        db.execute('''INSERT INTO qq_proactive_runs (id,bot_id,group_id,character_id,started_at,state,
            original,reply,last_activity,profile_revision,settings_revision,receipt)
            VALUES (?,?,?,?,?,'sent',?,?,?,0,0,?)''', ('e'*32,BOT,GROUP,active['character_id'],now,question,question,now,'207'))

    def generate(messages,*,response_schema,**_options):
        assert question in '\n'.join(item['content'] for item in messages)
        body=dict.fromkeys(response_schema['required'])
        body.update(respond=True,say='鼓的节拍确实很醒目。',translation='鼓的节拍确实很醒目。')
        return json.dumps(body,ensure_ascii=False)

    query.side_effect=generate
    assert asyncio.run(group.reply(event('101',group_id=OTHER,mentioned=False,reply_to='207'),config))['state']=='ignored'
    accepted=asyncio.run(group.reply(event('102',text='我喜欢鼓。',mentioned=False,reply_to='207'),config))
    assert accepted['state']=='generated' and query.await_count==1
    row=group.store.turn(accepted['id'])
    assert row['trigger_reason']=='role_reply' and not row['mentioned'] and row['observation_started_at']==0


def test_group_pagination_and_other_group_does_not_leak(tmp_path):
    group, _, _, _, _, config, _=setup(tmp_path)
    for n in range(52):
        group.store.claim(incoming_group(event(str(n+1)),config,time.time()),'lou-codevein2',time.time())
    first=group.store.browse(BOT,GROUP,'lou-codevein2')
    second=group.store.browse(BOT,GROUP,'lou-codevein2',first['next'])
    assert len(first['turns'])==50 and len(second['turns'])==2 and second['next'] is None
    assert {t['id'] for t in first['turns']}.isdisjoint(t['id'] for t in second['turns'])
    assert group.store.browse(BOT,OTHER,'lou-codevein2')['turns']==[]
