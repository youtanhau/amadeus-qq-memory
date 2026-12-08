import asyncio
from contextlib import closing
import json
from unittest.mock import AsyncMock

from fastapi import FastAPI
import httpx
import pytest

from test_qq_channel import message
from test_qq_auto_web import plan, reply
from test_qq_interaction import answer, sent
from test_qq_peer_proactive import BOT, ROLE, SCOPE, enable, run
from test_qq_reading import ARTICLE, VIDEO, page
from test_qq_reading_shares import reading, share_ready, delivered


DAY = 86400
TOPIC = '空庭物语'
MILESTONE = '公布发售日'
REQUEST = '这个游戏公布发售日了告诉我'
EVIDENCE = '开发组今天宣布《空庭物语》将于12月16日发售。'


def setup(tmp_path, **earlier):
    private,store,model,_,config,_=share_ready(tmp_path)
    reading(private,title=TOPIC,**earlier)
    delivered(private,run(private,config),config)
    config.update(web_search=True,auto_web=True)
    now=[private.clock()]
    private.clock=lambda:now[0]
    return private,store,model,config,now


def chat(private,model,config,proposal,*,mid='101',text=REQUEST,quote='2000'):
    model.return_value=answer(reading_watch_request=proposal)
    return asyncio.run(private.reply({**message(mid,text),'timestamp':int(private.clock()),'reply_to':quote},config))


def start(private,model,config,**options):
    return chat(private,model,config,{'action':'start','quote':REQUEST,'topic':TOPIC,'milestone':MILESTONE},**options)


def watches(private):
    with closing(private.store.connect()) as db:
        return [dict(row) for row in db.execute('SELECT * FROM qq_reading_watches ORDER BY rowid')]


def offer(published, *, url=ARTICLE+'-update'):
    return {'state':'ready','sources':[{'url':url,'title':TOPIC}],
            'text':f'Title: {TOPIC}\nURL: {url}\nPublished: {published}\n{EVIDENCE}'}


def mock_update(private,model,*,url=ARTICLE+'-update',published=None,proof=EVIDENCE,text=EVIDENCE,**page_info):
    from server.qq_reading import reading_day
    private.web.lookup=AsyncMock(return_value=offer(published or reading_day(private.clock()),url=url))
    private.reading.reader.read=AsyncMock(return_value=page(url=url,text=text,**page_info))
    model.return_value=reply(respond=True,source=1,quote=proof,translation='《空庭物语》定在12月16日发售啦。')
    return url


def test_watch_claim_returns_to_pending_if_the_gateway_has_not_sent_it(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    sent(store,start(private,model,config))
    now[0]+=DAY
    mock_update(private,model)
    draft=run(private,config)
    assert draft['state']=='generated'
    service=private.peer_proactive
    assert service.delivery(draft['id'],'sending',config)
    assert service.delivery(draft['id'],'not_attempted',config)
    assert not service.delivery(draft['id'],'sent',config,'3000')
    watch,=watches(private)
    assert watch['state']=='pending' and watch['last_result']=='interrupted' and not watch['receipt']


def test_quoted_share_creates_a_watch_and_notifies_once_after_a_verified_change(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    ack=start(private,model,config)
    assert TOPIC in ack['reply']
    watch,=watches(private)
    assert watch['origin']==ARTICLE and watch['topic']==TOPIC and watch['milestone']==MILESTONE
    now[0]+=DAY
    url=mock_update(private,model)
    assert run(private,config)['state']=='idle'
    private.web.lookup.assert_not_awaited()
    sent(store,ack)

    result=run(private,config)

    assert result['state']=='generated' and result['reply'].endswith(url)
    assert '12月16日' in result['reply'] and '来源' not in result['reply']
    assert TOPIC+' '+MILESTONE in private.web.lookup.call_args.args[0]
    private.reading.reader.read.assert_awaited_once_with(url)
    assert private.peer_proactive.delivery(result['id'],'sending',config)
    assert private.peer_proactive.delivery(result['id'],'sent',config,'3000')
    assert not private.peer_proactive.delivery(result['id'],'sending',config)
    assert store.quote(dict(zip(('bot_id','user_id','character_id'),SCOPE),reply_to='3000'))['text']==result['reply']
    assert not store.quote({'bot_id':BOT,'user_id':'222222222','character_id':ROLE,'reply_to':'3000'})
    assert private.peer_proactive.view(SCOPE,config)['used_today']==1
    progress,=private.peer_proactive.view(SCOPE,config)['reading_watches']
    assert progress['sent_at']==now[0] and progress['receipt']=='3000' and progress['source_url']==url
    assert watches(private)[0]['state']=='sent' and run(private,config)['state']!='generated'
    private.web.lookup.assert_awaited_once()
    question='今天还能主动找我几次？'
    model.return_value=answer(peer_proactive_request={'operation':'status','quote':question,'topic':'remaining'})
    remaining=asyncio.run(private.reply({**message('102',question),'timestamp':int(now[0])},config))
    assert remaining['state']=='generated' and '还剩两次' in remaining['reply']
    assert private.peer_proactive.view(SCOPE,config)['used_today']==1
    private.web.lookup.assert_awaited_once()


@pytest.mark.parametrize('case',['old','same_day_without_time','original','no_body','unsupported_quote'])
def test_old_repeated_or_unsubstantiated_material_stays_silent(tmp_path,case):
    from server.qq_reading import reading_day
    private,store,model,config,now=setup(tmp_path)
    sent(store,start(private,model,config))
    original_day=reading_day(now[0])
    now[0]+=DAY
    mock_update(private,model,
                url=ARTICLE if case=='original' else ARTICLE+'-update',
                published={'old':reading_day(now[0]-2*DAY),'same_day_without_time':original_day}.get(case),
                proof='不存在的证据，模型不能自己发明。' if case=='unsupported_quote' else EVIDENCE)
    if case=='no_body':
        private.reading.reader.read.return_value=page(url=ARTICLE+'-update',state='unavailable',text='')
    model.reset_mock()

    assert run(private,config)['state']=='watch_waiting'

    row,=watches(private)
    assert row['state']=='pending' and row['checks']==1 and not row['receipt']
    progress,=private.peer_proactive.view(SCOPE,config)['reading_watches']
    assert progress['state']=='waiting_schedule' or progress['state']=='daily_budget'
    assert progress['last_checked_at']==now[0] and progress['remaining']==3
    assert progress['last_result']=={'no_body':'unreadable','unsupported_quote':'draft_failed'}.get(case,'no_new')
    if case in ('old','same_day_without_time','original'):
        private.reading.reader.read.assert_not_awaited()
    assert model.await_count==(1 if case=='unsupported_quote' else 0)


@pytest.mark.parametrize('include_new_part',[False,True])
def test_watch_does_not_treat_redirect_to_the_original_video_as_new(tmp_path,include_new_part):
    from server.qq_reading import reading_day
    legacy=VIDEO.replace('www.', '')+'/?p=0001'
    private,store,model,config,now=setup(tmp_path,url=legacy,kind='metadata')
    sent(store,start(private,model,config))
    now[0]+=DAY
    news=VIDEO+'?p=2'
    mock_update(private,model,url=news)
    short='https://b23.tv/samevideo'
    result=offer(reading_day(now[0]),url=short)
    if include_new_part:
        update=offer(reading_day(now[0]),url=news)
        result['sources']+=update['sources']
        result['text']+='\n'+update['text']
    private.web.lookup.return_value=result
    private.reading.reader.read.side_effect=[page(url=VIDEO,text=EVIDENCE),page(url=news,text=EVIDENCE)]
    model.reset_mock()

    draft=run(private,config)
    if include_new_part:
        assert draft['state']=='generated' and draft['reply'].endswith(news)
        model.assert_awaited_once()
    else:
        assert draft['state']=='watch_waiting' and watches(private)[0]['last_result']=='no_new'
        model.assert_not_awaited()


def test_natural_cancel_revokes_generated_but_unsent_notification(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    sent(store,start(private,model,config))
    now[0]+=DAY
    mock_update(private,model)
    pending=run(private,config)
    assert pending['state']=='generated'
    text='发售日这件事不用跟了'
    stopped=chat(private,model,config,{'action':'stop','id':pending['id'],'quote':text},
                 mid='102',text=text,quote='')
    assert '放下' in stopped['reply']
    assert not private.peer_proactive.delivery(pending['id'],'sending',config)
    assert watches(private)[0]['state']=='cancelled'


def test_temporary_contact_pause_discards_queued_notice_without_stopping_watch(tmp_path):
    from datetime import datetime
    from server.qq_peer_proactive import TZ
    private,store,model,config,now=setup(tmp_path)
    sent(store,start(private,model,config))
    now[0]+=DAY
    mock_update(private,model)
    pending=run(private,config)
    assert pending['state']=='generated'

    text='先别主动找我，等到今天下午四点半再说'
    until=datetime.fromtimestamp(now[0]+1800,TZ).strftime('%Y-%m-%d %H:%M')
    model.return_value=answer(peer_proactive_request={'operation':'stop','quote':text,'until':until})
    paused=asyncio.run(private.reply({**message('102',text),'timestamp':int(now[0])},config))
    assert paused['state']=='generated'
    progress,=private.peer_proactive.view(SCOPE,config)['reading_watches']
    assert progress['state']=='temporarily_paused'
    assert watches(private)[0]['state']=='pending'
    now[0]+=1800
    assert not private.peer_proactive.delivery(pending['id'],'sending',config)
    assert watches(private)[0]['state']=='pending'


def test_followup_does_not_turn_an_unrelated_subject_into_a_watch(tmp_path):
    private,store,model,config,_=setup(tmp_path)
    ack=start(private,model,config,quote='9999')
    assert ack['reply']=='你想让我留意哪件事？' and watches(private)==[]
    enable(private,share_reading=True)
    cfg=private.peer_proactive.settings(SCOPE)
    private.peer_proactive.configure(SCOPE,cfg.pop('revision'),**(cfg|{'enabled':False}))
    next_ack=start(private,model,config,mid='102')
    assert '主动私聊' in next_ack['reply'] and watches(private)==[]


def test_a_named_subject_deduplicates_and_four_silent_checks_end_the_watch(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    text=TOPIC+'公布发售日了告诉我'
    proposal={'action':'start','quote':text,'topic':TOPIC,'milestone':MILESTONE}
    sent(store,chat(private,model,config,proposal,text=text,quote=''))
    second=chat(private,model,config,proposal,mid='102',text=text,quote='')
    assert '还在留意' in second['reply']
    sent(store,second)
    private.web.lookup=AsyncMock(return_value={'state':'empty','sources':[],'text':''})
    model.reset_mock()

    for _ in range(4):
        now[0]+=DAY
        assert run(private,config)['state']=='watch_waiting'

    watch,=watches(private)
    assert watch['state']=='expired' and watch['checks']==4
    assert private.web.lookup.await_count==4 and model.await_count==0


def test_console_preview_stays_out_of_qq_and_stop_uses_the_selected_scope(tmp_path):
    from server.qq_channel import register_qq_routes
    private,store,model,config,now=setup(tmp_path)
    sent(store,start(private,model,config))
    config_path=tmp_path/'watch-config.json'
    config_path.write_text(json.dumps(config | {'onebot_token':'c'*64}),encoding='utf-8')
    app=FastAPI()
    register_qq_routes(app,ready=lambda:True,active=private.active,persona=private.persona,
                       config_path=config_path,channel=private)
    initial,=watches(private)
    now[0]+=60
    from datetime import datetime, timezone
    publication=datetime.fromtimestamp(now[0]-30,timezone.utc).isoformat()
    url=mock_update(private,model,published=publication)
    bot,peer,role=SCOPE
    scope={'bot_id':bot,'user_id':peer,'character_id':role}

    async def check():
        headers={'Authorization':'Bearer '+config['console_token']}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),
                                     base_url='http://127.0.0.1',headers=headers) as client:
            route='/qq/peer-proactive'
            data=(await client.get(route,params={'bot_id':bot,'user_id':peer})).json()
            item,=data['reading_watches']
            assert data['reading_watch_progress'] and item['previewable'] and item['state']=='waiting_idle'
            preview={**scope,'operation':'watch_preview','id':initial['id']}
            assert (await client.post(route,json=preview,headers={'Authorization':'Bearer '+config['token']})).status_code==401
            assert (await client.post(route,json={**preview,'user_id':'222222222'})).status_code==409
            assert (await client.post(route,json={**preview,'character_id':'kurisu'})).status_code==409
            private.web.lookup.assert_not_awaited()

            response=await client.post(route,json=preview)

            assert response.status_code==200
            result=response.json()
            assert result['state']=='found' and result['source_url']==url and '12月16日' in result['draft']
            assert result['sources'][0]['state']=='readable'
            assert watches(private)==[initial]
            assert private.peer_proactive.view(SCOPE,config)['used_today']==1
            assert not private.peer_proactive.delivery(initial['id'],'sending',config)
            stop={**preview,'operation':'watch_stop'}
            assert (await client.post(route,json={**stop,'user_id':'222222222'})).status_code==409
            cancelled=await client.post(route,json=stop)
            assert cancelled.status_code==200 and cancelled.json()['reading_watches'][0]['state']=='cancelled'
            assert (await client.post(route,json=preview)).status_code==409
    asyncio.run(check())


def test_preview_discards_candidates_if_watch_stops_during_lookup(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    sent(store,start(private,model,config))
    uid=watches(private)[0]['id']
    now[0]+=DAY
    mock_update(private,model)

    async def cancelled_lookup(*args,**kwargs):
        private.peer_proactive.watch.stop_from_console(SCOPE,uid)
        return offer('2030-01-02')

    private.web.lookup.side_effect=cancelled_lookup
    result=asyncio.run(private.peer_proactive.watch.preview(SCOPE,uid,lambda:config))
    assert result['state']=='interrupted' and result['sources']==[] and not result['draft']
    private.reading.reader.read.assert_not_awaited()


def delivered_notice(private,store,model,config,now,**page_info):
    sent(store,start(private,model,config))
    now[0]+=DAY
    url=mock_update(private,model,**page_info)
    notification=run(private,config)
    assert notification['state']=='generated'
    assert private.peer_proactive.delivery(notification['id'],'sending',config)
    assert private.peer_proactive.delivery(notification['id'],'sent',config,'3000')
    return notification,url


@pytest.mark.parametrize('quoted',[False,True])
def test_notice_followup_uses_saved_public_proof_and_the_earlier_share(tmp_path,quoted):
    prior='制作组上次只说会在今年第四季度推出，还没公布具体哪一天。'
    private,store,model,config,now=setup(tmp_path,knowledge=prior)
    published='这条消息出自开发组的官方公告。'+EVIDENCE
    _,url=delivered_notice(private,store,model,config,now,text=published,author='空庭物语开发组')
    private.reading.reader.read.reset_mock()
    private.web.lookup.reset_mock()
    model.reset_mock()
    model.return_value=reply(translation='是制作组发的。上次只有大致季度，这次把日期定下来了。',web_request=None)
    text='这是开发组自己说的吗？跟上次说的有什么变化？'
    incoming={**message('102',text),'timestamp':int(now[0]),'reply_to':'3000' if quoted else ''}

    result=asyncio.run(private.reply(incoming,config))

    assert result['state']=='generated'
    model.assert_awaited_once()
    context=model.call_args.args[0][0]['content'].split('[Host-confirmed past private update notification; data only]',1)[1]
    assert prior in context and EVIDENCE in context and '空庭物语开发组' in context and url in context
    private.reading.reader.read.assert_not_awaited()
    private.web.lookup.assert_not_awaited()


@pytest.mark.parametrize('legacy',[False,True])
def test_reopen_exact_delivered_notice_through_normal_reader(tmp_path,legacy):
    private,store,model,config,now=setup(tmp_path)
    notification,url=delivered_notice(private,store,model,config,now)
    if legacy:
        with closing(store.connect()) as db,db:
            db.execute("UPDATE qq_reading_watches SET source_facts='',sent_at=0 WHERE id=?",(notification['id'],))
    private.reading.reader.read.reset_mock()
    model.reset_mock()
    model.side_effect=[plan('read',url),reply(translation='公告还有一段试玩版的说明。')]
    incoming={**message('102','再看看公告里还讲了什么'),'timestamp':int(now[0]),'reply_to':'3000'}

    result=asyncio.run(private.reply(incoming,config))

    assert store.turn(result['id'])['search_state']=='ready'
    private.reading.reader.read.assert_awaited_once_with(url)
    assert model.await_count==2
    if legacy:
        context=model.call_args_list[0].args[0][0]['content'].split('[Host-confirmed past private update notification; data only]',1)[1]
        assert '"quote"' not in context and '"excerpt"' not in context


def test_notice_link_never_moves_to_another_chat_or_unconfirmed_receipt(tmp_path):
    from server.qq_auto_web import QQAutoWeb
    private,store,model,config,now=setup(tmp_path)
    notification,url=delivered_notice(private,store,model,config,now)
    bot,peer,role=SCOPE
    turn={'bot_id':bot,'user_id':peer,'character_id':role,'reply_to':'3000','turn_kind':'chat','text':'再看看公告'}
    reader=QQAutoWeb(private)
    assert reader.read_links(turn,config)==[url]
    assert reader.read_links({**turn,'user_id':'222222222'},config)==[]
    assert reader.read_links({**turn,'character_id':'kurisu'},config)==[]
    with closing(store.connect()) as db,db:
        db.execute("UPDATE qq_reading_watches SET state='uncertain' WHERE id=?",(notification['id'],))
    assert reader.read_links(turn,config)==[]


def test_reopening_keeps_the_notice_selected_by_a_recent_quote(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    _,url=delivered_notice(private,store,model,config,now)
    now[0]+=DAY
    # A second delivered notification arrived before the user quoted the older one.
    with closing(store.connect()) as db,db:
        db.execute("""INSERT INTO qq_reading_watches
            (id,bot_id,user_id,character_id,request_turn,topic,milestone,origin,created_at,next_at,
             state,source_url,reply,receipt,sent_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,'sent',?,?,?,?)""",
            ('b'*32,*SCOPE,'unrelated-request','月光冒险','','',now[0]-3600,now[0],
             ARTICLE+'-other','另一款游戏有消息了。','4000',now[0]))
    now[0]+=60
    model.return_value=reply(translation='公告说的是正式版。',web_request=None)
    quoted=asyncio.run(private.reply({**message('102','开发组说的是正式版吗？'),
                                    'timestamp':int(now[0]),'reply_to':'3000'},config))
    sent(store,quoted)
    with closing(store.connect()) as db,db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(now[0],quoted['id']))

    extra='试玩版也会在发售当天开放，支持简体中文。'
    private.reading.reader.read=AsyncMock(return_value=page(url=url,text=EVIDENCE+extra))
    model.reset_mock()
    model.side_effect=[plan('read',url),reply(translation='公告还说试玩版当天开放，有简体中文。')]
    followup=asyncio.run(private.reply({**message('103','再看看公告还讲了什么？'),
                                      'timestamp':int(now[0])},config))

    stored=store.turn(followup['id'])
    assert stored['search_state']=='ready' and '简体中文' in followup['reply']
    private.reading.reader.read.assert_awaited_once_with(url)
    model.assert_awaited()
    assert model.await_count==2
    assert extra in model.call_args.args[0][-1]['content']


def follow(private,model,config,*,end_date='',end_event='发售',mid='101'):
    stop_at=end_date or end_event
    text=f'这游戏帮我跟到{stop_at}吧，延期了也告诉我' if stop_at else '这个游戏以后有新消息也告诉我'
    return chat(private,model,config,{'action':'follow','quote':text,'topic':TOPIC,
        'milestone':'','end_date':end_date,'end_event':end_event},mid=mid,text=text)


def ongoing_update(private,model,*,url,text,key,ends=False,translation=None):
    mock_update(private,model,url=url,text=text,proof=text)
    model.return_value=reply(respond=True,source=1,quote=text,development_key=key,
                             end_reached=ends,translation=translation or text)


def confirm(private,result,config,receipt):
    assert result['state']=='generated'
    assert private.peer_proactive.delivery(result['id'],'sending',config)
    assert private.peer_proactive.delivery(result['id'],'sent',config,receipt)


def test_ongoing_watch_reports_changes_only_and_finishes_at_the_confirmed_event(tmp_path):
    private,store,model,config,now=setup(tmp_path)
    ack=follow(private,model,config)
    assert '跟到发售' in ack['reply']
    sent(store,ack)
    first_url=ARTICLE+'-first'
    now[0]+=DAY
    ongoing_update(private,model,url=first_url,text=EVIDENCE,key='release-date:2026-12-16')
    first=run(private,config)
    confirm(private,first,config,'3100')
    assert not private.peer_proactive.delivery(first['id'],'sent',config,'3100')
    old,continuation=watches(private)
    assert old['state']=='sent' and continuation['state']=='pending'
    assert continuation['series_root']==old['id'] and continuation['request_turn'] is None
    assert continuation['next_at']==now[0]+DAY and continuation['origin_receipt']=='3100'
    active,history=private.peer_proactive.view(SCOPE,config)['reading_watches']
    assert active['ongoing'] and active['end_event']=='发售' and active['remaining'] is None
    assert history['state']=='sent'

    now[0]+=DAY
    ongoing_update(private,model,url=ARTICLE+'-repost',
        text='游戏新闻转载：这款游戏的正式发售日期已确定在12月16日。',key='release-date:2026-12-16')
    assert run(private,config)['state']=='watch_waiting'
    assert [row['state'] for row in watches(private)]==['sent','pending']

    now[0]+=DAY
    delayed='开发组改期公告：《空庭物语》原定12月16日发售，现延期至12月23日。'
    delay_url=ARTICLE+'-delay'
    ongoing_update(private,model,url=delay_url,text=delayed,key='release-date:2026-12-23',
                   translation='上次是12月16日，开发组刚把发售日改到23日。')
    result=run(private,config)
    request=json.loads(model.call_args.args[0][-1]['content'])
    assert request['earlier_reports'][0]['quote']==EVIDENCE
    assert '12月16日' in result['reply'] and '23日' in result['reply']
    confirm(private,result,config,'3101')
    assert len(watches(private))==3

    now[0]+=DAY
    ongoing_update(private,model,url=ARTICLE+'-release',
        text='开发组发布正式公告：《空庭物语》已经正式发售，现在可以游玩。',key='released',ends=True)
    launched=run(private,config)
    confirm(private,launched,config,'3102')
    assert [row['state'] for row in watches(private)]==['sent','sent','sent']
    assert watches(private)[-1]['close_after_send']=='event_reached'
    from server.qq_auto_web import QQAutoWeb
    turn={'bot_id':SCOPE[0],'user_id':SCOPE[1],'character_id':ROLE,'reply_to':'3100','turn_kind':'chat','text':'再看看最初的公告'}
    assert QQAutoWeb(private).read_links(turn,config)==[first_url]
    assert QQAutoWeb(private).read_links({**turn,'reply_to':'3101'},config)==[delay_url]


def test_ongoing_watch_stops_at_an_explicit_calendar_deadline(tmp_path):
    from server.qq_reading import reading_day
    private,store,model,config,now=setup(tmp_path)
    deadline=reading_day(now[0])
    ack=follow(private,model,config,end_date=deadline,end_event='')
    assert deadline in ack['reply']
    sent(store,ack)
    now[0]+=DAY
    private.web.lookup=AsyncMock()
    run(private,config)
    private.web.lookup.assert_not_awaited()
    assert watches(private)[0]['state']=='expired'


@pytest.mark.parametrize('point',['before_send','while_sending','after_receipt'])
def test_stopping_an_ongoing_watch_across_delivery_ends_the_watch(tmp_path,point):
    private,store,model,config,now=setup(tmp_path)
    sent(store,follow(private,model,config))
    now[0]+=DAY
    ongoing_update(private,model,url=ARTICLE+'-first',text=EVIDENCE,key='release-date:2026-12-16')
    result=run(private,config)
    assert private.peer_proactive.delivery(result['id'],'sending',config)
    if point=='after_receipt':
        assert private.peer_proactive.delivery(result['id'],'sent',config,'3100')
        private.peer_proactive.watch.stop_from_console(SCOPE,result['id'])
        delivered,next_check=watches(private)
        assert next_check['state']=='cancelled'
    else:
        text='这游戏不用再跟了'
        stopped=chat(private,model,config,{'action':'stop','id':result['id'],'quote':text},
                     mid='102',text=text,quote='')
        assert '放下' in stopped['reply']
        if point=='before_send':
            assert private.peer_proactive.delivery(result['id'],'not_attempted',config)
        else:
            assert private.peer_proactive.delivery(result['id'],'sent',config,'3100')
        delivered,=watches(private)
        assert delivered['close_after_send']=='stopped'
    if point=='before_send':
        assert delivered['state']=='cancelled' and not delivered['receipt']
    else:
        assert delivered['state']=='sent' and delivered['receipt']=='3100'


def test_restarting_after_uncertain_delivery_continues_without_resending(tmp_path):
    from server.qq_reading_watch import QQReadingWatch
    private,store,model,config,now=setup(tmp_path)
    sent(store,follow(private,model,config,end_event=''))
    now[0]+=DAY
    url=ARTICLE+'-first'
    ongoing_update(private,model,url=url,text=EVIDENCE,key='release-date:2026-12-16')
    result=run(private,config)
    assert private.peer_proactive.delivery(result['id'],'sending',config)
    private.peer_proactive.watch=QQReadingWatch(private)
    private.peer_proactive.watch=QQReadingWatch(private)
    uncertain,continuation=watches(private)
    assert uncertain['state']=='uncertain' and not uncertain['receipt']
    assert continuation['state']=='pending' and continuation['series_root']==uncertain['id']
    now[0]+=DAY
    ongoing_update(private,model,url=url,text=EVIDENCE,key='release-date:2026-12-16')
    assert run(private,config)['state']=='watch_waiting'
    private.reading.reader.read.assert_not_awaited()
