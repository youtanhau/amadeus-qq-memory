import asyncio,json,base64,io,zipfile
from contextlib import closing
from unittest.mock import AsyncMock
import pytest
from test_qq_channel import fixture,message,BOT,PEER
from test_qq_episodes import seed,SCOPE,ROLE
from test_qq_groups import setup,event,sent,GROUP
from server.qq_document_parser import extract,parse_file


def proposed(q,title='装备结论'):
 value=json.loads(q.return_value);value['auto_archive']={'title':title,'summary':'用户确认了长剑与防御路线，细节仍待讨论。'};q.return_value=json.dumps(value,ensure_ascii=False)


def test_auto_archive_default_off_and_enable_skips_existing_history(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path)
 for i in range(8):seed(p,str(80+i))
 p.auto_archives.configure(SCOPE,0,True,4,2)
 r=asyncio.run(p.reply(message(),cfg));assert 'auto_archive' not in q.call_args.kwargs['response_schema']['properties'];assert not p.topic_archives.view(SCOPE)['entries'];assert q.await_count==1


def test_auto_archive_one_call_saves_only_after_delivery_and_never_selects(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);p.auto_archives.configure(SCOPE,0,True,4,2)
 for i in range(4):seed(p,str(80+i))
 proposed(q);r=asyncio.run(p.reply(message(),cfg));assert q.await_count==1 and not p.topic_archives.view(SCOPE)['entries']
 p.auto_archives.delivered(r['id']);assert not p.topic_archives.view(SCOPE)['entries']
 store.delivery(r['id'],'sending');store.delivery(r['id'],'sent','1100');p.auto_archives.delivered(r['id']);p.auto_archives.delivered(r['id'])
 v=p.topic_archives.view(SCOPE);assert len(v['entries'])==1 and v['entries'][0]['origin']=='automatic' and v['active_state']=='none';assert len(v['entries'][0]['source_ids'])==5


def test_auto_archive_off_before_ack_cancels_pending_draft(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);p.auto_archives.configure(SCOPE,0,True,4,2)
 for i in range(4):seed(p,str(80+i))
 proposed(q);r=asyncio.run(p.reply(message(),cfg));p.auto_archives.configure(SCOPE,1,False,4,2);store.delivery(r['id'],'sending');store.delivery(r['id'],'sent','1100');p.auto_archives.delivered(r['id'])
 assert not p.topic_archives.view(SCOPE)['entries'] and p.auto_archives.view(SCOPE)['today_attempts']==1


def rolling_reply(private, query, config, mid, text, *, summary=None):
    def respond(_messages, *, response_schema, **_options):
        value = dict.fromkeys(response_schema['required'])
        value.update(say='嗯，就按这个思路继续。', translation='嗯，就按这个思路继续。')
        if summary:
            assert 'auto_archive' in value
            value['auto_archive'] = {'title': '论文讨论', 'summary': summary}
        return json.dumps(value, ensure_ascii=False)
    query.side_effect = respond
    return asyncio.run(private.reply(message(mid, text), config))


def send_rolling(private, store, result):
    assert result['state'] == 'generated'
    assert store.delivery(result['id'], 'sending')
    assert store.delivery(result['id'], 'sent', '2000')
    private.auto_archives.delivered(result['id'])


def test_private_continuity_rolls_existing_summary_forward_and_ends_with_new_topic(tmp_path):
    from server.qq_auto_archives import CONTINUITY_CONTEXT

    private, store, query, _, _, config = fixture(tmp_path)
    config['context_turns'] = 2
    private.auto_archives.configure(SCOPE, 0, True, 4, 3, continuity=True)
    for i in range(4):
        seed(private, str(80+i))
    first = 'PIR 在这份论文中指私有信息检索，当前疑问是客户端能否验证结果。'
    draft = rolling_reply(private, query, config, '100', '先核对论文术语。', summary=first)
    assert not private.topic_archives.view(SCOPE)['entries']
    send_rolling(private, store, draft)
    for i in range(4):
        seed(private, str(101+i), text=f'新的论文进度 {i}')

    revised = 'PIR 指私有信息检索。双方已经澄清客户端验证的含义，接下来比较两个假设。'
    draft = rolling_reply(private, query, config, '105', '我们再比一下假设。', summary=revised)
    system = query.call_args.args[0][0]['content']
    assert CONTINUITY_CONTEXT in system and first in system
    assert 'Remove superseded assumptions' in system
    assert query.await_count == 2
    send_rolling(private, store, draft)

    followup = rolling_reply(private, query, config, '106', '刚才那个方案呢？')
    messages = query.call_args.args[0]
    assert revised in messages[0]['content'] and first not in messages[0]['content']
    assert any('我们再比一下假设' in row['content'] for row in messages[1:-1])
    send_rolling(private, store, followup)
    other = '111111111'
    config['allowed_users'].append(other)
    private.auto_archives.configure(('private', BOT, other, ROLE), 0, True, 4, 2, continuity=True)
    result = asyncio.run(private.reply({**message('107', '那个方案呢？'), 'user_id': other}, config))
    assert CONTINUITY_CONTEXT not in query.call_args.args[0][0]['content']
    send_rolling(private, store, result)

    store.new_topic(BOT, PEER, ROLE, 0)
    rolling_reply(private, query, config, '108', '换个话题，聊游戏。')
    assert CONTINUITY_CONTEXT not in query.call_args.args[0][0]['content']
    assert len(private.topic_archives.view(SCOPE)['entries']) == 2


def test_private_continuity_respects_manual_choice_and_rechecks_older_sources(tmp_path):
    from server.qq_auto_archives import CONTINUITY_CONTEXT
    from test_qq_topic_archives import add, use

    private, store, query, _, _, config = fixture(tmp_path)
    private.auto_archives.configure(SCOPE, 0, True, 4, 3, continuity=True)
    sources = [seed(private, str(80+i)) for i in range(4)]
    first = rolling_reply(private, query, config, '100', '明确目前主题。', summary='旧结论来自这批对话。')
    send_rolling(private, store, first)
    for i in range(4):
        seed(private, str(101+i))
    second = rolling_reply(private, query, config, '105', '继续这个主题。', summary='沿着旧结论补上了新问题。')
    send_rolling(private, store, second)

    manual = add(private, store.turn(second['id']), summary='这是手动选择的内容。')
    use(private, manual)
    reply = rolling_reply(private, query, config, '106', '好，跟着这份。')
    system = query.call_args.args[0][0]['content']
    assert manual['summary'] in system and CONTINUITY_CONTEXT not in system
    send_rolling(private, store, reply)
    view = private.topic_archives.view(SCOPE)
    private.topic_archives.change(SCOPE, view['revision'], 'deactivate')

    async def invalidate(messages, **_options):
        assert '沿着旧结论补上了新问题。' in messages[0]['content']
        private.episodes.change(SCOPE, 0, 'exclude', id=sources[0]['id'], excluded=True)
        return json.dumps({'action': None, 'say': '收到。', 'translation': '收到。'}, ensure_ascii=False)

    query.side_effect = invalidate
    reply = asyncio.run(private.reply(message('107', '我们继续。'), config))
    assert reply['state']=='cancelled' and not reply['reply']
    entries = private.topic_archives.view(SCOPE)['entries']
    assert not any(item['usable'] for item in entries if item['origin']=='automatic')
    rolling_reply(private, query, config, '108', '聊点别的吧。')
    assert CONTINUITY_CONTEXT not in query.call_args.args[0][0]['content']


def test_usage_counts_requests_without_retaining_messages_or_tokens(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);asyncio.run(p.reply(message(text='测试私密字符串_xyz'),cfg));v=p.usage.view()
 assert v['totals']['calls']==1 and v['totals']['returned']==1 and v['totals']['input_chars']>0 and v['actual_tokens'] is None
 with closing(store.connect()) as db:
  row=dict(db.execute('SELECT * FROM qq_model_calls').fetchone());assert '测试私密字符串_xyz' not in json.dumps(row,ensure_ascii=False)
 assert p.usage.view(kind='group')['totals']['calls']==0


def test_docx_paragraphs_and_external_links_not_executed():
 b=io.BytesIO()
 with zipfile.ZipFile(b,'w') as z:z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>装备笔记</w:t></w:r></w:p><w:p><w:r><w:t>长剑需要防御</w:t></w:r></w:p></w:body></w:document>')
 v=extract('笔记.docx',b.getvalue());assert v['locations'][1]['label']=='DOCX第2段' and '长剑' in v['text']

@pytest.mark.parametrize('name,raw',[('../x.pdf',b'%PDF-1'),('x.pdf',b'not pdf'),('x.docx',b'not zip'),('x.txt',b'\xff\xfe'),('x.exe',b'hello')])
def test_document_invalid_inputs_rejected(name,raw):
 with pytest.raises(ValueError):extract(name,raw)

from pathlib import Path
from server.qq_plugins import validate
from test_qq_auto_web import plan,reply
from test_qq_episodes import Encoder
FIXTURES=Path(__file__).resolve().parents[2]/'qq-selected-fixtures'
MANIFEST={'id':'length_units','version':1,'name':'长度换算','description':'用户请求换算长度时使用。','mode':'convert','config':{'units':{'cm':.01,'m':1,'km':1000}}}
INFO={'id':'synthetic_file_123','name':'synthetic-notes.docx','size':600,'hash':''}


def test_pdf_pages_and_real_worker_docx_extract():
 v=parse_file('synthetic-guide.pdf',base64.b64encode((FIXTURES/'synthetic-guide.pdf').read_bytes()).decode())
 assert v['pdf_pages']==2 and v['locations'][0]['label']=='PDF第1页' and v['locations'][1]['label']=='PDF第2页' and '20 energy' in v['text']


def test_qq_file_default_off_no_download_no_model(tmp_path,monkeypatch):
 p,store,q,_,_,cfg=fixture(tmp_path);fetcher=__import__('unittest.mock',fromlist=['Mock']).Mock(side_effect=AssertionError('no download'));monkeypatch.setattr('server.qq_documents.fetch',fetcher)
 r=asyncio.run(p.reply({**message(),'file_info':INFO},cfg));assert r['state']=='files_disabled';q.assert_not_awaited();fetcher.assert_not_called()


def test_qq_file_one_call_current_text_not_stored_and_dedup(tmp_path,monkeypatch):
 p,store,q,_,_,cfg=fixture(tmp_path);p.documents.configure(SCOPE,0,True,False);calls=[]
 monkeypatch.setattr('server.qq_documents.fetch',lambda *a,**k:calls.append(a[0]['id']) or (FIXTURES/'synthetic-notes.docx').read_bytes())
 value={**message(text='总结这份文件'),'file_info':INFO};r=asyncio.run(p.reply(value,cfg));assert r['reply'] and q.await_count==1 and calls==[INFO['id']]
 assert 'Synthetic private phrase' in q.call_args.args[0][-1]['content'] and 'DOCX第1段' in q.call_args.args[0][-1]['content']
 assert asyncio.run(p.reply(value,cfg))['duplicate'] and q.await_count==1 and len(calls)==1
 assert b'Synthetic private phrase' not in store.path.read_bytes() and INFO['id'] not in store.path.read_bytes().decode('latin1')
 with pytest.raises(ValueError):asyncio.run(p.reply(value|{'file_info':INFO|{'name':'different.docx'}},cfg))
 assert not p.episodes.candidates(SCOPE)


def test_qq_document_optional_knowledge_keeps_locations_without_enabling_recall(tmp_path,monkeypatch):
 p,store,q,_,_,cfg=fixture(tmp_path);p.documents.configure(SCOPE,0,True,True);monkeypatch.setattr('server.qq_documents.fetch',lambda *a,**k:(FIXTURES/'synthetic-notes.docx').read_bytes())
 asyncio.run(p.reply({**message(),'file_info':INFO},cfg));docs=p.knowledge.documents(SCOPE);assert len(docs)==1 and not p.knowledge.settings(SCOPE)['enabled']
 assert 'DOCX第1段' in docs[0]['locations'];p.knowledge.encoder=Encoder();p.knowledge.change(SCOPE,1,'configure',enabled=True);result=p.knowledge.search(SCOPE,'blue sword');assert 'DOCX第1段' in result['entries'][0]['location']


def test_file_revoke_during_reply_cancels_before_generation_is_published(tmp_path,monkeypatch):
 p,store,q,_,_,cfg=fixture(tmp_path);p.documents.configure(SCOPE,0,True,False);monkeypatch.setattr('server.qq_documents.fetch',lambda *a,**k:(FIXTURES/'synthetic-notes.docx').read_bytes());normal=q.return_value
 async def answer(*a,**k):p.documents.configure(SCOPE,1,False,False);return normal
 q.side_effect=answer;r=asyncio.run(p.reply({**message(),'file_info':INFO},cfg));assert r['state']=='cancelled' and not r['reply']


def test_file_caption_does_not_execute_local_new_topic_command(tmp_path,monkeypatch):
 p,store,q,_,_,cfg=fixture(tmp_path);p.documents.configure(SCOPE,0,True,False);monkeypatch.setattr('server.qq_documents.fetch',lambda *a,**k:(FIXTURES/'synthetic-notes.docx').read_bytes())
 r=asyncio.run(p.reply({**message(text='/新话题'),'file_info':INFO},cfg));assert r.get('kind')=='chat' and store.topic(BOT,PEER,ROLE)['revision']==0


def test_group_file_receives_in_own_scope_once(tmp_path,monkeypatch):
 group,p,q,_,_,cfg,_=setup(tmp_path);scope=('group',BOT,GROUP,ROLE);p.documents.configure(scope,0,True,False);monkeypatch.setattr('server.qq_documents.fetch',lambda *a,**k:(FIXTURES/'synthetic-notes.docx').read_bytes())
 r=asyncio.run(group.reply({**event(text='请读文件'),'file_info':INFO},cfg));assert r['reply'] and q.await_count==1 and 'Synthetic private phrase' in q.call_args.args[0][-1]['content']
 assert not p.documents.settings(SCOPE)['receive']


def test_plugin_install_default_off_and_scoped_enable_one_tool_one_final(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);p.plugins.install(MANIFEST);assert not p.plugins.offer(SCOPE)
 p.plugins.configure(SCOPE,0,['length_units']);assert not p.plugins.offer(('private',BOT,'222222222',ROLE))
 final='1500 米就是 1.5 公里。'
 q.side_effect=[plan('plugin_length_units','{"amount":1500,"from":"m","to":"km"}'),reply(translation=final)]
 r=asyncio.run(p.reply(message(text='1500米换算公里'),cfg));assert q.await_count==2 and r['reply']==final and '1.5 km' in q.call_args.args[0][-1]['content']
 assert p.usage.view()['totals']['calls']==2


def test_plugin_uninstall_reinstall_does_not_inherit_old_enabled_ids(tmp_path):
 p,*_=fixture(tmp_path);p.plugins.install(MANIFEST);p.plugins.configure(SCOPE,0,['length_units']);package=p.plugins.packages()[0];p.plugins.uninstall(package['id'],package['digest']);p.plugins.install(MANIFEST)
 assert p.plugins.settings(SCOPE)['enabled_ids']==[] and not p.plugins.offer(SCOPE)

@pytest.mark.parametrize('change',[{'id':'../bad'},{'mode':'python'},{'config':{'units':{'m':0,'km':1000}}},{'extra':'code'},{'version':True}])
def test_bad_plugin_packages_rejected(tmp_path,change):
 p,*_=fixture(tmp_path)
 with pytest.raises(ValueError):p.plugins.install(MANIFEST|change)
 assert not p.plugins.packages()

@pytest.mark.parametrize('url',['http://example.com/a','https://127.0.0.1/a','https://localhost/a','https://example.com:8443/a','https://user:secret@example.com/a'])
def test_http_plugin_rejects_private_credentialed_or_non_https_endpoint(tmp_path,url):
 p,*_=fixture(tmp_path)
 with pytest.raises(ValueError):p.plugins.install(MANIFEST|{'mode':'http_json','config':{'url':url,'parameters':['q'],'fields':{'结果':'data.value'}}})


def test_plugin_network_permission_is_independent_and_revoke_clears_grants(tmp_path,monkeypatch):
 p,*_=fixture(tmp_path);manifest=MANIFEST|{'mode':'http_json','config':{'url':'https://example.com/api','parameters':['q'],'fields':{'结果':'data.value'}}};p.plugins.install(manifest)
 with pytest.raises(ValueError):p.plugins.configure(SCOPE,0,['length_units'])
 package=p.plugins.packages()[0];p.plugins.permission(package['id'],package['digest'],True);p.plugins.configure(SCOPE,0,['length_units']);monkeypatch.setattr('server.qq_plugins.http_execute',lambda cfg,value:{'结果':'模拟公开结果'})
 result=asyncio.run(p.plugins.execute(SCOPE,p.plugins.offer(SCOPE),'plugin_length_units','{"q":"test"}'));assert result['state']=='ready'
 p.plugins.permission(package['id'],package['digest'],False);assert p.plugins.settings(SCOPE)['enabled_ids']==[]

from test_qq_channel import console_fixture
import httpx,sqlite3
from server.qq_auto_archives import QQAutoArchives


def test_group_auto_archive_after_ack_only_without_extra_generation(tmp_path):
 from test_qq_topic_archives import answer_group_schema
 group,p,q,_,_,cfg,_=setup(tmp_path);answer_group_schema(q);scope=('group',BOT,GROUP,ROLE);p.auto_archives.configure(scope,0,True,4,2)
 for i in range(4):
  r=asyncio.run(group.reply(event(str(80+i)),cfg));sent(group,r,str(1080+i))
 proposed(q);r=asyncio.run(group.reply(event('100'),cfg));assert q.await_count==5 and not p.topic_archives.view(scope,group=group)['entries'];sent(group,r,'1100');p.auto_archives.delivered(r['id'],group=group)
 assert len(p.topic_archives.view(scope,group=group)['entries'])==1 and p.topic_archives.view(scope,group=group)['active_state']=='none'


def test_auto_archive_decline_daily_cap_and_restart_do_not_retry(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);p.auto_archives.configure(SCOPE,0,True,4,1)
 for i in range(4):seed(p,str(80+i))
 normal=q.return_value;value=json.loads(normal);value['auto_archive']=None;q.return_value=json.dumps(value);r=asyncio.run(p.reply(message(),cfg));store.delivery(r['id'],'sending');store.delivery(r['id'],'sent','1100')
 assert QQAutoArchives(p).view(SCOPE)['today_attempts']==1
 for i in range(4):seed(p,str(110+i))
 q.return_value=normal;asyncio.run(p.reply(message('120'),cfg));assert 'auto_archive' not in q.call_args.kwargs['response_schema']['properties'] and len(p.topic_archives.view(SCOPE)['entries'])==0


def test_proposal_storage_failure_does_not_hide_normal_reply(tmp_path,monkeypatch):
 p,store,q,_,_,cfg=fixture(tmp_path);p.auto_archives.configure(SCOPE,0,True,4,1)
 for i in range(4):seed(p,str(80+i))
 proposed(q)
 def fail(*a,**k):raise sqlite3.OperationalError('synthetic storage failure')
 monkeypatch.setattr(p.auto_archives,'_stage',fail);r=asyncio.run(p.reply(message(),cfg));assert r['reply'] and r['state']=='generated'


def test_usage_failure_records_attempt_and_no_false_return(tmp_path):
 p,store,q,_,_,cfg=fixture(tmp_path);q.side_effect=RuntimeError('synthetic provider failure')
 with pytest.raises(RuntimeError):asyncio.run(p.reply(message(),cfg))
 v=p.usage.view();assert v['totals']['calls']==1 and v['totals']['failed']==1 and v['totals']['returned']==0


def test_group_file_without_mention_obeys_opt_in_and_preserves_other_chat_rules(tmp_path,monkeypatch):
 group,p,q,_,_,cfg,_=setup(tmp_path);scope=('group',BOT,GROUP,ROLE);p.documents.configure(scope,0,True,False);monkeypatch.setattr('server.qq_documents.fetch',lambda *a,**k:(FIXTURES/'synthetic-notes.docx').read_bytes());value=json.loads(q.return_value);value['respond']=True;q.return_value=json.dumps(value)
 r=asyncio.run(group.reply({**event(text='请总结这个文件',mentioned=False),'file_info':INFO},cfg));assert r['reply'] and q.await_count==1,r


def test_admin_file_import_plugin_install_and_usage_auth_are_local_and_scoped(tmp_path):
 app,store,q,_,cfg,_,_=console_fixture(tmp_path)
 async def run():
  async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',1)),base_url='http://127.0.0.1') as c:
   for route in [f'/qq/plugins?bot_id={BOT}&user_id={PEER}','/qq/model-usage?days=7']:
    assert (await c.get(route)).status_code==401;c.headers['Authorization']='Bearer '+cfg['token'];assert (await c.get(route)).status_code==401;c.headers.pop('Authorization',None)
   c.headers['Authorization']='Bearer '+cfg['console_token'];base={'bot_id':BOT,'user_id':PEER,'character_id':ROLE}
   assert (await c.post('/qq/plugins',json=base|{'operation':'install','manifest':MANIFEST,'network':False})).status_code==200
   assert (await c.post('/qq/plugins',json=base|{'operation':'configure','revision':0,'enabled_ids':['length_units']})).json()['enabled_ids']==['length_units']
   body=base|{'operation':'import_file','revision':0,'title':'合成PDF','filename':'synthetic-guide.pdf','data':base64.b64encode((FIXTURES/'synthetic-guide.pdf').read_bytes()).decode()}
   result=await c.post('/qq/knowledge',json=body);assert result.status_code==200 and len(result.json()['documents'])==1 and not result.json()['enabled']
   assert (await c.post('/qq/knowledge',json=base|{'operation':'file_configure','revision':0,'receive':True,'save':False})).json()['file_settings']['receive']
   assert (await c.post('/qq/knowledge',json=body|{'_locations':[]})).status_code==400
   assert (await c.get('/qq/model-usage?days=7')).json()['totals']['calls']==0
   assert (await c.get('/qq/model-usage?days=999')).status_code==400
 asyncio.run(run());q.assert_not_awaited()
