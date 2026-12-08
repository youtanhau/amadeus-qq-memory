"""Public search planning uses only scoped task data. All models/network are fake."""
import asyncio
from contextlib import closing
import json
from unittest.mock import AsyncMock

import pytest
from server.qq_web import QQWeb
from server.qq_channel import QQTurnStore
from server.qq_groups import QQGroupStore
from server.qq_diagnostics import turn_details
from test_qq_auto_web import enabled,plan as intent,reply as old_reply,EVIDENCE
from test_qq_channel import message,BOT,PEER
from test_qq_groups import setup as group_setup,event,OTHER

BILI='https://www.bilibili.com/video/BV1test'
BILI_RESULT='Title: 大肥鱼角色介绍\nURL: '+BILI+'\nContent: A public character introduction.'


def past(service,text='这是大肥鱼，你知道指的是谁吗',mid='90',**changes):
    group=hasattr(service,'private')
    value={**(event(mid,text=text) if group else message(mid,text)), 'reply_to':'',**changes}
    row,_=service.store.claim(value,'lou-codevein2',service.private.clock()) if group else service.store.claim(value,'lou-codevein2')
    if group:service.store.finish(row['id'],'過去の推測','旧回复猜测是小肥鱼')
    else:service.store.generated(row['id'],'過去の推測','旧回复猜测是小肥鱼')
    service.store.delivery(row['id'],'sending');service.store.delivery(row['id'],'sent','900'+mid)
    return row


def output(schema,request=None,text='这次找到了一些资料，不过还不能确定具体指谁。'):
    data={k:None for k in schema['required']}
    data.update(action=None,say='' if request else 'まだ断定できない。',translation='' if request else text)
    if 'respond' in data:data['respond']=True
    if 'memory_updates' in data:data['memory_updates']=[]
    if 'web_request' in data:data['web_request']=request
    return json.dumps(data,ensure_ascii=False)


def action(kind='search',query='大肥鱼 角色介绍',domains=None,url='',context=None,deep=False):
    searching=kind in ('search','search_sources')
    return {'search_action':kind,'query':query if searching else '',
        'domains':(domains or []) if searching else [],'url':url,
        'context_turn':context if searching else None,'thorough':deep}


def scripted(query,actions,*,check=None,final='我找到了一些相关资料，还需要区分是不是同一个角色。',note=None):
    pending=list(actions)
    async def response(messages,*,response_schema,**options):
        if 'search_action' in response_schema['properties']:
            if check:check(messages,response_schema)
            assert pending,'Unexpected extra planning request'
            value=pending.pop(0)
            if callable(value):value=value()
            return json.dumps(value,ensure_ascii=False)
        if 'web_request' in response_schema['properties']:
            return intent('search','PRIVATE_ROLE_HINT_MUST_NOT_REACH_SEARCH')
        data=json.loads(output(response_schema,text=final))
        if 'reading_note' in data:data['reading_note']=note
        return json.dumps(data,ensure_ascii=False)
    query.side_effect=response
    return pending


def trace(service,id):return json.loads(service.store.turn(id)['search_details'])


def test_bilibili_followup_rewrites_query_and_keeps_private_role_hint_out_of_planner(tmp_path):
    p,s,q,_,cfg,search=enabled(tmp_path);past(p)
    search.return_value={'text':BILI_RESULT}
    def check(messages,schema):
        text=json.dumps(messages,ensure_ascii=False)
        assert 'PRIVATE_ROLE_HINT' not in text and '旧回复猜测' not in text
        assert '这是大肥鱼' in text and '你可以多在b站搜搜' in text
        assert 'search_action' in schema['required']
    pending=scripted(q,[action(domains=['bilibili.com'],context=1),action('finish')],check=check)
    result=asyncio.run(p.reply(message(text='你可以多在b站搜搜'),cfg))
    assert not pending and q.await_count==4 and search.await_count==1
    assert search.call_args.args[0]['query']=='大肥鱼 角色介绍 site:bilibili.com'
    assert 'PRIVATE_ROLE_HINT' not in str(search.call_args)
    assert result['reply']=='我找到了一些相关资料，还需要区分是不是同一个角色。'
    row=s.turn(result['id']);details=trace(p,result['id'])
    assert row['search_state']=='ready' and details['queries']==1 and details['steps'][0]['domains']==['bilibili.com']
    assert details['stop_reason']=='finish' and '本次搜索来源' not in row['reply']


def test_bad_results_allow_reformulation_and_normal_budget_stops_after_two_queries(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    search.side_effect=[{'text':''},{'text':EVIDENCE}]
    scripted(q,[action(query='龙娘 身份'),action(query='蓝色龙娘 人设')])
    result=asyncio.run(p.reply(message(text='查查蓝色龙娘的身份'),cfg))
    assert search.await_count==2 and q.await_count==4
    details=trace(p,result['id']);assert details['max_queries']==2 and details['stop_reason']=='budget'
    assert [step['state'] for step in details['steps']]==['empty','ready']
    final=json.dumps(q.call_args.args[0],ensure_ascii=False)
    assert 'Official update' in final and 'No further tool call' in final


def test_explicit_thorough_plan_has_three_query_ceiling_and_deduplicates_sources(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    scripted(q,[action(query='黑暗之魂 源流',deep=True),action(query='黑暗之魂 设定出处'),action(query='黑暗之魂 访谈')])
    result=asyncio.run(p.reply(message(text='多找几种资料核对黑暗之魂设定'),cfg))
    assert search.await_count==3 and q.await_count==5
    details=trace(p,result['id']);assert details['max_queries']==3 and details['queries']==3
    assert len(json.loads(p.store.turn(result['id'])['search_sources']))==1


def test_later_plans_cannot_increase_budget_and_duplicate_query_never_reexecutes(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    scripted(q,[action(query='角色身份'),action(query='角色身份',deep=True)])
    result=asyncio.run(p.reply(message(text='查查角色身份'),cfg))
    assert search.await_count==1 and trace(p,result['id'])['max_queries']==2
    assert trace(p,result['id'])['stop_reason']=='duplicate_query'


def test_search_result_page_is_read_and_public_evidence_is_passed_to_final_reply(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    search.return_value={'text':BILI_RESULT}
    reader=AsyncMock(return_value={'state':'ready','url':BILI,'title':'原始介绍','kind':'article','text':'This public page confirms a fictional character.'})
    p.reading.read=reader
    scripted(q,[action(domains=['bilibili.com']),action('read',url=BILI),action('finish')])
    result=asyncio.run(p.reply(message(text='去B站搜并看看相关介绍'),cfg))
    reader.assert_awaited_once();assert search.await_count==1
    facts=json.loads(q.call_args.args[0][-1]['content'].split('\nGive the final',1)[0].split('\n')[-1])
    assert 'This public page confirms' in facts['pages'][0]['text']
    assert trace(p,result['id'])['reads']==1


@pytest.mark.parametrize('first_page,detail',[
    ({'state':'unavailable','kind':'','text':''},None),
    ({'state':'unavailable','kind':'','text':'','read_reason':'http_error','http_status':412},'网页返回 HTTP 412'),
    ({'state':'ready','kind':'metadata','text':'The video description only.'},'只取得视频页面信息'),
])
def test_search_can_open_another_result_when_first_page_lacks_content(tmp_path,first_page,detail):
    p,_,q,_,cfg,search=enabled(tmp_path)
    alternate='https://www.bilibili.com/read/cv12345'
    extra='https://www.bilibili.com/read/cv23456'
    search.return_value={'text':BILI_RESULT+'\n\nTitle: 创作说明\nURL: '+alternate
        +'\n\nTitle: 第三个结果\nURL: '+extra}
    article={'state':'ready','kind':'article','url':alternate,'title':'创作说明',
        'text':'The creator explains the character design in this article.'}
    p.reading.read=AsyncMock(side_effect=[{**first_page,'url':BILI,'title':'角色介绍'},article])
    planning=[]

    def check(messages,schema):
        facts=json.loads(messages[-1]['content'])
        planning.append((facts['remaining_reads'],schema['properties']['url']['enum']))

    pending=scripted(q,[action(domains=['bilibili.com']),action('read',url=BILI),
        action('read',url=alternate),action('finish')],check=check)
    result=asyncio.run(p.reply(message(text='去B站查查这个角色的创作说明'),cfg))

    assert not pending and search.await_count==1
    assert [call.args[0] for call in p.reading.read.await_args_list]==[BILI,alternate]
    assert planning[1]==(1,['',BILI,alternate,extra])
    assert planning[2]==(1,['',alternate,extra])
    assert planning[3]==(0,[''])
    details=trace(p,result['id'])
    assert details['reads']==details['max_reads']==2
    assert [(step['state'],step['kind_read']) for step in details['steps'][1:]]==[
        (first_page['state'],first_page['kind']),('ready','article')]
    assert details['steps'][1].get('read_detail')==detail
    assert 'read_detail' not in details['steps'][2]
    facts=json.loads(q.call_args.args[0][-1]['content'].split('\nGive the final',1)[0].split('\n')[-1])
    assert facts['pages'][1]['text']==article['text']
    assert facts['details']['steps'][1].get('read_detail')==detail


def test_successful_first_read_keeps_normal_single_page_budget(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    alternate='https://www.bilibili.com/read/cv12345'
    search.return_value={'text':BILI_RESULT+'\n\nTitle: 另一篇介绍\nURL: '+alternate}
    p.reading.read=AsyncMock(return_value={'state':'ready','kind':'article','url':BILI,
        'title':'完整介绍','text':'The creator explains the character design.'})
    planning=[]

    def check(messages,schema):
        planning.append((json.loads(messages[-1]['content'])['remaining_reads'],
                         schema['properties']['url']['enum']))

    pending=scripted(q,[action(domains=['bilibili.com']),action('read',url=BILI),
        action('finish')],check=check)
    result=asyncio.run(p.reply(message(text='去B站搜并看看相关介绍'),cfg))

    assert not pending and planning[-1]==(0,[''])
    p.reading.read.assert_awaited_once()
    details=trace(p,result['id'])
    assert details['reads']==details['max_reads']==1


@pytest.mark.parametrize('carryover',[
    {'domains':['bilibili.com']}, {'context_turn':1},
    {'query':'沿用的公开查询'},
    {'domains':['bilibili.com'],'context_turn':1,'query':'沿用的公开查询'},
])
def test_read_after_two_searches_uses_only_its_url_and_reaches_final_synthesis(tmp_path,carryover):
    p,_,q,_,cfg,search=enabled(tmp_path);past(p)
    search.return_value={'text':BILI_RESULT}
    page={'state':'ready','url':BILI,'title':'角色创作说明','kind':'article',
        'text':'A creator describes this blue fictional character and its recurring jokes.'}
    p.reading.read=AsyncMock(return_value=page)
    request='你继续在b站搜搜看？'
    scripted(q,[action(domains=['bilibili.com'],context=1),
        action(query='蓝色角色 创作说明',domains=['bilibili.com'],context=1),
        action('read',url=BILI)|carryover],final='我更倾向把它看作视频里反复出现的角色：创作说明也在讲它的形象和笑点。')
    result=asyncio.run(p.reply(message(text=request),cfg))
    p.reading.read.assert_awaited_once()
    assert search.await_count==2 and q.await_count==5
    details=trace(p,result['id'])
    assert details['reads']==1 and details['stop_reason']=='budget'
    assert [s['kind'] for s in details['steps']]==['search','search','read']
    assert details['last_plan']=={'search_action':'read'}
    final=q.call_args.args[0]
    facts=json.loads(final[-1]['content'].split('\nGive the final',1)[0].split('\n')[-1])
    assert facts['pages'][0]['text']==page['text'] and request in json.dumps(final,ensure_ascii=False)
    assert result['reply']=='我更倾向把它看作视频里反复出现的角色：创作说明也在讲它的形象和笑点。'
    assert not p.reading.store.view('lou-codevein2')['entries']


def test_unused_read_url_on_search_and_finish_never_authorizes_reading(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path);past(p)
    p.reading.read=AsyncMock()
    scripted(q,[action(context=1)|{'url':'https://127.0.0.1/private'},
        action('finish')|{'domains':['bilibili.com'],'context_turn':1,
                         'query':'旧查询','url':'https://unoffered.example/page'}])
    result=asyncio.run(p.reply(message(text='搜索刚才的话题'),cfg))
    assert search.await_count==1 and trace(p,result['id'])['stop_reason']=='finish'
    p.reading.read.assert_not_awaited()


def test_active_search_still_rejects_a_context_slot_not_offered_to_this_request(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    scripted(q,[action(context=999)])
    result=asyncio.run(p.reply(message(text='搜搜公开角色'),cfg))
    search.assert_not_awaited()
    assert trace(p,result['id'])['stop_reason']=='invalid_search_plan'


@pytest.mark.parametrize('case',['unoffered','private','duplicate','general_disabled'])
def test_page_reading_never_follows_unoffered_private_or_duplicate_urls(tmp_path,case):
    p,_,q,_,cfg,search=enabled(tmp_path);search.return_value={'text':BILI_RESULT}
    reader=AsyncMock(return_value={'state':'ready','url':BILI,'title':'公开介绍','kind':'article','text':'Public content'})
    p.reading.read=reader
    if case=='general_disabled':search.return_value={'text':EVIDENCE}
    url='https://unoffered.example/page' if case=='unoffered' else 'https://127.0.0.1/private' if case=='private' else 'https://example.com/update' if case=='general_disabled' else BILI
    # Search-only carryover is ignored, but never weakens read URL authority.
    steps=[action(),action('read',url=url)|{'domains':['bilibili.com'],'context_turn':999}]
    if case=='duplicate':steps.append(action('read',url=url))
    scripted(q,steps)
    result=asyncio.run(p.reply(message(text='搜一下并阅读相关来源'),cfg))
    assert reader.await_count==(1 if case=='duplicate' else 0)
    assert trace(p,result['id'])['reads']==(1 if case=='duplicate' else 0)


@pytest.mark.parametrize('domains',[['127.0.0.1'],['localhost'],['site:bilibili.com'],['https://bilibili.com/path'],['bilibili.com@evil.example']])
def test_invalid_site_filters_never_reach_provider(tmp_path,domains):
    p,_,q,_,cfg,search=enabled(tmp_path)
    scripted(q,[action(domains=domains)],final='这次没能完成查证，还需要确认搜索范围。')
    result=asyncio.run(p.reply(message(text='搜搜B站'),cfg))
    search.assert_not_awaited();assert p.store.turn(result['id'])['search_state']=='invalid'
    assert trace(p,result['id'])['last_plan']['query'] and trace(p,result['id'])['queries']==0


def test_site_scope_cannot_be_dropped_by_a_later_plan(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path);search.return_value={'text':BILI_RESULT}
    scripted(q,[action(domains=['bilibili.com']),action(query='其他关键词')])
    result=asyncio.run(p.reply(message(text='只在B站多查几次'),cfg))
    assert search.await_count==1 and trace(p,result['id'])['stop_reason']=='search_site_scope_changed'


@pytest.mark.parametrize('states,overall',[
    (('failed','empty'),'empty'),
    (('empty','failed'),'empty'),
    (('failed','failed'),'failed'),
])
def test_empty_and_failed_searches_are_aggregated_without_losing_individual_outcomes(tmp_path,states,overall):
    p,_,q,_,cfg,search=enabled(tmp_path)
    responses={'failed':{'is_error':True},'empty':{'text':''}}
    search.side_effect=[responses[state] for state in states]
    p.reading.store.change('lou-codevein2','memory',enabled=True,revision=0)
    scripted(q,[action(),action(query='其他公开来源')],note='不应写入的猜测')
    result=asyncio.run(p.reply(message(text='帮我核实一下'),cfg))
    assert p.store.turn(result['id'])['search_state']==overall
    assert tuple(s['state'] for s in trace(p,result['id'])['steps'])==states
    facts=json.loads(q.call_args.args[0][-1]['content'].split('\nGive the final',1)[0].split('\n')[-1])
    assert facts['state']==overall and not facts['sources'] and not facts['pages']
    assert tuple(s['state'] for s in facts['details']['steps'])==states
    assert not p.reading.store.view('lou-codevein2')['entries']


def test_unread_page_and_later_search_failure_keep_original_candidates_in_final_evidence(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    search.side_effect=[{'text':BILI_RESULT},{'is_error':True}]
    p.reading.read=AsyncMock(return_value={'state':'unavailable','kind':'','url':BILI,'title':'','text':''})
    scripted(q,[action(domains=['bilibili.com']),action('read',url=BILI),
        action(query='另一份原始介绍',domains=['bilibili.com'])])

    result=asyncio.run(p.reply(message(text='去B站核实一下角色介绍'),cfg))

    assert p.store.turn(result['id'])['search_state']=='ready'
    facts=json.loads(q.call_args.args[0][-1]['content'].split('\nGive the final',1)[0].split('\n')[-1])
    assert facts['sources'][0]['url']==BILI and 'A public character introduction.' in facts['text']
    assert facts['pages'][0]['state']=='unavailable' and not facts['pages'][0]['text']
    assert [(s['kind'],s['state']) for s in facts['details']['steps']]==[
        ('search','ready'),('read','unavailable'),('search','failed')]


@pytest.mark.parametrize('response,expected',[({'text':''},'empty'),({'is_error':True},'failed')])
def test_rejected_followup_plan_preserves_completed_search_outcome(tmp_path,response,expected):
    p,s,q,_,cfg,search=enabled(tmp_path)
    search.return_value=response
    scripted(q,[action(query='公开作品 角色资料'),action(query=' ')])
    result=asyncio.run(p.reply(message(text='帮我核实一下'),cfg))
    assert search.await_count==1 and s.turn(result['id'])['search_state']==expected
    details=trace(p,result['id'])
    assert details['stop_reason']=='invalid_query' and details['queries']==1
    assert details['steps'][0]['state']==expected


@pytest.mark.parametrize('change',['permission','topic','source','role'])
def test_scope_changes_during_planning_cancel_before_search(tmp_path,change):
    p,s,q,active,cfg,search=enabled(tmp_path);row=past(p)
    def changed():
        if change=='permission':cfg['web_search']=False
        if change=='role':active['character_id']='kurisu'
        if change=='topic':
            # The normal API rejects a busy topic reset; emulate a changed
            # stored scope to exercise the downstream revalidation boundary.
            with closing(s.connect()) as db,db:
                db.execute('INSERT INTO qq_topics (bot_id,user_id,character_id,cutoff,started_at,revision) VALUES (?,?,?,?,?,?)',
                    (BOT,PEER,'lou-codevein2',99999,p.clock(),1))
        if change=='source':
            with closing(s.connect()) as db,db:db.execute("UPDATE qq_turns SET text='已更正主题' WHERE id=?",(row['id'],))
        return action(context=1)
    scripted(q,[changed])
    result=asyncio.run(p.reply(message(text='搜刚才那个'),cfg))
    assert not result['reply'] and result['state']=='cancelled' and search.await_count==0


def test_plain_chat_and_disabled_search_do_not_start_public_planner(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    q.side_effect=lambda *_,response_schema,**__:output(response_schema,text='聊点轻松的吧。')
    result=asyncio.run(p.reply(message(text='先别查了'),cfg))
    assert q.await_count==1 and result['reply']=='聊点轻松的吧。'
    cfg['web_search']=False;scripted(q,[],final='搜索现在关着。')
    result=asyncio.run(p.reply(message('101',text='搜索一个公开词'),cfg))
    assert p.store.turn(result['id'])['search_state']=='disabled' and search.await_count==0


def test_group_search_planner_excludes_other_members_and_uses_the_same_limits(tmp_path):
    group,p,q,_,_,cfg,_=group_setup(tmp_path)
    cfg.update(group_auto_web=True,group_web_search=True,group_response_tier=4)
    search=AsyncMock(return_value={'text':EVIDENCE});p.web=QQWeb(search)
    past(group);past(group,'OTHER_MEMBER_PRIVATE_SENTENCE',mid='91',user_id=OTHER)
    def check(messages,_):assert 'OTHER_MEMBER_PRIVATE_SENTENCE' not in json.dumps(messages)
    scripted(q,[action(context=1),action('finish')],check=check)
    result=asyncio.run(group.reply(event(text='搜一下刚才那个'),cfg))
    assert search.await_count==1 and trace(group,result['id'])['queries']==1


def test_group_unclear_followup_asks_before_searching(tmp_path):
    group,p,q,_,_,cfg,_=group_setup(tmp_path)
    cfg.update(group_auto_web=True,group_web_search=True,group_response_tier=4)
    search=AsyncMock(return_value={'text':EVIDENCE});p.web=QQWeb(search)
    scripted(q,[action('clarify')],final='我搜过了。')
    result=asyncio.run(group.reply(event(text='再搜一下那个吧'),cfg))
    assert result['state']=='generated' and '还没开始查' in result['reply']
    assert q.await_count==2 and trace(group,result['id'])['queries']==0
    search.assert_not_awaited()


def test_additive_trace_migration_and_scoped_diagnostics_keep_existing_history(tmp_path):
    p,s,q,_,cfg,_=enabled(tmp_path);old=past(p)
    with closing(s.connect()) as db,db:db.execute('ALTER TABLE qq_turns DROP COLUMN search_details')
    QQTurnStore(s.path);assert s.turn(old['id'])['reply']=='旧回复猜测是小肥鱼' and s.turn(old['id'])['search_details']==''
    scripted(q,[action(),action('finish')])
    result=asyncio.run(p.reply(message(text='查个公开问题'),cfg))
    info=turn_details(p,kind='private',bot_id=BOT,target_id=PEER,character_id='lou-codevein2',id=result['id'])
    assert info['search_steps']['queries']==1 and info['search_steps']['steps'][0]['query']=='大肥鱼 角色介绍'
    assert 'PRIVATE_ROLE_HINT' not in json.dumps(info)


@pytest.mark.parametrize('prior_state',[None,'empty','ready'])
def test_model_planning_timeout_is_recorded_without_retry_or_another_model_call(tmp_path,prior_state):
    p,_,q,_,cfg,search=enabled(tmp_path)
    def timeout():raise TimeoutError('synthetic model timeout')
    search.return_value={'text':EVIDENCE if prior_state=='ready' else ''}
    scripted(q,[action(),timeout] if prior_state else [timeout])
    with pytest.raises(TimeoutError):asyncio.run(p.reply(message(text='查个公开问题'),cfg))
    assert q.await_count==(3 if prior_state else 2) and search.await_count==int(bool(prior_state))
    with closing(p.store.connect()) as db:row=db.execute('SELECT * FROM qq_turns ORDER BY rowid DESC LIMIT 1').fetchone()
    assert row['state']=='failed' and json.loads(row['search_details'])['stop_reason']=='time_limit'
    assert row['search_state']==(prior_state or 'failed')


@pytest.mark.parametrize('interrupted',['read','search'])
def test_network_deadline_with_previous_results_reaches_final_reply(tmp_path,monkeypatch,interrupted):
    from server.qq_search import QQPublicSearch

    p,_,q,_,cfg,search=enabled(tmp_path)
    async def slow_operation(*args,**kwargs):
        await asyncio.Future()

    original_wait=QQPublicSearch.wait
    async def end_budget_on_second_operation(self,awaitable):
        steps=self.result['details']['steps']
        if len(steps)==2 and steps[-1]['state']=='pending':
            self.deadline=0
        return await original_wait(self,awaitable)

    monkeypatch.setattr(QQPublicSearch,'wait',end_budget_on_second_operation)
    if interrupted=='read':
        search.return_value={'text':BILI_RESULT}
        p.reading.read=AsyncMock(side_effect=slow_operation)
        next_action=action('read',url=BILI)
    else:
        async def lookup(*args):
            if search.await_count==2:
                await slow_operation()
            return {'text':BILI_RESULT}
        search.side_effect=lookup
        next_action=action(query='另一份公开资料')
    pending=scripted(q,[action(),next_action],final='我先按搜到的简介说，更多细节还没查清。')

    result=asyncio.run(p.reply(message(text='查查这个角色的公开背景'),cfg))

    assert result['reply']=='我先按搜到的简介说，更多细节还没查清。'
    assert not pending and q.await_count==4 and search.await_count==(1 if interrupted=='read' else 2)
    facts=json.loads(q.call_args.args[0][-1]['content'].split('\nGive the final',1)[0].split('\n')[-1])
    assert facts['state']=='ready' and facts['sources'][0]['url']==BILI
    assert 'A public character introduction.' in facts['text'] and not facts['pages']
    details=trace(p,result['id'])
    assert details['stop_reason']=='time_limit'
    assert [(step['kind'],step['state']) for step in details['steps']]==[('search','ready'),(interrupted,'failed')]
    assert details['steps'][-1]['reason']=='timeout'


def test_read_deadline_does_not_publish_after_reading_permission_changes(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    search.return_value={'text':BILI_RESULT}

    async def read_after_revocation(*args,**kwargs):
        p.reading.store.change('lou-codevein2','links',enabled=False,revision=0)
        raise TimeoutError('synthetic page timeout')

    p.reading.read=AsyncMock(side_effect=read_after_revocation)
    scripted(q,[action(),action('read',url=BILI)])
    result=asyncio.run(p.reply(message(text='查这个角色的公开资料'),cfg))

    assert result['state']=='cancelled' and not result['reply'] and q.await_count==3
    details=trace(p,result['id'])
    assert details['stop_reason']=='scope_changed' and details['steps'][-1]['reason']=='timeout'


def test_revocation_after_real_provider_request_is_audited_but_never_published(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    async def fetched(*_):cfg['web_search']=False;return {'text':EVIDENCE}
    search.side_effect=fetched;scripted(q,[action()])
    result=asyncio.run(p.reply(message(text='查个公开问题'),cfg))
    assert result['state']=='cancelled' and not result['reply'] and search.await_count==1 and q.await_count==2
    details=trace(p,result['id']);assert details['queries']==1 and details['steps'][0]['state']=='ready'
    assert details['stop_reason']=='scope_changed'


def test_site_filter_removes_other_hosts_from_sources_and_snippet_evidence(tmp_path):
    p,_,_,_,_,search=enabled(tmp_path)
    search.return_value={'text':'Title: OUTSIDE_SITE_ONLY\nURL: https://outside.example/page\nContent: WRONG_SITE_SECRET\n\n'+BILI_RESULT}
    result=asyncio.run(p.web.lookup('角色介绍',{'web_search':True},domains=['bilibili.com'],limit=5))
    assert len(result['sources'])==1 and result['sources'][0]['url']==BILI
    assert 'WRONG_SITE_SECRET' not in result['text'] and 'OUTSIDE_SITE_ONLY' not in result['text']


@pytest.mark.parametrize('is_group',[False,True])
def test_bilibili_origin_uses_native_video_and_creator_post_as_distinct_evidence(tmp_path,is_group,monkeypatch):
    if is_group:
        service,private,query,_,_,config,_=group_setup(tmp_path)
        config.update(group_auto_web=True,group_web_search=True,group_response_tier=4)
    else:
        service,_,query,_,config,_=enabled(tmp_path)
        private=service
    domain=['bilibili.com']
    topic='公开角色 形象出处'
    video='https://www.bilibili.com/video/BV1AbCdEf234/'
    post='https://www.bilibili.com/opus/123456789'
    native=AsyncMock(return_value=[{'title':'投稿视频','url':video,'author':'投稿人','description':'视频简介署名'}])
    web=AsyncMock(return_value={'text':f'Title: 发布者动态\nURL: {post}\nContent: 创作者说明预览'})
    monkeypatch.setattr('agent_host.pi_web_tools.search_web',web)
    private.web=QQWeb(bilibili_search=native)
    private.reading.read=AsyncMock(return_value={'state':'ready','url':post,'title':'发布者动态',
        'kind':'article','text':'创作者在动态里介绍了原始设计。'})
    scripted(query,[action(query=topic,domains=domain),action('search_sources',query=topic,domains=domain),
        action('read',url=post),action('finish')],final='这段视频借用了那位作者的设计，作者也发过介绍。')

    text='能去B站看看这个公开角色的形象出处吗'
    result=asyncio.run(service.reply(event(text=text) if is_group else message(text=text),config))
    native.assert_awaited_once_with(topic,5)
    web.assert_awaited_once()
    params=web.call_args.args[0]
    assert params['query']==topic+' site:bilibili.com' and 'dynamic posts' in params['objective']
    assert private.reading.read.await_args.args[0]==post
    steps=trace(service,result['id'])['steps']
    assert [step.get('provider') for step in steps]==['bilibili','exa',None]
    assert not any('bilibili_state' in step for step in steps)
    assert steps[1]['purpose']=='original_sources'
    final=str(query.call_args.args[0])
    assert '视频简介署名' in final and '创作者在动态里介绍了原始设计' in final
    assert '本次搜索来源' not in result['reply']


def test_search_memory_retains_all_bounded_sources_and_stays_in_the_original_scope(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path)
    search.side_effect=[{'text':'\n'.join(f'Title: public{i}\nURL: https://example.com/{round}-{i}\nContent: Public evidence' for i in range(5))} for round in range(3)]
    p.reading.store.change('lou-codevein2','memory',enabled=True,revision=0)
    scripted(q,[action(query='公开主题1',deep=True),action(query='公开主题2'),action(query='公开主题3')],note='多个公开来源介绍这一公开主题。')
    asyncio.run(p.reply(message(text='多搜几种公开资料对照'),cfg))
    saved=p.reading.store.view('lou-codevein2')['entries'][0]
    assert len(saved['sources'])==15 and saved['scope']==BOT+':private:'+PEER


def test_http_results_remain_search_evidence_without_becoming_readable_urls(tmp_path):
    p,_,q,_,cfg,search=enabled(tmp_path);search.return_value={'text':'Title: Public HTTP\nURL: http://example.com/page\nContent: Search snippet only.'}
    def check(messages,_):assert not json.loads(messages[-1]['content'])['readable_urls']
    scripted(q,[action(),action('finish')],check=check)
    result=asyncio.run(p.reply(message(text='查个公开问题'),cfg))
    assert p.store.turn(result['id'])['search_state']=='ready' and trace(p,result['id'])['reads']==0


@pytest.mark.parametrize('kind',['article','video_frames'])
@pytest.mark.parametrize('dispatch',[False,True])
def test_search_visuals_keep_gallery_and_sampled_video_evidence_distinct(tmp_path,monkeypatch,kind,dispatch):
    from server.qq_auto_web import QQAutoWeb
    p,s,q,_,cfg,search=enabled(tmp_path);search.return_value={'text':BILI_RESULT}
    row,_=s.claim({**message(text='查查公开B站资料'),'reply_to':''},'lou-codevein2')
    visual={'frames':[]}
    p.reading.read=AsyncMock(return_value={'state':'ready','url':BILI,'title':'公开内容','kind':kind,'text':'Public evidence','visual':visual})
    steps=iter([action(domains=['bilibili.com']),action('read',url=BILI),action('finish')]);contracts=[]
    async def respond(messages,*,response_schema,**options):
        if 'search_action' in response_schema['properties']:return json.dumps(next(steps))
        assert options['visual_context']==visual
        contracts.append(messages[0]['content'])
        return output(response_schema)
    q.side_effect=respond
    if dispatch:
        monkeypatch.setattr(p.dispatch,'final_schema',lambda:{'type':'object','properties':{'action':{'type':'null'},'say':{'type':'string'},'translation':{'type':'string'}},'required':['action','say','translation']})
        monkeypatch.setattr(p.dispatch,'messages',lambda turn,plan,facts,contract:[{'role':'system','content':contract},{'role':'user','content':facts}])
    auto=QQAutoWeb(p);attempt=auto.prepare(row,cfg)
    schema={'properties':{'action':{},'say':{},'translation':{},'web_request':{}},'required':['action','say','translation','web_request']}
    result=asyncio.run(auto.resolve(intent('search','ignored role hint'),[{'role':'system','content':'Role reply'}],schema,row,attempt,cfg,dispatch={'public':True} if dispatch else None))
    assert result[0] and search.await_count==1 and p.reading.read.await_count==1
    assert ('[Sampled video and durable viewing note]' in contracts[0])==(kind=='video_frames')
