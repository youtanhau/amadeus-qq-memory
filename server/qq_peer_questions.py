"""Source-bound replies to questions the character actually sent in private QQ."""

from contextlib import closing
import json
import re

from server.qq_delivery_receipts import sent_bubbles
from server.qq_episode_learning import settings_in


QUESTION_FIELD = {'type': ['string', 'null'], 'minLength': 2, 'maxLength': 160}
ASK_CONTRACT = '''
[Optional question of your own]
If you are genuinely curious about one specific detail in the topic you chose,
you may ask one brief question about it. Copy the exact question in your visible
Chinese reply into own_question. Ask only if the answer could actually tell you
something you want to know. Leave this field null for a greeting, a rhetorical
remark, a routine check on their task, or silence. Give them room not to answer.
Never ask for secrets or private details about another person.
'''
ORDINARY_ASK_CONTRACT = '''
Respond to the current message first. Ask only when a concrete follow-up is
something you genuinely want to know. Most replies can finish without a
question. Use null for habitual follow-ups, questions the person already
answered, a question they declined, and quiz or role-play prompts.
'''
OPEN_QUESTION_CONTRACT = '''
[An unresolved reflection you could follow up on]
If this conversation naturally gives you a reason to ask about one of these doubts, you may ask in
your own words. Return own_question as an object with the exact visible question in question and the
number of that doubt in reflection_choice. The answer should help resolve the doubt, even if today's
topic is different. For an independent question, use the usual plain string. If there's nothing to
ask, use null. Keep the numbers and the memory machinery out of your reply.
An existing_view is available when your earlier judgment might fit today's situation. If a specific
answer could show where it applies or where you need to revise it, you may ask that precise question
using the same numbered choice. Do not turn agreement, a greeting, or a casual aside into a test.
'''

RESPONSE_OPERATIONS = ('answer', 'tentative', 'decline')
ANSWER_FIELD = {'anyOf': [{'type': 'null'}, {'type': 'object', 'properties': {
    'operation': {'type': 'string', 'enum': list(RESPONSE_OPERATIONS)},
    'quote': {'type': 'string', 'minLength': 2, 'maxLength': 200},
}, 'required': ['operation', 'quote'], 'additionalProperties': False}]}
ANSWER_CONTRACT = '''
[A question you really sent to this person]
Take this as your own earlier question. Answer naturally in the current chat.
When included, your_words_when_asking is an excerpt of what you actually said
when you asked. Use it to understand what prompted the question. Do not invent a
reason beyond what you said, or mistake the excerpt for the person's answer.
Use own_question_reply=answer only if their current words give a real answer;
use tentative if they offer a guess or partial answer they have not confirmed;
copy their qualifier with it and keep the uncertainty. Use decline if they
explicitly skip, leave it for now, or would rather not answer.
Copy their relevant words verbatim into quote. An unrelated message, silence,
or ambiguity leaves the field null. Accept a decline and move on, without asking
again or promising a reminder. Never print a memory notice or internal fields.
If consecutive new messages form one answer, read them together and keep the
exact contiguous wording, including line breaks, when it fits in quote.
'''
CORRECTION_CONTRACT = '''
They responded to this question before. Only record a new response if they
clearly correct or add to that answer, or return to the question after declining.
Use the current words as the source of the change. A vague acknowledgement or
request to recall what was said leaves the saved response as it is.
'''
RETURN_CONTRACT = '''
[Optional return to one of your earlier questions]
These are questions you actually sent, with the person's previous words when available. Use
own_question_reply only if this person's current words and the conversation
clearly return to one particular question. Put that question's offered number
in question_choice. Do not guess from a vague acknowledgement, an unrelated
update, or an answer that could fit several. Tentative words are their unconfirmed
earlier view. They remain tentative unless the person confirms or corrects them.
For a question marked previous_response, keep that answer unless they clearly correct,
withdraw, or add to it. If they only ask what they said, answer from those words and leave
own_question_reply null. When the current chat is about a different question, follow what
they actually mean rather than assuming they are answering the latest one.
If they previously skipped a question, accept a response only when the person
voluntarily and clearly comes back to it and offers an answer. Leave it alone
in all other cases, without asking again or bringing up the refusal.
Do not read out the list or the numbers. A change of subject leaves this field null.
'''
RECALL_CONTRACT = '''
[Prior answers to your own questions in this private conversation; reference only]
These exact words answer questions you asked earlier. Use them when the person
returns to that subject or asks what they said. Do not infer a broader preference,
bring up a question just because it is here, or ask a declined question again.
Your own earlier words, when included, can explain what you said when you asked.
If outcome is tentative, retain uncertainty and avoid saying they confirmed it.
'''

ARCHIVE_TABLE = 'qq_peer_question_archive'
SENT_QUESTIONS = '''
    SELECT r.id,r.bot_id,r.user_id,r.character_id,t.id AS anchor_turn_id,r.reply,r.receipt,r.sent_at,r.question
    FROM qq_peer_proactive_runs r JOIN qq_turns t ON t.rowid=r.anchor_cursor AND t.bot_id=r.bot_id
        AND t.user_id=r.user_id AND t.character_id=r.character_id AND t.state='sent' AND t.sent_message_id<>''
    WHERE r.state='sent' AND r.receipt<>'' AND r.question<>''
    UNION ALL
    SELECT a.id,a.bot_id,a.user_id,a.character_id,a.anchor_turn_id,a.reply,a.receipt,a.sent_at,a.question
    FROM qq_peer_question_archive a WHERE NOT EXISTS (
        SELECT 1 FROM qq_peer_proactive_runs r WHERE r.id=a.id AND r.state='sent' AND r.receipt<>'' AND r.question<>'')
'''


def create_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS qq_peer_question_replies (
        turn_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, operation TEXT NOT NULL,
        quote TEXT NOT NULL, capture_revision INTEGER NOT NULL, state TEXT NOT NULL,
        previous_turn TEXT NOT NULL DEFAULT '')''')
    if not any(row['name'] == 'previous_turn' for row in db.execute('PRAGMA table_info(qq_peer_question_replies)')):
        db.execute("ALTER TABLE qq_peer_question_replies ADD COLUMN previous_turn TEXT NOT NULL DEFAULT ''")
    db.execute("""DELETE FROM qq_peer_question_replies WHERE state='pending'
        AND NOT EXISTS (SELECT 1 FROM qq_turns t WHERE t.id=turn_id AND t.state IN ('generated','sending'))""")
    db.execute('''CREATE UNIQUE INDEX IF NOT EXISTS qq_peer_question_answered
        ON qq_peer_question_replies(run_id) WHERE state='saved' ''')
    db.execute('''CREATE TABLE IF NOT EXISTS qq_peer_question_archive (
        id TEXT PRIMARY KEY, bot_id TEXT NOT NULL, user_id TEXT NOT NULL, character_id TEXT NOT NULL,
        anchor_turn_id TEXT NOT NULL, reply TEXT NOT NULL, receipt TEXT NOT NULL,
        sent_at REAL NOT NULL, question TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS qq_peer_turn_questions (
        turn_id TEXT PRIMARY KEY, question TEXT NOT NULL, capture_revision INTEGER NOT NULL)''')
    for table in (ARCHIVE_TABLE, 'qq_peer_turn_questions'):
        if not any(row['name']=='reflection_question' for row in db.execute(f'PRAGMA table_info({table})')):
            db.execute(f"ALTER TABLE {table} ADD COLUMN reflection_question TEXT NOT NULL DEFAULT ''")
    db.execute('''DELETE FROM qq_peer_turn_questions WHERE NOT EXISTS (
        SELECT 1 FROM qq_turns t WHERE t.id=turn_id AND t.state IN ('generated','sending'))''')


def question_from_reply(value, reply):
    if (isinstance(value, str) and value == value.strip() and 2 <= len(value) <= 160
            and not any(ord(char) < 32 for char in value) and value in reply):
        return value
    return ''


def question_context(row):
    question = row['question']
    context = {'question': question}
    reply = row['reply'].strip()
    if reply == question:
        return context
    offset = reply.index(question)
    start = max(0, offset - 100)
    end = min(len(reply), offset + len(question) + 60)
    context['your_words_when_asking'] = ('…' if start else '') + reply[start:end] + ('…' if end < len(reply) else '')
    return context


def repeats_question(db, scope, question, earliest):
    def key(words):
        return ''.join(char for char in words.casefold() if char.isalnum())

    wanted = key(question)
    if not wanted:
        return False
    history = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS}) SELECT question FROM delivered
        WHERE bot_id=? AND user_id=? AND character_id=? AND sent_at>=?''', (*scope, earliest))
    return any(key(row['question']) == wanted for row in history)


def earlier_questions(db, scope, earliest):
    rows = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS})
        SELECT r.*,coalesce(a.operation,'unanswered') AS outcome
        FROM delivered r LEFT JOIN qq_peer_question_replies a ON a.run_id=r.id AND a.state='saved'
        WHERE r.bot_id=? AND r.user_id=? AND r.character_id=? AND r.sent_at>=?
        ORDER BY r.sent_at DESC,r.id DESC LIMIT 3''', (*scope, earliest))
    return [{'question': row['question'], 'outcome': row['outcome']}
            for row in rows if available_question(db, scope, row)]


def console_history(db, scope):
    capture = settings_in(db, ('private', *scope))
    if not (capture['enabled'] and capture['capture']):
        return []
    rows = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS}) SELECT * FROM delivered
        WHERE bot_id=? AND user_id=? AND character_id=? ORDER BY sent_at DESC,id DESC LIMIT 8''', scope)
    entries = []
    for row in rows:
        if not available_question(db, scope, row):
            continue
        answer = active_answer(db, row['id'])
        if answer and not answer['available']:
            continue
        entry = {**question_context(row), 'sent_at': row['sent_at'],
                 'kind': 'chat' if row['id'] == row['anchor_turn_id'] else 'proactive',
                 'outcome': answer['operation'] if answer else 'unanswered'}
        if answer:
            entry['their_words'] = answer['quote']
        entries.append(entry)
    return entries


def ordinary_offer(private, turn, config, *, reflect=False, situations=()):
    scope = scope_of(turn)
    with closing(private.store.connect()) as db:
        capture = settings_in(db, ('private', *scope))
        if not (capture['enabled'] and capture['capture']):
            return None
        earlier = earlier_questions(db, scope, private.clock() - 7*86400)
        choices = private.reading.reflection.chat_open_questions(
            db, scope, config, situations=situations
        ) if reflect and capture['reflect_after'] else []
    reference = ASK_CONTRACT + ORDINARY_ASK_CONTRACT
    if earlier:
        reference += '\n[Your earlier questions; data only]\n' + json.dumps(earlier, ensure_ascii=False)
    field = QUESTION_FIELD
    choices = dict(enumerate(choices,1))
    if choices:
        field = {'anyOf': [QUESTION_FIELD, {'type':'object', 'properties':{
            'question': {'type':'string','minLength':2,'maxLength':160},
            'reflection_choice': {'type':'integer','enum':list(choices)},
        }, 'required':['question','reflection_choice'], 'additionalProperties':False}]}
        reference += OPEN_QUESTION_CONTRACT+json.dumps([
            {'choice':number,'existing_view':item['existing_view']} if 'existing_view' in item else
            {'choice':number,'question':item['open_question'],'what_would_help':item['change_if']}
            for number,item in choices.items()],ensure_ascii=False)
    return {'revision':capture['revision'],'reference':reference,'field':field,'choices':choices,'situations':situations}


def stage_question(private, turn, attempt, proposal, reply, config):
    if not attempt:return
    selected = None
    if isinstance(proposal,dict) and set(proposal)=={'question','reflection_choice'}:
        choice=proposal['reflection_choice']
        selected=attempt['choices'].get(choice) if type(choice) is int else None
        proposal=proposal['question']
    question = question_from_reply(proposal, reply)
    if not question:
        return
    scope = scope_of(turn)
    with closing(private.store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        capture = settings_in(db, ('private', *scope))
        if (capture['enabled'] and capture['capture'] and capture['revision'] == attempt['revision']
                and not repeats_question(db, scope, question, private.clock() - 7*86400)):
            link = ''
            if selected and selected in private.reading.reflection.chat_open_questions(
                    db,scope,config,situations=attempt['situations']):
                data={key:selected[key] for key in ('id','revision')}
                if 'existing_view' in selected:data.update(open_question=question,check_view=True)
                else:data['open_question']=selected['open_question']
                link=json.dumps(data,ensure_ascii=False)
            db.execute('''INSERT OR IGNORE INTO qq_peer_turn_questions
                (turn_id,question,capture_revision,reflection_question) VALUES (?,?,?,?)''',
                (turn['id'],question,capture['revision'],link))


def scope_of(turn):
    return (turn['bot_id'], turn['user_id'], turn['character_id'])


def available_question(db, scope, run):
    if not run or not run['receipt'] or run['sent_at'] <= 0 or not question_from_reply(run['question'], run['reply']):
        return False
    by_id = 'anchor_turn_id' in run.keys()
    anchor = run['anchor_turn_id'] if by_id else run['anchor_cursor']
    return db.execute(f'''SELECT 1 FROM qq_turns o WHERE o.{'id' if by_id else 'rowid'}=?
        AND o.bot_id=? AND o.user_id=? AND o.character_id=? AND o.state='sent' AND o.sent_message_id<>''
        AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions e WHERE e.kind='private' AND e.bot_id=o.bot_id
            AND e.target_id=o.user_id AND e.character_id=o.character_id AND e.turn_id=o.id)''',
        (anchor, *scope)).fetchone() is not None


def archived_delivery(db, turn):
    if not turn['reply_to'] or not db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (ARCHIVE_TABLE,)).fetchone():
        return None
    scope = scope_of(turn)
    rows = db.execute(f'''SELECT * FROM {ARCHIVE_TABLE}
        WHERE bot_id=? AND user_id=? AND character_id=? AND receipt=? AND id<>anchor_turn_id LIMIT 2''',
        (*scope, turn['reply_to'])).fetchall()
    return rows[0] if len(rows) == 1 and available_question(db, scope, rows[0]) else None


def active_answer(db, run_id):
    return db.execute('''SELECT a.turn_id,a.operation,a.quote,
        NOT EXISTS (SELECT 1 FROM qq_episode_exclusions e WHERE e.kind='private' AND e.bot_id=t.bot_id
            AND e.target_id=t.user_id AND e.character_id=t.character_id AND e.turn_id=t.id) AS available
        FROM qq_peer_question_replies a JOIN qq_turns t ON t.id=a.turn_id
        WHERE a.run_id=? AND a.state='saved' AND t.state='sent' AND t.sent_message_id<>''
        AND instr(t.text,a.quote)>0''', (run_id,)).fetchone()


def latest_exchange_answer(db, scope, turn_id, cutoff):
    capture = settings_in(db, ('private', *scope))
    if not (capture['enabled'] and capture['capture']):
        return None
    reference = recorded_exchange_answer(db, scope, turn_id, cutoff=cutoff)
    return {'revision': capture['revision'], 'reference': reference} if reference else None


def recorded_exchange_answer(db, scope, turn_id, *, cutoff=0, linked_only=False):
    row = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS}) SELECT r.* FROM delivered r
        JOIN qq_turns q ON q.id=r.anchor_turn_id
        JOIN qq_peer_question_replies a ON a.run_id=r.id AND a.state='saved'
        WHERE r.bot_id=? AND r.user_id=? AND r.character_id=? AND a.turn_id=? AND q.rowid>?
        AND a.operation IN ('answer','tentative')''', (*scope, turn_id, cutoff)).fetchone()
    if not available_question(db, scope, row):
        return None
    answer = active_answer(db, row['id'])
    if not (answer and answer['available']):
        return None
    if linked_only:
        # An ordinary reflection question can be answered in the same turn as a saved summary or preference.
        if answer['operation']!='answer':return None
        link=db.execute(f'SELECT * FROM {ARCHIVE_TABLE} WHERE id=? AND anchor_turn_id=id',
                        (row['id'],)).fetchone()
        if not link or 'reflection_question' not in link.keys() or not reflection_link(link['reflection_question']):return None
    return {
        **question_context(row), 'outcome': answer['operation'], 'their_words': answer['quote'],
    }


def reflection_link(value):
    try:link=json.loads(value or '{}')
    except (TypeError,ValueError):return None
    settled=isinstance(link,dict) and link.get('check_view') is True
    if (isinstance(link,dict) and isinstance(link.get('id'),str) and re.fullmatch('[a-f0-9]{32}',link['id'])
            and type(link.get('revision')) is int and link['revision']>0
            and isinstance(link.get('open_question'),str) and 2<=len(link['open_question'])<=(160 if settled else 120)):
        result={key:link[key] for key in ('id','revision','open_question')}
        if settled:result['check_view']=True
        return result
    return None


def answered_reflection_link(db,scope,turn_id,question,answer_at):
    row=db.execute(f'''WITH delivered AS ({SENT_QUESTIONS})
        SELECT r.*,a.reflection_question,p.spoken_experience FROM delivered r
        JOIN qq_peer_question_replies response ON response.run_id=r.id AND response.state='saved'
        LEFT JOIN qq_peer_question_archive a ON a.id=r.id AND r.id=r.anchor_turn_id
        LEFT JOIN qq_peer_proactive_runs p ON p.id=r.id AND r.id<>r.anchor_turn_id AND p.state='sent'
            AND p.receipt=r.receipt AND p.question=r.question AND p.sent_at=r.sent_at
        WHERE r.bot_id=? AND r.user_id=? AND r.character_id=? AND response.turn_id=?
        AND response.operation='answer' AND r.question=? AND r.sent_at<=?''',(*scope,turn_id,question,answer_at)).fetchone()
    if not available_question(db,scope,row):return None
    linked=reflection_link(row['reflection_question'] or row['spoken_experience'])
    return (linked,row['sent_at']) if linked else None


def superseded_answer_sources(db,scope,turn_id):
    # Only follow saved corrections for the same delivered question in this conversation.
    rows=db.execute('''WITH RECURSIVE chain(id,run_id,previous_turn) AS (
        SELECT a.turn_id,a.run_id,a.previous_turn FROM qq_peer_question_replies a
        JOIN qq_turns t ON t.id=a.turn_id WHERE a.turn_id=? AND a.state='saved' AND a.operation='answer'
        AND t.bot_id=? AND t.user_id=? AND t.character_id=? AND t.state='sent' AND t.sent_message_id<>''
        UNION
        SELECT a.turn_id,a.run_id,a.previous_turn FROM chain c
        JOIN qq_peer_question_replies a ON a.turn_id=c.previous_turn AND a.run_id=c.run_id AND a.state='superseded'
        JOIN qq_turns t ON t.id=a.turn_id AND t.bot_id=? AND t.user_id=? AND t.character_id=?
        WHERE t.state='sent' AND t.sent_message_id<>'' AND instr(t.text,a.quote)>0
        AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions e WHERE e.kind='private' AND e.bot_id=t.bot_id
            AND e.target_id=t.user_id AND e.character_id=t.character_id AND e.turn_id=t.id)
    ) SELECT id FROM chain WHERE id<>?''',(turn_id,*scope,*scope,turn_id))
    return {'e:'+row['id'] for row in rows}


def addressed_question(private, db, turn, received_at, previous_turn=''):
    run = private.peer_proactive.reply_delivery(db, turn, received_at)
    if run:
        if not turn['reply_to'] and run['topic_revision'] != private.store.topic(*scope_of(turn))['revision']:
            return None
        return run
    if turn['reply_to']:
        archived = archived_delivery(db, turn)
        if archived:
            return archived
        quoted = private.store.quote(turn, include_turn_id=True)
        previous_turn = quoted.get('turn_id') if quoted and quoted['speaker'] == 'assistant' else ''
    if not previous_turn:
        return None
    scope = scope_of(turn)
    own = db.execute(f'''SELECT * FROM {ARCHIVE_TABLE} WHERE id=? AND anchor_turn_id=id
        AND bot_id=? AND user_id=? AND character_id=? AND sent_at<?''',
        (previous_turn, *scope, received_at + 1)).fetchone() if received_at is not None else None
    if own:
        if turn['reply_to'] and own['question'] not in quoted['text']:
            return None
        return own
    row = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS})
        SELECT r.* FROM qq_peer_question_replies a JOIN delivered r ON r.id=a.run_id
        WHERE a.turn_id=? AND a.state='saved' AND r.bot_id=? AND r.user_id=? AND r.character_id=?''',
        (previous_turn, *scope)).fetchone()
    answer = active_answer(db, row['id']) if row else None
    return row if answer and answer['available'] else None


def unaddressed_questions(private, db, turn, received_at):
    if turn['reply_to'] or received_at is None:
        return []
    scope = scope_of(turn)
    topic = private.store.topic(*scope)
    earliest = max(topic['started_at'], private.clock() - 7*86400)
    # Reserve room for open questions even when several earlier answers could be corrected.
    rows = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS}), recent AS (
        SELECT r.*,a.turn_id AS previous_turn,coalesce(a.operation='answer',0) AS answered,
            row_number() OVER (PARTITION BY coalesce(a.operation='answer',0)
                ORDER BY r.sent_at DESC,r.id DESC) AS position
        FROM delivered r JOIN qq_turns origin ON origin.id=r.anchor_turn_id
        LEFT JOIN qq_peer_question_replies a ON a.run_id=r.id AND a.state='saved'
        LEFT JOIN qq_turns response ON response.id=a.turn_id AND response.bot_id=r.bot_id
            AND response.user_id=r.user_id AND response.character_id=r.character_id
        WHERE r.bot_id=? AND r.user_id=? AND r.character_id=?
        AND r.sent_at>=? AND r.sent_at<? AND origin.restored_at=0
        AND origin.rowid>? AND origin.rowid<(SELECT rowid FROM qq_turns WHERE id=?)
        AND (a.turn_id IS NULL OR response.rowid<(SELECT rowid FROM qq_turns WHERE id=?))
        AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions e WHERE e.kind='private' AND e.bot_id=r.bot_id
            AND e.target_id=r.user_id AND e.character_id=r.character_id
            AND e.turn_id IN (r.anchor_turn_id,a.turn_id))
    ) SELECT * FROM recent WHERE position<=CASE answered WHEN 1 THEN 2 ELSE 3 END
        ORDER BY answered,position''', (*scope, earliest, received_at + 1, topic['cutoff'], turn['id'], turn['id']))
    choices = []
    for row in rows:
        saved = active_answer(db, row['id']) if row['previous_turn'] else None
        if available_question(db, scope, row) and (not row['previous_turn'] or saved and saved['available']):
            choices.append((row, saved))
    return choices


def offer(private, turn, received_at, *, previous_turn=''):
    scope = scope_of(turn)
    with closing(private.store.connect()) as db:
        capture = settings_in(db, ('private', *scope))
        if not (capture['enabled'] and capture['capture']):
            return None
        run = addressed_question(private, db, turn, received_at, previous_turn)
        if not available_question(db, scope, run):
            run = None
        saved = active_answer(db, run['id']) if run else None
        choices = unaddressed_questions(private, db, turn, received_at)
        if run:
            choices = [(row, answer) for row, answer in choices if row['id'] != run['id']]
        if choices:
            if run:
                choices.insert(0, (run, saved))
            options = dict(enumerate(choices, 1))
            _, answer = ANSWER_FIELD['anyOf']
            answer = {**answer, 'properties': {**answer['properties'], 'question_choice': {'type': 'integer', 'enum': list(options)}},
                      'required': [*answer['required'], 'question_choice']}
            references = []
            for index, (row, saved) in options.items():
                entry = {'choice': index, **question_context(row)}
                if saved and saved['available']:
                    if saved['operation'] == 'decline':
                        entry['previously_skipped'] = True
                    elif saved['operation'] == 'tentative':
                        entry['tentative_words'] = saved['quote']
                    else:
                        entry['previous_response'] = {'outcome': saved['operation'], 'their_words': saved['quote']}
                references.append(entry)
            return {'id': '', 'options': {index: (row['id'], saved['turn_id'] if saved else '')
                                          for index, (row, saved) in options.items()},
                    'capture_revision': capture['revision'], 'schema': {'anyOf': [{'type': 'null'}, answer]},
                    'reference': ANSWER_CONTRACT + RETURN_CONTRACT + json.dumps(references, ensure_ascii=False)}
        if not run:
            return None
        context = question_context(run)
        contract = ANSWER_CONTRACT
        if saved:
            if saved['available']:
                context['previous_response'] = {'outcome': saved['operation'], 'their_words': saved['quote']}
            contract += CORRECTION_CONTRACT
        return {'id': run['id'], 'previous_turn': saved['turn_id'] if saved else '', 'capture_revision': capture['revision'],
                'schema': ANSWER_FIELD, 'reference': contract + json.dumps(context, ensure_ascii=False)}


def stage(private, turn, attempt, proposal, config):
    if not attempt or not isinstance(proposal, dict):
        return
    options = attempt.get('options')
    if options:
        index = proposal.get('question_choice')
        if set(proposal) != {'operation', 'quote', 'question_choice'} or type(index) is not int or index not in options:
            return
        run_id, previous_turn = options[index]
    elif set(proposal) == {'operation', 'quote'}:
        run_id, previous_turn = attempt['id'], attempt['previous_turn']
    else:
        return
    operation, quote = (proposal[key] for key in ('operation', 'quote'))
    if (operation not in RESPONSE_OPERATIONS or not isinstance(quote, str) or not 2 <= len(quote.strip()) <= 200
            or quote not in turn['text']):
        return
    scope = scope_of(turn)
    if not config.get('enabled') or scope[1] not in config.get('allowed_users', []):
        return
    with closing(private.store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        capture = settings_in(db, ('private', *scope))
        saved = active_answer(db, run_id)
        if (capture['enabled'] and capture['capture'] and capture['revision'] == attempt['capture_revision']
                and (saved['turn_id'] if saved else '') == previous_turn
                and not (saved and saved['operation'] == operation == 'decline')
                and (not saved or (operation, quote) != (saved['operation'], saved['quote']))):
            db.execute('INSERT OR IGNORE INTO qq_peer_question_replies VALUES (?,?,?,?,?,?,?)',
                       (turn['id'], run_id, operation, quote, capture['revision'], 'pending', previous_turn))


def confirm_ordinary_question(db, turn_id, state, now):
    pending = db.execute('SELECT * FROM qq_peer_turn_questions WHERE turn_id=?', (turn_id,)).fetchone()
    if not pending:
        return
    db.execute('DELETE FROM qq_peer_turn_questions WHERE turn_id=?', (turn_id,))
    if state != 'sent':
        return
    turn = db.execute('SELECT * FROM qq_turns WHERE id=?', (turn_id,)).fetchone()
    scope = scope_of(turn)
    capture = settings_in(db, ('private', *scope))
    question = question_from_reply(pending['question'], turn['reply'])
    bubbles = sent_bubbles(turn)
    if (question and turn['sent_message_id'] and capture['enabled'] and capture['capture']
            and capture['revision'] == pending['capture_revision']
            and (not bubbles or any(text and question in text for text in bubbles.values()))):
        sent_reply = '\n'.join(text for text in bubbles.values() if text) if bubbles else turn['reply']
        db.execute(f'''INSERT OR IGNORE INTO {ARCHIVE_TABLE}
            (id,bot_id,user_id,character_id,anchor_turn_id,reply,receipt,sent_at,question,reflection_question)
            VALUES (?,?,?,?,?,?,?,?,?,?)''',
            (turn_id,*scope,turn_id,sent_reply,turn['sent_message_id'],now,question,pending['reflection_question']))


def confirm(db, turn_id, state, now):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_peer_question_replies'").fetchone():
        return
    confirm_ordinary_question(db, turn_id, state, now)
    pending = db.execute("SELECT * FROM qq_peer_question_replies WHERE turn_id=? AND state='pending'", (turn_id,)).fetchone()
    if not pending:
        return
    db.execute('DELETE FROM qq_peer_question_replies WHERE turn_id=?', (turn_id,))
    if state != 'sent':
        return
    turn = db.execute('SELECT * FROM qq_turns WHERE id=?', (turn_id,)).fetchone()
    scope = scope_of(turn)
    capture = settings_in(db, ('private', *scope))
    run = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS}) SELECT * FROM delivered WHERE id=?
        AND bot_id=? AND user_id=? AND character_id=?''', (pending['run_id'], *scope)).fetchone()
    saved = active_answer(db, pending['run_id'])
    if (turn['sent_message_id'] and pending['quote'] in turn['text'] and capture['enabled'] and capture['capture']
            and capture['revision'] == pending['capture_revision'] and available_question(db, scope, run)
            and (saved['turn_id'] if saved else '') == pending['previous_turn']):
        if saved:
            db.execute("UPDATE qq_peer_question_replies SET state='superseded' WHERE turn_id=?", (saved['turn_id'],))
        db.execute('INSERT INTO qq_peer_question_replies VALUES (?,?,?,?,?,?,?)',
                   (turn_id, run['id'], pending['operation'], pending['quote'], capture['revision'], 'saved', pending['previous_turn']))


def reference(private, turn, received_at, *, answer_offer=None):
    scope = scope_of(turn)
    excluded = []
    if answer_offer:
        excluded = ([item[0] for item in answer_offer['options'].values()] if answer_offer.get('options')
                    else [answer_offer['id']])
    with closing(private.store.connect()) as db:
        capture = settings_in(db, ('private', *scope))
        if not (capture['enabled'] and capture['capture']):
            return ''
        quoted = addressed_question(private, db, turn, received_at) if turn['reply_to'] else None
        topic = private.store.topic(*scope)
        rows = db.execute(f'''WITH delivered AS ({SENT_QUESTIONS}) SELECT r.*, a.operation, a.quote, t.text
            FROM qq_peer_question_replies a JOIN delivered r ON r.id=a.run_id
            JOIN qq_turns t ON t.id=a.turn_id AND t.bot_id=r.bot_id AND t.user_id=r.user_id
                AND t.character_id=r.character_id
            WHERE r.bot_id=? AND r.user_id=? AND r.character_id=? AND a.state='saved'
            AND t.state='sent' AND t.sent_message_id<>'' AND t.turn_kind='chat'
            AND r.id NOT IN (SELECT value FROM json_each(?))
            AND (r.id=? OR (?='' AND t.rowid>? AND t.created_at>=?))
            AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions e WHERE e.kind='private'
                AND e.bot_id=t.bot_id AND e.target_id=t.user_id AND e.character_id=t.character_id AND e.turn_id=t.id)
            ORDER BY t.rowid DESC LIMIT 2''',
            (*scope, json.dumps(excluded), quoted['id'] if quoted else '', turn['reply_to'], topic['cutoff'], private.clock() - 7*86400))
        saved = [{**question_context(row), 'outcome': row['operation'], 'their_words': row['quote']}
                 for row in rows if available_question(db, scope, row) and row['quote'] in row['text']]
        return RECALL_CONTRACT + json.dumps(saved, ensure_ascii=False) if saved else ''
