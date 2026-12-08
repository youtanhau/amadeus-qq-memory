import asyncio,json
from contextlib import closing
from unittest.mock import AsyncMock
import pytest
from test_qq_peer_proactive import ready,enable,run,seed,prefer_first_share,SCOPE,ROLE
from test_qq_channel import BOT,PEER,message
from test_qq_interaction import answer,choice,sent
from test_qq_auto_web import enabled,plan,reply
from test_qq_groups import setup,event
from test_qq_reading import ARTICLE,VIDEO,page

def reading(p,uid='a'*32,**changes):
    value={'id':uid,'character_id':ROLE,'started_at':p.clock()-60,'state':'saved','url':ARTICLE,
        'title':'新的游戏绘画文章','kind':'article','impression':'我喜欢里面具体的构图思路。',
        'knowledge':'文章谈到明暗和构图。','interest_topic':'绘画','scope':'','subscription_id':'d'*32}|changes
    with closing(p.store.connect()) as db,db:
        db.execute('''INSERT OR IGNORE INTO qq_reading_subscriptions
            (id,character_id,platform,query,enabled,interval_minutes,daily_limit,next_at,revision)
            VALUES (?,?,?,?,?,?,?,?,?)''',('d'*32,ROLE,'heybox','绘画',1,180,1,p.clock()+99999,0))
        db.execute('INSERT OR REPLACE INTO qq_reading_runs ('+','.join(value)+') VALUES ('+','.join('?' for _ in value)+')',tuple(value.values()))
    return value

def share_ready(tmp_path,**options):
    p,store,q,role,cfg,anchor=ready(tmp_path)
    p.reading.interests.configure(ROLE,revision=0,enabled=True,daily_limit=6)
    enable(p,share_reading=True,daily_limit=3,**options)
    reading(p)
    return p,store,q,role,cfg,anchor

def delivered(p,result,cfg):
    assert p.peer_proactive.delivery(result['id'],'sending',cfg)
    assert p.peer_proactive.delivery(result['id'],'sent',cfg,'2000')

def test_role_compares_three_readings_and_can_share_the_second_source(tmp_path):
    p,store,model,_,config,_=share_ready(tmp_path)
    seed(p,'91',extra={'text':'上次我们聊到游戏绘画里的光线。'})
    seed(p,'92',extra={'text':'我喜欢节奏慢一点的游戏音效。'})
    second=reading(p,'b'*32,url=ARTICLE+'-second',title='音效和节奏',interest_topic='音效',started_at=p.clock()-90,
                   knowledge='文章讨论怎样把主要音效放在停顿之后。',impression='安静一拍再出声，让人更能注意到。')
    third=reading(p,'c'*32,url=ARTICLE+'-third',title='画面留白',interest_topic='留白',started_at=p.clock()-120)
    reading(p,'e'*32,url=ARTICLE+'-fourth',title='第四个候选',started_at=p.clock()-150)
    line='先安静一拍再出声，我挺喜欢这个分寸。'
    model.return_value=json.dumps({'respond':True,'action':None,'say':line,'translation':line,'share_choice':2},ensure_ascii=False)

    result=run(p,config)

    assert result['state']=='generated' and result['reply'].endswith(second['url'])
    model.assert_awaited_once()
    system=model.call_args.args[0][0]['content']
    assert all(title in system for title in ('新的游戏绘画文章',second['title'],third['title'],'游戏绘画里的光线'))
    assert '第四个候选' not in system and '最近在准备考试' not in system
    items=next(json.loads(line) for line in system.splitlines() if line.startswith('[{"choice": 1, "kind":'))
    assert '游戏绘画里的光线' in items[0]['related_dialogue']['user_words']
    assert '游戏音效' in items[1]['related_dialogue']['user_words']
    assert 'related_dialogue' not in items[2]
    delivered(p,result,config)
    with closing(store.connect()) as db:
        assert p.peer_proactive.reading_source(db,SCOPE)['id']=='a'*32
    entry=p.peer_proactive.view(SCOPE,config)['entries'][0]
    assert entry['source_title']==second['title'] and entry['source_url']==second['url']


@pytest.mark.parametrize('mode', ['related', 'old_topic', 'cold', 'excluded_while_drafting', 'excluded_before_send'])
def test_share_can_remember_a_related_exchange_without_literal_title_words(tmp_path, mode):
    import numpy as np
    from test_qq_episodes import Encoder

    class RelatedEncoder(Encoder):
        def encode(self, texts):
            self.calls.append(texts)
            return np.array([[1, 0] if '窗边的轮廓' in text or '一块暖光' in text else [0, 1]
                             for text in texts], dtype='float32')

    p, store, model, _, config, _ = share_ready(tmp_path)
    p.episodes.encoder = RelatedEncoder()
    memory_scope = ('private', *SCOPE)
    p.episodes.change(memory_scope, 0, 'configure', enabled=True, automatic=True, capture=False)
    earlier = '我想把窗边的轮廓画得不那么显眼。'
    old = seed(p, '91', hours=30, extra={'text': earlier})
    foreign = '别把我的窗边的轮廓练习拿去问别人。'
    seed(p, '92', hours=30, extra={'text': foreign, 'user_id': '345678901'})
    if mode == 'old_topic':
        store.new_topic(*SCOPE, 0)
    for n in range(100, 107):
        seed(p, str(n), extra={'text': '今天喝了一杯热茶。'})
    source = reading(p, title='明暗的节奏', knowledge='大片暗部里只留一块暖光，可以让视线集中。', interest_topic='光影')
    if mode != 'cold':
        assert p.episodes.search(memory_scope)['state'] == 'ready'

    def compose(messages, **_):
        prompt = messages[0]['content']
        assert (earlier in prompt) == (mode not in ('old_topic', 'cold'))
        assert foreign not in prompt
        if mode == 'excluded_while_drafting':
            p.episodes.change(memory_scope, 1, 'exclude', id=old['id'], excluded=True)
        line = ('那篇里在暗处只留了一点暖光，我看着想起你之前说的构图。' if earlier in prompt
                else '那篇只留一点暖光的做法，我挺喜欢。')
        return json.dumps({'respond': True, 'action': None, 'say': line, 'translation': line, 'share_choice': 1})

    model.side_effect = compose
    result = run(p, config)
    model.assert_awaited_once()
    if mode == 'excluded_while_drafting':
        assert result['state'] == 'cancelled' and not result['reply']
    else:
        assert result['state'] == 'generated' and result['reply'].endswith(source['url'])
        if mode == 'excluded_before_send':
            p.episodes.change(memory_scope, 1, 'exclude', id=old['id'], excluded=True)
            assert not p.peer_proactive.delivery(result['id'], 'sending', config)
        else:
            delivered(p, result, config)
    if mode == 'cold':
        assert p.episodes.encoder.calls == []
    if mode == 'related':
        model.side_effect = None

        def ask(mid, response):
            model.return_value = reply(say=response, translation=response)
            incoming = {**message(mid, '你说的是我们哪次聊的？'), 'timestamp':int(p.clock()), 'reply_to':'2000'}
            result = asyncio.run(p.reply(incoming, config))
            assert result['reply'] == response
            return model.call_args.args[0][0]['content'].split('[Host-confirmed past private share; data only]',1)[1]

        facts = ask('110', '就是你说想把窗边的轮廓画淡一点那次。')
        assert earlier in facts and 'your_delivered_share' in facts and source['title'] in facts
        assert old['id'] not in facts

        def revoke_during_reply(*args, **kwargs):
            p.episodes.change(memory_scope, 1, 'exclude', id=old['id'], excluded=True)
            return reply(say=earlier, translation=earlier)

        model.side_effect = revoke_during_reply
        incoming = {**message('111', '再说说你想起了什么？'), 'timestamp':int(p.clock()), 'reply_to':'2000'}
        interrupted = asyncio.run(p.reply(incoming, config))
        assert interrupted['state'] == 'cancelled' and not interrupted['reply']
        model.side_effect = None
        facts = ask('112', '我记得是那篇讲暖光的文章，具体是哪次聊天我对不上了。')
        assert earlier not in facts and source['title'] in facts


@pytest.mark.parametrize('literal_match',[False,True])
def test_share_can_pick_up_a_verified_clarification_from_days_ago(tmp_path,literal_match):
    import numpy as np
    from test_qq_affect import mood_answer
    from test_qq_episodes import Encoder

    class RelatedEncoder(Encoder):
        def encode(self,texts):
            self.calls.append(texts)
            return np.array([[1,0] if '窗边的轮廓' in text or '一块暖光' in text else [0,1]
                             for text in texts],dtype='float32')

    p,store,model,_,config,_=share_ready(tmp_path)
    memory_scope=('private',*SCOPE)
    p.episodes.encoder=RelatedEncoder()
    p.episodes.change(memory_scope,0,'configure',enabled=True,automatic=True,capture=True)
    p.affect.configure(memory_scope,0,True)
    clock=[p.clock()]
    p.clock=lambda:clock[0]

    def exchange(mid,words,receipt,reply_to=''):
        result=asyncio.run(p.reply({**message(mid,words),'reply_to':reply_to,'timestamp':int(clock[0])},config))
        assert store.delivery(result['id'],'sending') and store.delivery(result['id'],'sent',receipt,now=clock[0])
        with closing(store.connect()) as db,db:
            db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(clock[0],result['id']))
        return result

    misread='你是觉得这一块应该画得更亮？'
    model.return_value=mood_answer(misread)
    original='这幅画的光影要调亮一点。' if literal_match else '我想调整一下这块的明暗。'
    exchange('91',original,'1091')
    clock[0]+=60
    correction='我其实想把窗边的轮廓压淡一点。'
    unrelated='顺带一提，我晚上要去买面包。'
    model.return_value=mood_answer('我听明白了，窗边留淡一点。',repair={'earlier':misread,'clarification':correction})
    clarified=exchange('92',correction+unrelated,'1092','1091')
    clock[0]+=2*86400-60
    for mid in range(100,102 if literal_match else 107):
        seed(p,str(mid),extra={'text':'今天喝了一杯热茶。'})
    reading(p,title='明暗的节奏',knowledge='一块暖光能把画面的视线带回中心。',interest_topic='光影')
    assert p.episodes.search(memory_scope)['state']=='ready'

    def compose(messages,**_):
        prompt=messages[0]['content']
        assert correction in prompt and unrelated not in prompt and original not in prompt
        line='那篇里只留一点暖光，刚好让我想到你说的窗边轮廓。'
        return json.dumps({'respond':True,'action':None,'say':line,'translation':line,'share_choice':1})

    model.side_effect=compose
    draft=run(p,config)
    assert draft['state']=='generated'
    delivered(p,draft,config)
    turn={**message('110','你想起我说的什么？'),'reply_to':'2000','character_id':ROLE,'turn_kind':'chat'}
    data=p.peer_proactive.followup_source(turn,[],config)
    assert data['related_dialogue']['user_words']==correction and data['related_dialogue']['clarified']
    p.episodes.change(memory_scope,1,'exclude',id=clarified['id'],excluded=True)
    assert 'related_dialogue' not in p.peer_proactive.followup_source(turn,[],config)


def test_slow_second_recall_keeps_an_earlier_match_in_the_same_share_attempt(tmp_path,monkeypatch):
    from threading import Event
    from test_qq_episodes import Encoder

    p,_,model,_,config,_=share_ready(tmp_path)
    p.episodes.encoder=Encoder()
    p.episodes.encoder.load()
    p.episodes.change(('private',*SCOPE),0,'configure',enabled=True,automatic=True,capture=False)
    words='想把窗边那点颜色留淡些。'
    earlier=seed(p,'91',hours=8,extra={'text':words})
    seed(p,'92',extra={'text':'今天喝茶了。'})
    reading(p,title='风景构图',started_at=p.clock()-1)
    reading(p,'b'*32,url=ARTICLE+'-audio',title='声音配比',started_at=p.clock()-2)
    release=Event()
    slow_started=Event()

    def find(_scope,query,**_kwargs):
        if '声音配比' in query:
            slow_started.set()
            release.wait(3)
            return {'entries':[]}
        return {'entries':[{'id':earlier['id'],'created_at':p.clock()-8*3600,'speakers':[{'text':words}]}]}

    def compose(messages,**_kwargs):
        release.set()
        assert slow_started.is_set()
        candidates=next(json.loads(line) for line in messages[0]['content'].splitlines() if line.startswith('[{"choice": 1, "kind":'))
        assert candidates[0]['related_dialogue']['user_words']==words
        assert 'related_dialogue' not in candidates[1]
        line='这篇风景构图让我想起窗边留淡一点的画法。'
        return json.dumps({'respond':True,'action':None,'say':line,'translation':line,'share_choice':1})

    monkeypatch.setattr(p.episodes,'search',find)
    model.side_effect=compose
    assert run(p,config)['state']=='generated'


def test_excluded_past_message_is_not_used_even_when_it_names_the_reading_topic(tmp_path):
    p, _, model, _, config, _ = share_ready(tmp_path)
    original = '那条关于绘画的聊天，请只留在过去。'
    old = seed(p, '91', extra={'text':original})
    p.episodes.change(('private', *SCOPE), 0, 'exclude', id=old['id'], excluded=True)
    result = run(p, config)
    assert result['state'] == 'generated' and result['reply'].endswith(ARTICLE)
    assert original not in model.call_args.args[0][0]['content']


@pytest.mark.parametrize('pause_before_send',[False,True])
def test_saved_visual_taste_helps_choose_a_reading_and_respects_pause(tmp_path,pause_before_send):
    from test_qq_reflection import ART_QUOTE, ART_TASTE, seed as reflection_seed, tick as reflect, visual_note

    p,store,model,_,config,_=ready(tmp_path)
    current=p.clock()
    clock=[current-3*86400]
    p.clock=lambda:clock[0]
    reflection=p.reading.reflection
    reflection.configure(ROLE,0,True,2,60)
    clock[0]+=10
    first=reflection_seed(p,clock,url='https://example.com/art-one',body=ART_QUOTE)
    model.return_value=json.dumps(visual_note(first))
    assert reflect(reflection,config)['state']=='saved'
    (note,)=reflection.view(ROLE,config)['entries']

    clock[0]+=86400
    second_quote='把画面的上半留给空白，人物背后的那线微光就更显眼。'
    second=reflection_seed(p,clock,url='https://example.org/art-two',body=second_quote)
    model.return_value=json.dumps(visual_note(second,uid=note['id'],decision='reinforce',quote=second_quote))
    assert reflect(reflection,config)['state']=='saved'

    clock[0]=current
    p.reading.interests.configure(ROLE,0,True,6)
    enable(p,share_reading=True)
    reading(p)
    art=reading(p,'b'*32,url=ARTICLE+'-art',title='用留白照亮一扇窗',impression=ART_QUOTE,started_at=current-90)
    spoken='读到它写留白怎么把窗边的光衬出来，我倒想多看两眼。'
    model.return_value=json.dumps({'respond':True,'action':None,'say':spoken,'translation':spoken,'share_choice':2})
    result=run(p,config)
    assert result['state']=='generated' and result['reply']==spoken+'\n\n'+art['url']
    prompt=model.call_args.args[0][0]['content']
    assert ART_TASTE in prompt and 'distinguish a written description from seeing' in prompt and model.await_count==3

    if pause_before_send:
        (current_note,)=reflection.view(ROLE,config)['entries']
        reflection.pause(ROLE,current_note['id'],current_note['revision'],True)
        assert not p.peer_proactive.delivery(result['id'],'sending',config)
        assert p.peer_proactive.view(SCOPE,config)['entries'][0]['state']=='cancelled'
    else:
        delivered(p,result,config)


@pytest.mark.parametrize('remove_before_send',[False,True])
def test_confirmed_private_share_preference_guides_future_choice(tmp_path,remove_before_send):
    p,store,model,_,config,_=share_ready(tmp_path)
    second=reading(p,'b'*32,url=ARTICLE+'-gameplay',title='角色玩法',started_at=p.clock()-90)
    scope=('private',*SCOPE)
    text='以后多分享角色玩法，剧情合集少一点。'
    pref='优先分享角色玩法，减少剧情合集。'
    model.return_value=answer(choice(pref,'sharing',text))
    turn=asyncio.run(p.reply({**message(text=text),'timestamp':int(p.clock())},config))
    assert model.await_count==1 and p.interaction.view(scope)['entries']==[]
    sent(store,turn)
    (saved,)=p.interaction.view(scope)['entries']
    assert saved['slot']=='sharing' and saved['text']==pref and saved['source_quote']==text
    with closing(store.connect()) as db,db:
        db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(p.clock()-4*3600,turn['id']))
    model.return_value=json.dumps({'respond':True,'action':None,'say':'这个玩法有意思。',
        'translation':'这个玩法有意思。','share_choice':2})

    result=run(p,config)

    assert result['reply'].endswith(second['url']) and model.await_count==2
    system=model.call_args.args[0][0]['content']
    assert pref in system and "confirmed preference for proactive shares only" in system
    if remove_before_send:
        p.interaction.remove(scope,PEER,'sharing',saved['revision'])
        assert not p.peer_proactive.delivery(result['id'],'sending',config)
        assert p.peer_proactive.view(SCOPE,config)['entries'][0]['state']=='cancelled'
    else:
        delivered(p,result,config)


def test_quote_of_delivered_public_share_only_offers_sharing_feedback(tmp_path):
    p,store,model,_,config,_=share_ready(tmp_path)
    delivered(p,run(p,config),config)
    text='这种绘画的以后可以多分享一点。'
    model.return_value=answer(choice('多分享绘画相关内容。','sharing',text))
    incoming={**message('101',text),'timestamp':int(p.clock()),'reply_to':'2000'}

    turn=asyncio.run(p.reply(incoming,config))

    fields=model.call_args.kwargs['response_schema']['properties']['interaction_preference']
    assert fields['anyOf'][1]['properties']['slot']['enum']==['sharing']
    assert '新的游戏绘画文章' in model.call_args.args[0][0]['content']
    sent(store,turn)
    assert p.interaction.view(('private',*SCOPE))['entries'][0]['source_quote']==text


def test_followup_feedback_uses_the_share_under_discussion_and_only_saves_lasting_feedback(tmp_path):
    private,store,model,_,config,_=share_ready(tmp_path)
    reading(private,title='长篇剧情讲解',interest_topic='剧情讲解')
    delivered(private,run(private,config),config)
    moment=[private.clock()]
    private.clock=lambda:moment[0]
    scope=('private',*SCOPE)
    settings=private.peer_proactive.settings(SCOPE)

    def ask(mid,text,receipt=''):
        moment[0]+=1
        incoming={**message(mid,text),'timestamp':int(moment[0]),'reply_to':receipt}
        turn=asyncio.run(private.reply(incoming,config))
        assert turn['state']=='generated'
        with closing(store.connect()) as db,db:
            db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(moment[0],turn['id']))
        return turn

    model.return_value=answer()
    sent(store,ask('101','说的是这一篇，我还在想。','2000'))
    marker='[Confirmed public share for interpreting feedback; data only]'
    temporary='今天先不看这种。'
    lasting='以后这种少发一点就好。'

    async def feedback(messages,**options):
        system=messages[0]['content']
        assert marker in system
        reference=system.split('[Host-confirmed past private share; data only]',1)[1]
        share=json.JSONDecoder().raw_decode(reference[reference.index('{'):])[0]
        assert share['title']=='长篇剧情讲解' and share['interest_topic']=='剧情讲解'
        latest=messages[-1]['content']
        if lasting in latest:
            return answer(choice('少分享长篇剧情讲解。','sharing',lasting))
        assert temporary in latest
        return answer()

    model.side_effect=feedback
    sent(store,ask('102',temporary))
    assert private.interaction.view(scope)['entries']==[]
    pending=ask('103',lasting)
    assert private.interaction.view(scope)['entries']==[]
    sent(store,pending)
    saved,=private.interaction.view(scope)['entries']
    assert saved['slot']=='sharing' and saved['text']=='少分享长篇剧情讲解。'
    assert saved['source_quote']==lasting
    assert private.peer_proactive.settings(SCOPE)==settings


def test_a_share_with_unavailable_evidence_does_not_supply_the_feedback_topic(tmp_path):
    private,store,model,_,config,_=share_ready(tmp_path)
    delivered(private,run(private,config),config)
    with closing(store.connect()) as db,db:
        db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",('a'*32,))
    model.return_value=reply(say='我有点拿不准你指哪一类。',translation='我有点拿不准你指哪一类。')
    incoming={**message('101','以后这种少发一点。'),'timestamp':int(private.clock()),'reply_to':'2000'}
    turn=asyncio.run(private.reply(incoming,config))
    assert turn['state']=='generated'
    assert 'interaction_preference' not in model.call_args.kwargs['response_schema']['properties']
    sent(store,turn)
    assert private.interaction.view(('private',*SCOPE))['entries']==[]


def test_followup_uses_shared_impression_in_the_normal_reply(tmp_path):
    private,_,model,_,config,_=share_ready(tmp_path)
    delivered(private,run(private,config),config)
    enable(private,share_reading=False)
    config['auto_web']=False
    private.reading.reader.read=AsyncMock()
    model.reset_mock()
    model.return_value=answer()

    asyncio.run(private.reply({**message('101','你最喜欢哪一点？'),'timestamp':int(private.clock())},config))

    model.assert_awaited_once()
    system=model.call_args.args[0][0]['content']
    evidence=system.split('[Host-confirmed past private share; data only]',1)[1]
    assert '新的游戏绘画文章' in evidence and '我喜欢里面具体的构图思路。' in evidence
    private.reading.reader.read.assert_not_awaited()


@pytest.mark.parametrize('quoted',[False,True])
def test_followup_reopens_confirmed_share_through_private_reader(tmp_path,quoted):
    private,store,model,_,config,_=share_ready(tmp_path)
    delivered(private,run(private,config),config)
    config.update(auto_web=True,web_search=True)
    if quoted:
        model.return_value=reply(web_request=None,interaction_preference=None)
        asyncio.run(private.reply({**message('101','/新话题'),'timestamp':int(private.clock())},config))
    private.reading.reader.read=AsyncMock(return_value=page())
    model.reset_mock()
    model.side_effect=[plan('read',ARTICLE),reply()]
    incoming={**message('102','再看看你刚发的那篇'),'timestamp':int(private.clock()),'reply_to':'2000' if quoted else ''}

    result=asyncio.run(private.reply(incoming,config))

    private.reading.reader.read.assert_awaited_once_with(ARTICLE)
    assert model.await_count==2 and store.turn(result['id'])['search_state']=='ready'
    offered=model.call_args_list[0].kwargs['response_schema']['properties']['web_request']
    if quoted:
        assert offered['anyOf'][1]['properties']['kind']['enum']==['read']
    assert '图片范围' not in result['reply'] and '阅读摘要已保存' not in result['reply']


@pytest.mark.parametrize('case',['not_sent','other_quote','new_topic','forgotten','links_disabled'])
def test_followup_never_opens_a_share_outside_its_receipt_context_or_permissions(tmp_path,case):
    private,store,model,_,config,_=share_ready(tmp_path)
    share=run(private,config)
    if case!='not_sent':
        delivered(private,share,config)
    config.update(auto_web=True,web_search=False)
    if case=='forgotten':
        with closing(store.connect()) as db,db:
            db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",('a'*32,))
    if case=='new_topic':
        asyncio.run(private.reply({**message('101','/新话题'),'timestamp':int(private.clock())},config))
    if case=='links_disabled':
        private.reading.store.change(ROLE,'links',enabled=False,revision=0)
    private.reading.reader.read=AsyncMock(return_value=page())
    model.reset_mock()
    incoming={**message('102','你可以再看看吗？'),'timestamp':int(private.clock()),'reply_to':''}
    if case=='other_quote':
        incoming['reply_to']='9999'
        model.return_value=reply()
    else:
        model.side_effect=[plan('read',ARTICLE),reply()]

    result=asyncio.run(private.reply(incoming,config))

    private.reading.reader.read.assert_not_awaited()
    assert store.turn(result['id'])['search_state']!='ready'
    if case!='links_disabled':
        assert 'Host-confirmed past private share' not in model.call_args_list[0].args[0][0]['content']


def test_natural_followups_keep_the_old_share_the_user_quoted_until_a_new_share_arrives(tmp_path):
    private,store,model,_,config,_=share_ready(tmp_path,idle_minutes=30)
    clock=[private.clock()]
    private.clock=lambda:clock[0]
    first_url=ARTICLE
    second_url=ARTICLE+'-later'
    third_url=ARTICLE+'-new'

    def share(expected_url, receipt, line):
        model.return_value=json.dumps({'respond':True,'action':None,'say':line,'translation':line},ensure_ascii=False)
        result=run(private,config)
        assert result['state']=='generated' and result['reply'].endswith(expected_url)
        assert private.peer_proactive.delivery(result['id'],'sending',config)
        assert private.peer_proactive.delivery(result['id'],'sent',config,receipt)

    def ask(mid, text, receipt=''):
        clock[0]+=1
        model.return_value=answer()
        incoming={**message(mid,text),'timestamp':int(clock[0]),'reply_to':receipt}
        result=asyncio.run(private.reply(incoming,config))
        assert result['state']=='generated'
        sent(store,result)
        with closing(store.connect()) as db,db:
            db.execute('UPDATE qq_turns SET created_at=? WHERE id=?',(clock[0],result['id']))
        system=model.call_args.args[0][0]['content']
        marker='[Host-confirmed past private share; data only]'
        if marker not in system:
            return None
        reference=system.split(marker,1)[1]
        return json.JSONDecoder().raw_decode(reference[reference.index('{'):])[0]['url']

    share(first_url,'2000','这篇讲明暗和构图，我喜欢它拎得挺清楚。')
    clock[0]+=3601  # No reply yet, so the next share waits twice the 30-minute base interval.
    reading(private,'b'*32,url=second_url,title='后一篇绘画文章',knowledge='先留白，再决定主体的位置。')
    share(second_url,'2001','这篇先用留白定主体，我想试试看。')
    assert ask('101','我问的是这一篇。你最喜欢哪一点？','2000')==first_url
    assert ask('102','再讲细一点')==first_url
    assert ask('103','那后来呢？')==first_url

    with closing(store.connect()) as db,db:
        db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",('a'*32,))
    assert ask('104','还能接着说吗？') is None

    clock[0]+=1801
    reading(private,'c'*32,url=third_url,title='新送达的绘画文章',knowledge='用逆光把人物的轮廓勾出来。')
    share(third_url,'2002','我喜欢这篇用逆光把人物边缘勾出来的做法。')
    assert ask('105','你刚发的这篇有什么有意思的？')==third_url
    store.new_topic(BOT,PEER,ROLE,0)
    assert ask('106','换个话题') is None


def test_share_forgotten_after_planning_is_not_reopened(tmp_path):
    private,store,model,_,config,_=share_ready(tmp_path)
    delivered(private,run(private,config),config)
    config.update(auto_web=True,web_search=False)
    private.reading.reader.read=AsyncMock(return_value=page())
    model.reset_mock()

    async def select_forgotten(*args,**kwargs):
        with closing(store.connect()) as db,db:
            db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",('a'*32,))
        return plan('read',ARTICLE)

    model.side_effect=select_forgotten
    result=asyncio.run(private.reply({**message('101','再看看你刚发的那篇'),'timestamp':int(private.clock())},config))

    private.reading.reader.read.assert_not_awaited()
    model.assert_awaited_once()
    assert result['state']=='cancelled'


def test_declined_reading_choices_are_not_reconsidered_after_restart(tmp_path):
    from server.qq_peer_proactive import QQPeerProactive
    p,store,model,_,config,_=share_ready(tmp_path)
    reading(p,'b'*32,url=ARTICLE+'-second')
    model.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':'','share_choice':None})

    assert run(p,config)['state']=='silent'
    p.peer_proactive=QQPeerProactive(p)
    with closing(store.connect()) as db:
        assert p.peer_proactive.reading_source(db,SCOPE) is None
    model.assert_awaited_once()


def test_role_can_pick_up_chat_instead_of_a_saved_reading(tmp_path):
    p,store,model,_,config,anchor=share_ready(tmp_path,idle_minutes=30)
    text='上次你说想慢慢复习。哪一门最难啃？'
    model.return_value=json.dumps({'respond':True,'action':None,'say':text,'translation':text,'share_choice':0})
    result=run(p,config)
    assert result['state']=='generated' and result['reply']==text
    model.assert_awaited_once()
    messages=model.call_args.args[0]
    schema=model.call_args.kwargs['response_schema']
    assert schema['properties']['share_choice']['enum']==[None,0,1]
    assert '最近在准备考试' in messages[0]['content'] and '新的游戏绘画文章' in messages[0]['content']
    delivered(p,result,config)
    with closing(store.connect()) as db:
        assert p.peer_proactive.attempted(db,SCOPE,anchor['id'])
        assert p.peer_proactive.reading_source(db,SCOPE)['url']==ARTICLE
    view=p.peer_proactive.view(SCOPE,config)
    assert view['entries'][0]['kind']=='followup' and 'source_url' not in view['entries'][0]

    later=p.clock()+3600
    p.clock=lambda:later
    model.return_value=json.dumps({'respond':True,'action':None,'say':'这篇讲构图的文章里有个细节我挺喜欢。',
                                   'translation':'这篇讲构图的文章里有个细节我挺喜欢。'})
    later_share=run(p,config)
    assert later_share['state']=='generated' and later_share['reply'].endswith(ARTICLE)
    assert 'share_choice' not in model.call_args.kwargs['response_schema']['properties']
    assert '最近在准备考试' not in json.dumps(model.call_args.args[0],ensure_ascii=False)


def test_silence_declines_chat_and_saved_material_without_retry(tmp_path):
    p,_,model,_,config,_=share_ready(tmp_path,idle_minutes=30)
    model.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':'','share_choice':None})
    assert run(p,config)['state']=='silent'
    later=p.clock()+3600
    p.clock=lambda:later
    assert run(p,config)['state']=='idle'
    assert p.peer_proactive.view(SCOPE,config)['share_candidates']==[]
    model.assert_awaited_once()


def test_silent_reading_can_be_reconsidered_after_a_new_completed_exchange(tmp_path):
    p,_,model,_,config,_=share_ready(tmp_path,idle_minutes=30)
    model.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':'','share_choice':None})
    assert run(p,config)['state']=='silent'

    later=p.clock()+3600
    p.clock=lambda:later
    seed(p,'91',hours=0,extra={'reply_to':'1090','text':'嗯，我记得。'})
    later+=31*60
    assert p.peer_proactive.view(SCOPE,config)['share_candidates']==[]
    assert run(p,config)['state']=='idle'

    seed(p,'92',hours=0,extra={'text':'我最近也在看游戏美术里的光线和构图。'})
    assert p.peer_proactive.view(SCOPE,config)['reason']=='waiting_idle'
    later+=31*60
    thought='提到构图，前面看到的那篇文章有个用明暗带视线的办法。'
    model.return_value=json.dumps({'respond':True,'action':None,'say':thought,'translation':thought,'share_choice':1})
    result=run(p,config)
    assert result['state']=='generated' and result['reply'].endswith(ARTICLE)
    delivered(p,result,config)

    seed(p,'93',hours=0)
    later+=31*60
    assert p.peer_proactive.view(SCOPE,config)['share_candidates']==[]
    assert model.await_count==2


def test_new_exchange_does_not_reopen_an_expired_reading(tmp_path):
    p,_,model,_,config,_=share_ready(tmp_path,idle_minutes=30)
    model.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':'','share_choice':None})
    assert run(p,config)['state']=='silent'

    later=p.clock()+2*86400
    p.clock=lambda:later
    seed(p,'91')
    assert p.peer_proactive.view(SCOPE,config)['share_candidates']==[]
    model.assert_awaited_once()


@pytest.mark.parametrize('choice', [{}, {'share_choice':0}])
def test_mixed_opportunity_does_not_attach_unselected_material(tmp_path,choice):
    p,_,model,_,config,_=share_ready(tmp_path)
    model.side_effect=None
    text='这篇文章挺有意思。 '+ARTICLE
    model.return_value=json.dumps({'respond':True,'action':None,'say':text,'translation':text,**choice})
    result=run(p,config)
    assert result['state']=='failed' and not result.get('reply')
    assert not p.peer_proactive.delivery(result['id'],'sending',config)
    seed(p,'91')
    assert p.peer_proactive.view(SCOPE,config)['share_candidates']==[]


def test_selected_source_must_still_be_available_after_the_model_returns(tmp_path):
    p,store,model,_,config,_=share_ready(tmp_path)
    second=reading(p,'b'*32,url=ARTICLE+'-second',started_at=p.clock()-90)

    async def pick_removed(*args,**kwargs):
        with closing(store.connect()) as db,db:
            db.execute("UPDATE qq_reading_runs SET state='forgotten' WHERE id=?",(second['id'],))
        return json.dumps({'respond':True,'action':None,'say':'这个挺有意思。',
            'translation':'这个挺有意思。','share_choice':2})

    model.side_effect=pick_removed
    result=run(p,config)
    assert result['state']=='cancelled' and result['reply']==''
    assert not p.peer_proactive.delivery(result['id'],'sending',config)
    model.assert_awaited_once()


@pytest.mark.parametrize('choice',[4,'2',True,None])
def test_invalid_share_choice_fails_without_attaching_a_different_source(tmp_path,choice):
    p,_,model,_,config,_=share_ready(tmp_path)
    reading(p,'b'*32,url=ARTICLE+'-second')
    model.return_value=json.dumps({'respond':True,'action':None,'say':'这个挺有意思。',
        'translation':'这个挺有意思。','share_choice':choice})
    result=run(p,config)
    assert result['state']=='failed' and not result.get('reply')
    assert not p.peer_proactive.delivery(result['id'],'sending',config)
    model.assert_awaited_once()


def test_reading_can_share_after_ordinary_followup_without_a_new_user_message(tmp_path):
    p,store,q,_,cfg,anchor=share_ready(tmp_path)
    # This same dialogue already had its ordinary follow-up yesterday.
    with closing(store.connect()) as db,db:
        db.execute("INSERT INTO qq_peer_proactive_runs (id,bot_id,user_id,character_id,anchor_id,anchor_cursor,started_at,state,original,reply,settings_revision,binding_revision,control_revision,topic_revision,sent_at) VALUES (?,?,?,?,?,?,?,'sent','','',0,0,0,0,?)",
            ('f'*32,*SCOPE,anchor['id'],1,p.clock()-86400,p.clock()-86400))
    result=run(p,cfg)
    assert result['state']=='generated' and q.await_count==1 and result['reply'].endswith(ARTICLE)
    messages=q.call_args.args[0]
    assert len(messages)==2 and messages[-1]['role']=='user'
    assert 'saved reading' in messages[-1]['content'] and messages[-1]['content']!='[]'
    assert '新的游戏绘画文章' in messages[0]['content']
    assert 'No new QQ message arrived' in messages[0]['content']
    assert '最近在准备考试' not in json.dumps(messages,ensure_ascii=False)
    delivered(p,result,cfg)
    view=p.peer_proactive.view(SCOPE,cfg)
    assert view['entries'][0]['kind']=='reading_share' and view['reason']=='waiting_idle'
    rows=store.context({'bot_id':BOT,'user_id':PEER,'character_id':ROLE},6)
    history=p.peer_proactive.context_messages({'bot_id':BOT,'user_id':PEER,'character_id':ROLE},rows)
    assert ARTICLE in history[-1]['content']

def test_proactive_readings_space_out_until_the_friend_sends_a_message(tmp_path):
    p,_,q,_,cfg,_=share_ready(tmp_path,idle_minutes=30)
    now=[p.clock()]
    p.clock=lambda:now[0]
    first=run(p,cfg)
    delivered(p,first,cfg)
    reading(p,'b'*32,url=ARTICLE+'-second',title='临摹的另一种思路')
    initial=now[0]
    now[0]+=31*60
    assert run(p,cfg)['state']=='idle' and q.await_count==1
    status=p.peer_proactive.view(SCOPE,cfg)
    assert status['unanswered']==1 and status['idle_until']==initial+60*60

    now[0]=initial+60*60
    q.return_value=json.dumps({'respond':True,'action':None,'say':'这篇在讲另一种练习思路。','translation':'这篇在讲另一种练习思路。'})
    second=run(p,cfg)
    assert second['state']=='generated' and second['reply'].endswith(ARTICLE+'-second')
    assert p.peer_proactive.delivery(second['id'],'sending',cfg)
    assert p.peer_proactive.delivery(second['id'],'sent',cfg,'2001')
    status=p.peer_proactive.view(SCOPE,cfg)
    assert status['unanswered']==2 and status['idle_until']==now[0]+120*60
    seed(p,'91',hours=0,extra={'text':'刚才出去了，今天先聊别的。'})
    status=p.peer_proactive.view(SCOPE,cfg)
    assert status['unanswered']==0 and status['idle_until']==now[0]+30*60


def test_same_public_url_is_not_shared_again_under_a_new_reading_id_or_tracking_query(tmp_path):
    p,_,q,_,cfg,_=share_ready(tmp_path);first=run(p,cfg);delivered(p,first,cfg)
    reading(p,'b'*32,url=ARTICLE+'?h_src=another-share')
    reading(p,'c'*32,url='https://api.xiaoheihe.cn/v3/bbs/app/api/web/share?link_id=12345&h_camp=link')
    with closing(p.store.connect()) as db:
        assert p.peer_proactive.reading_source(db,SCOPE) is None
    assert run(p,cfg)['state']=='idle' and q.await_count==1


def test_previously_shared_video_aliases_do_not_hide_an_older_unshared_part(tmp_path):
    p,store,q,_,cfg,_=share_ready(tmp_path)
    alias=VIDEO.replace('www.', '')+'/?p=0001'
    first_video=reading(p,url=alias,kind='metadata')
    with closing(store.connect()) as db,db:
        db.execute("UPDATE qq_reading_subscriptions SET platform='bilibili'")
    first=run(p,cfg)
    assert first['reply'].endswith(first_video['url'])
    delivered(p,first,cfg)
    with closing(store.connect()) as db,db:
        db.execute('UPDATE qq_reading_runs SET url=? WHERE id=?',(VIDEO,first_video['id']))
        previous=dict(db.execute('SELECT * FROM qq_peer_proactive_runs WHERE id=?',(first['id'],)).fetchone())
        assert p.peer_proactive.saved_followup(db,SCOPE,cfg,previous)['url']==alias

    for i in range(1,24):
        reading(p,f'{i:032x}',url=VIDEO,kind='metadata',started_at=p.clock()-i)
    second=reading(p,'f'*32,url=VIDEO+'?p=2',kind='metadata',started_at=p.clock()-120)
    candidates=p.peer_proactive.view(SCOPE,cfg)['share_candidates']
    assert [entry['url'] for entry in candidates]==[second['url']]
    with closing(store.connect()) as db:
        assert p.peer_proactive.reading_source(db,(BOT,'345678901',ROLE))['url']==VIDEO
    q.assert_awaited_once()


@pytest.mark.parametrize('part',[1,2])
def test_proactive_draft_accepts_only_the_selected_video_part_even_with_an_alias(tmp_path,part):
    p,store,q,_,cfg,_=share_ready(tmp_path)
    reading(p,url=VIDEO,kind='metadata')
    with closing(store.connect()) as db,db:
        db.execute("UPDATE qq_reading_subscriptions SET platform='bilibili'")
    alias=VIDEO.replace('www.', '')+f'/?p={part}&spm_id_from=share'
    line='我挺喜欢这个选题。'
    q.return_value=json.dumps({'respond':True,'action':None,'say':line,'translation':f'{line} {alias}。'})
    draft=run(p,cfg)
    if part==1:
        assert draft['state']=='generated' and draft['reply']==f'{line} {VIDEO}。'
    else:
        assert draft['state']=='failed' and not p.peer_proactive.delivery(draft['id'],'sending',cfg)


def test_a_new_link_does_not_repeat_the_same_proactive_comment(tmp_path):
    p,store,q,_,cfg,_=share_ready(tmp_path,idle_minutes=30)
    line='这篇提到先把暗处留出来，我挺喜欢这个做法。'
    q.return_value=json.dumps({'respond':True,'action':None,'say':line,'translation':line})
    first=run(p,cfg)
    assert first['state']=='generated' and first['reply']==line+'\n\n'+ARTICLE
    delivered(p,first,cfg)

    later=p.clock()+3600
    p.clock=lambda:later
    reading(p,'b'*32,url=ARTICLE+'-another',title='画面明暗')
    duplicate=run(p,cfg)
    assert duplicate['state']=='cancelled' and not duplicate['reply']
    assert not p.peer_proactive.delivery(duplicate['id'],'sending',cfg)
    with closing(store.connect()) as db:
        assert db.execute("SELECT count(*) FROM qq_peer_proactive_runs WHERE state='sent'").fetchone()[0]==1


@pytest.mark.parametrize('kind',['article','rss_excerpt'])
def test_rss_reading_can_be_shared_with_its_actual_coverage(tmp_path,kind):
    private, store, model, _, config, _ = share_ready(tmp_path)
    with closing(store.connect()) as db, db:
        db.execute("UPDATE qq_reading_subscriptions SET platform='rss',feed_url='https://example.org/feed.xml'")
    reading(private,kind=kind,url='https://example.org/posts/level')
    result = run(private,config)
    assert result['state'] == 'generated'
    assert result['reply'].endswith('https://example.org/posts/level')
    assert 'rss_excerpt means only text from the feed' in model.call_args.args[0][0]['content']

@pytest.mark.parametrize('changes',[
    {'state':'unavailable'},{'state':'forgotten'},{'scope':BOT+':private:'+PEER},
    {'kind':'unknown'},{'state':'failed'},{'character_id':'kurisu'},
    {'url':'https://127.0.0.1/private'},{'impression':''}])
def test_unread_private_forbidden_or_other_role_notes_are_not_share_candidates(tmp_path,changes):
    p,_,q,_,cfg,_=share_ready(tmp_path);reading(p,**changes)
    with closing(p.store.connect()) as db:assert p.peer_proactive.reading_source(db,SCOPE) is None

@pytest.mark.parametrize('change',['source','interest','settings','pause','topic'])
def test_changes_during_share_generation_prevent_delivery(tmp_path,change):
    p,store,q,_,cfg,_=share_ready(tmp_path)
    async def generate(*args,**kwargs):
        if change=='source':
            with closing(store.connect()) as db,db:db.execute("UPDATE qq_reading_runs SET state='forgotten'")
        elif change=='interest':p.reading.interests.configure(ROLE,revision=1,enabled=False,daily_limit=6)
        elif change=='settings':enable(p,share_reading=False)
        elif change=='pause':store.set_peer_control(BOT,PEER,True,0)
        else:store.new_topic(BOT,PEER,ROLE,0)
        raw=json.dumps({'respond':True,'action':None,'say':'これは面白い。','translation':'这个挺有趣。'})
        return prefer_first_share(raw,kwargs.get('response_schema'))
    q.side_effect=generate;result=run(p,cfg)
    assert result['state']=='cancelled' and not result['reply']
    assert not p.peer_proactive.delivery(result['id'],'sending',cfg)

def test_unworthwhile_reading_is_silent_and_attempt_is_not_retried(tmp_path):
    p,_,q,_,cfg,_=share_ready(tmp_path);q.return_value=json.dumps({'respond':False,'action':None,'say':'','translation':''})
    assert run(p,cfg)['state']=='silent'
    assert run(p,cfg)['state']=='idle' and q.await_count==1

def test_an_unrelated_model_url_is_not_sent_as_a_reading_share(tmp_path):
    p,_,q,_,cfg,_=share_ready(tmp_path)
    q.return_value=json.dumps({'respond':True,'action':None,'say':'いいよ。','translation':'看看 https://other.invalid/guessed'})
    assert run(p,cfg)['state']=='failed'

def test_source_revocation_before_send_cancels_generated_share(tmp_path):
    p,store,_,_,cfg,_=share_ready(tmp_path);result=run(p,cfg)
    with closing(store.connect()) as db,db:db.execute("UPDATE qq_reading_runs SET state='forgotten'")
    assert not p.peer_proactive.delivery(result['id'],'sending',cfg)
    assert p.peer_proactive.view(SCOPE,cfg)['entries'][0]['state']=='cancelled'

def test_reading_from_before_renaming_subscription_is_not_a_share_candidate(tmp_path):
    private,store,query,_,_,_=share_ready(tmp_path)
    old=reading(private,subscription_query='绘画')
    legacy=reading(private,'e'*32,url=ARTICLE+'?legacy=1',interest_topic='城市建造',started_at=private.clock()-120)
    with closing(store.connect()) as db:
        assert private.peer_proactive.reading_source(db,SCOPE)['id']==old['id']
    private.reading.store.change(ROLE,'subscription',id=old['subscription_id'],revision=0,
                                 query='绘画',platform='heybox',enabled=True,interval_minutes=180,daily_limit=1)
    private.reading.store.change(ROLE,'subscription',id=old['subscription_id'],revision=1,
                                 query='城市建造',platform='heybox',enabled=True,interval_minutes=180,daily_limit=1)
    with closing(store.connect()) as db:
        assert private.peer_proactive.reading_source(db,SCOPE) is None
    fresh=reading(private,'b'*32,subscription_query='城市建造',url=ARTICLE+'?city=1')
    with closing(store.connect()) as db:
        assert private.peer_proactive.reading_source(db,SCOPE)['id']==fresh['id']
    assert {row['id'] for row in private.reading.store.view(ROLE)['entries']}=={old['id'],legacy['id'],fresh['id']}
    query.assert_not_awaited()


def test_paused_discovered_interest_is_not_a_share_candidate(tmp_path):
    from test_qq_interests import setup as interest_fixture, answer as reading_answer, decision, tick, TOPIC
    from test_qq_reading import due

    private,store,query,_,config,now,root=interest_fixture(tmp_path)
    query.return_value=reading_answer([decision()])
    assert tick(private,config)['state']=='saved'
    url=ARTICLE+'?explored=1'
    private.web.lookup.return_value={'state':'ready','sources':[{'url':url}]}
    private.reading.reader.read.return_value=page(url=url,text='从这里接着讨论类魂设计。'*12)
    query.return_value=reading_answer()
    due(private.reading.store,root['id'],now)
    assert tick(private,config)['state']=='saved'
    interests=private.reading.interests
    item,=interests.view(ROLE)['items']
    assert item['topic']==TOPIC
    with closing(store.connect()) as db:
        source=db.execute('SELECT id,interest_topic FROM qq_reading_runs WHERE url=?',(url,)).fetchone()
        assert source['interest_topic']==TOPIC
        assert private.peer_proactive.reading_source(db,SCOPE,source['id'])
    interests.set_state(ROLE,item['id'],item['revision'],'paused')
    with closing(store.connect()) as db:
        assert private.peer_proactive.reading_source(db,SCOPE,source['id']) is None
    assert any(row['id']==source['id'] for row in private.reading.store.view(ROLE)['entries'])


def test_paused_interest_subscription_does_not_generate_or_send_a_reading_share(tmp_path):
    p,store,q,_,_,_=share_ready(tmp_path)
    with closing(store.connect()) as db,db:db.execute('UPDATE qq_reading_subscriptions SET enabled=0')
    with closing(store.connect()) as db:assert p.peer_proactive.reading_source(db,SCOPE) is None
    q.assert_not_awaited()

@pytest.mark.parametrize('kind',['metadata','search_excerpt'])
def test_limited_public_evidence_can_be_recommended_without_claiming_full_viewing(tmp_path,kind):
    p,_,q,_,cfg,_=share_ready(tmp_path);reading(p,kind=kind)
    result=run(p,cfg)
    assert result['state']=='generated' and result['reply'].endswith(ARTICLE)
    prompt=q.call_args.args[0][0]['content']
    assert 'ONLY title/description' in prompt and 'ONLY\nsearch snippets' in prompt

def test_new_reading_obeys_combined_daily_budget_and_reading_share_is_not_retried_after_restart(tmp_path):
    from server.qq_peer_proactive import QQPeerProactive
    p,store,q,_,cfg,_=share_ready(tmp_path);enable(p,share_reading=True,daily_limit=1)
    first=run(p,cfg);delivered(p,first,cfg)
    old=p.clock();p.clock=lambda:old+4*3600
    reading(p,'b'*32,url=ARTICLE+'/')
    p.peer_proactive=QQPeerProactive(p)
    with closing(store.connect()) as db:assert p.peer_proactive.reading_source(db,SCOPE) is None
    reading(p,'c'*32,url=ARTICLE+'-another')
    assert p.peer_proactive.view(SCOPE,cfg)['reason']=='daily_budget'
    assert run(p,cfg)['state']=='idle' and q.await_count==1

@pytest.mark.parametrize('group',[False,True])
def test_reading_diagnostics_and_saved_note_receipt_stay_out_of_chat(tmp_path,group):
    if group:
        channel,p,q,_,_,cfg,_=setup(tmp_path);cfg.update(group_auto_web=True,group_receive_images=True);make=event
    else:
        p,_,q,_,cfg,_=enabled(tmp_path);channel=p;make=message
    p.reading.store.change(ROLE,'memory',enabled=True,revision=0)
    p.reading.reader.read=AsyncMock(return_value=page(image_count=24,image_indices=list(range(1,25)),images_read=True))
    q.return_value=reply(reading_note='这篇文章介绍构图。')
    result=asyncio.run(channel.reply(make(text=ARTICLE),cfg))
    assert q.await_count==1
    assert result['reply']=='查到了公开更新。'
    record=channel.store.turn(result['id'])
    assert '全部24张' in json.loads(record['search_sources'])[0]['reading_details']
    assert json.loads(record['search_sources'])[0]['reading_note_saved'] is True
    assert p.reading.store.view(ROLE)['entries'][0]['impression'].endswith('这篇文章介绍构图。')
