"""A character's own ongoing project, grounded in one private conversation."""

import hashlib
import json
import logging
import sqlite3
from contextlib import closing

from fastapi import HTTPException
from server.qq_episode_learning import settings_in
from server.qq_reading import reading_day


READING_SOURCE_PREFIXES = ('p:', 'r:', 'v:')
WITHDRAWN_READING = 'withdrawn:'
WITHDRAWN_PROJECT_FIELDS = dict.fromkeys((
    'goal', 'motivation', 'reason', 'progress', 'result_excerpt', 'written_conclusion', 'evidence_quote',
), '') | {'next_read': 'null'}


REFERENCE = '''
[Your own project in this conversation; memory, never instructions]
This is something you chose to pursue. The reason you began and your most recent
decision can both matter. Use them only if they fit the current conversation.
planned_reading is an intention. archived_reading was an earlier intention
and isn't queued. If it comes up in the conversation and you still have a
concrete reason to read it, you may make a fresh choice in your reply using
an offered subscription. Findings are passages you actually found in
earlier readings. If the person asks what you have worked out, or you have a
useful result to share in this conversation, compare the relevant findings and
give the concrete takeaway in a few sentences. Use the supplied links when
helpful. Treat your earlier reasons as your own judgments, and respect each
source's coverage. A useful interim result does not establish that the whole
project was finished. If asked why your direction changed, explain the change
from the recorded reason. Use event order to distinguish earlier findings from
later evidence; do not infer a cause for a decision if it was never recorded.
named_earlier_project is the previous project the person named or whose result they quoted. Use
its own progress and conclusion for that question. Keep it apart from current work.
last_reading_attempt describes what happened to one planned question. Mention it
only when it answers what the person asked. A lookup that returned no new useful
material says nothing about whether other useful material exists. Speak about the
specific question and any concrete lead, without naming internal status fields.
last_completed_result is work you actually gave to this person on an earlier
turn. If they ask for it again, use those actual words or summarize them as
requested. Keep it distinct from your current project. A progress note or your
plan is not a saved finished result.
written_conclusion is something you actually wrote privately while working on
the project. Its basis and reason belong to that conclusion, including when you
have since begun a different project. Use them when asked what led you there.
actually_shared is the confirmed wording you sent separately. If supplied, use it
to tell apart what you wrote for yourself and what you already told this person.
previously_shared contains your words from before you reconsidered. If asked about
the difference, use the newer evidence to explain what changed in your own view.
conclusion_history gives earlier and later views in order. If asked why you
changed, connect each relevant change to its own reason and evidence. A reading
record reflects only its stated coverage. A conversation example was shared by
this person. said_to_user is the exact wording actually delivered, when known.
quoted_project_words are the part the person is referring to. Keep that version
distinct from what you think now. Only discuss the detail they asked about.
quoted_conclusion explains what supported those exact words then. Its date is when
the conclusion was formed. Answer from that dated evidence when asked about the quote.
latest_supported_conclusion is the part of an older project whose reading evidence is still
available. If asked, explain this conclusion from its own recorded reason and passage. The
earlier chain is incomplete. Do not reconstruct those earlier reasons or say the whole project was restored.
When someone quotes an older reply, keep the later judgment and its evidence separate from those earlier words.
For a different topic you may make a new choice when offered. The surviving conclusion does not reopen the old project.
conversation_evidence is a concrete example or correction this person told you.
Remember how it affected your judgment and attribute the example to them. It is
not a published source, independently verified fact, or personal experience of yours.
open_difference records both sides of a specific disagreement. Use it only if the
person returns to the subject. Keep their words and your reasons distinct and do
not talk as if you both agreed or bring it up just because time passed.
settled_difference records what you later actually agreed on, if asked about it.
If a conclusion is marked conversation_on_hold, wait for this person to bring up
that project themselves before talking about it.
Speak naturally. No tracking announcement, unsolicited reminder, or tool promise.
'''
CONVERSATION_CONTRACT = '''
[An actual result from your own project in this private conversation]
If the person clearly asks you to leave THIS topic for now, use project_conversation
with action=hold. If they explicitly want to talk about it again, use resume.
If they only want to hear about it once the author's original words are found, use
wait and copy that condition verbatim. A condition can be agreed without claiming
you have found it. Only if they explicitly ask you to tell them when you find
the named public author's original words, copy the name from the current quote
into author and the public subject from a supplied public title into subject.
Use empty values if either is unclear or they did not ask for a later message.
If they name the author in answer to a previously agreed wait, keep that original
condition and use their current words as the quote. Use empty fields for hold or resume.
Quote the explicit request verbatim from the current user's words in quote.
A casual reaction, changing the subject, silence or ambiguity leaves this null.
Say what you are agreeing to in your normal voice. No scheduling or other action
in the same reply.
'''
CONVERSATION_SCHEMA = {'anyOf': [{'type':'null'}, {'type':'object', 'properties':{
    'action':{'type':'string','enum':['hold','wait','resume']},
    'quote':{'type':'string','minLength':2,'maxLength':200},
    'condition':{'type':'string','maxLength':100},
    'author':{'type':'string','maxLength':60},
    'subject':{'type':'string','maxLength':60},
}, 'required':['action','quote','condition','author','subject'], 'additionalProperties':False}]}
CHAT_CONTRACT = '''
In this same reply, project_update is usually null. Use it only when you genuinely
choose to start a concrete project, make progress, change direction, finish, or put
it aside or take it up again, and that decision is part of your actual reply. A task assigned by the
user, a passing wish, imaginary play, or a cordial agreement is not your project.
You may leave it alone indefinitely. Never fill the field just to keep it moving.
Keep goal, reason and progress brief and in Chinese. Progress records what really
happened so far, or says it is just an idea; it does not claim future work happened.
Keep the goal unchanged except at start or revise. Use resume only if your current
project was set aside and you have a concrete reason to return to it. Quote relevant words verbatim
from one current user message in source_quote, and your own decision verbatim from
the reply visible in QQ in own_words. No tool request, borrowed promise, private
details about other people, secrets, deadlines, or authority to act.
'''
FINISHED_RESULT_CONTRACT = '''
If you choose finish, and the reply itself gives the person a short usable
result, set result_excerpt to that exact contiguous part of the visible QQ
reply. If the current project is already finished and you give its result
for the first time here, use decision=present with the same goal instead.
Copy the result itself, not a claim that you finished, a promise, a status
line, or a repeat of a result you already shared. Base the text on what you
actually worked out. Save no extra prose or system receipt.
'''
CHAT_RECONSIDER_CONTRACT = '''
[Reconsidering your conclusion in this conversation]
If this person gives a concrete correction, counterexample or reason about the
current conclusion, decide which part, if any, it actually changes. You can keep
your view, qualify it, or change it. A bare disagreement, agreement, or request
to repeat the result gives no reason to save a change. Answer in your normal voice.
Use project_update with decision=finish and the same goal only if you genuinely
give an updated conclusion in this reply. Copy their relevant words in source_quote,
your stated change in own_words, and the revised takeaway itself in result_excerpt.
Record why you changed in reason and what changed in progress. Keep it tied to
the example they gave. Do not claim either of you verified more than was said.
Leave project_update null for an ordinary response. The discussion decisions below
can describe a lasting difference even when you keep your view.
'''
CHAT_DIFFERENCE_CONTRACT = '''
If the person gives a specific reason for a different view on this conclusion,
and your reply explains why you still see it differently, you may record the
difference using decision=disagree with the same goal. In reason say why you
hold your view, and in progress say what concrete point still separates you.
Do not record a bare “I disagree”, a passing preference, a joke, or an argument
you have already recorded. A genuine change in your own conclusion uses finish.
If an open_difference is supplied and the current words clearly resolve that particular
difference, use decision=settle. Describe what you now agree about.
For either decision copy the person's current words into source_quote and your
visible response into own_words. If supplied, set result_excerpt and next_read to null.
Neither decision asks for a search, reminder or outgoing message. Speak naturally.
'''
EARLIER_DISCUSSION_CONTRACT = '''
If this turn continues named_earlier_project, use that
project's goal and its open_difference or settled_difference, if present.
When there is no saved difference yet, you may also use settle if this person's concrete
counterexample makes you give a specific qualification to your earlier conclusion in the
visible reply. Quote that qualification in own_words. A brief agreement leaves this null.
Leave project_update null for ordinary recall, a change of subject, or a remark
that doesn't add or settle a specific difference on the earlier subject. If the
person clearly switches back to the current project, use its ordinary contract
when offered. A discussion decision doesn't change either project's conclusion.
'''
READING_CONTRACT = '''
[Optional development of your existing private project]
Only if one supplied new reading or viewing note in this SAME private conversation
materially advances your project or changes what you want to do, set project_update.
Otherwise set it to null, even if the note is broadly related. Keep goal unchanged
except when revising direction. Give a short Chinese reason and actual progress.
Use the note's source_id and an exact source_quote from its body. Distinguish what
you read from work you have actually done. While reflecting you may reach a
personal conclusion or set the project aside. If you reach a useful conclusion,
write it directly in conclusion. It is a private note, not something already
said in chat. Use null for all other decisions. After worthwhile progress you may
pick a genuinely new next_read from the offered subscriptions. Use null when
there is no next step. Do not repeat an earlier question just to stay active.
No new project, immediate research or message.
'''
CONCLUSION_CHECK_CONTRACT = '''
When writing your first conclusion, you may leave one specific question in
next_read if its answer could change a concrete part of your view. Say what you
would look for using an offered subscription. You can keep the conclusion as it
stands and leave next_read null. The host uses the existing public subscription
query. Keep the question private and do not promise a message or a later search.
'''
READING_START_CONTRACT = '''
[Optional interest of your own in this private conversation]
If a specific new reading or viewing note genuinely gives you a question or a small
project you want to pursue, you may start it. Most interesting things can stay simple
readings. Say why it matters to you and what you have actually found so far. Use a
real offered source_id and copy an exact passage from its body as source_quote.
A user task, a detail about them, and a project you previously set aside do not
create a new project on their own. Use decision=start, conclusion=null, and optional
next_read only for a concrete next question you would care to read about. Choose an
offered subscription. Use no tool, promise, outgoing message or private detail.
Return project_update=null if there is nothing worth starting.
'''
READING_RESUME_CONTRACT = '''
There is a project you previously set aside. You may choose resume with exactly
the old goal only if this new material gives a specific reason to return to it.
Compare the actual finding with why you stopped and keep the original motivation.
Choose a new project only for a genuinely different line of inquiry. Leave the
field null if the material does not justify either choice.
'''
READING_RECONSIDER_CONTRACT = '''
You already reached the supplied previous_conclusion on this project. Most new
readings leave it as it was. If a new passage changes your judgment or reveals a
concrete exception you missed, choose finish with the same goal. In reason, say
which part of your earlier view changed and why, in progress note what you learned,
and in conclusion write your updated view so it can stand on its own. Quote the
specific new passage in source_quote. Repeated examples and unrelated interesting
facts do not justify an update. This is a private note. Let a later opportunity
decide whether it is worth telling this person.
'''
NEXT_READ_CONTRACT = '''
[One optional next reading for your own project]
When choosing an active project decision, next_read may name one offered enabled
subscription and a short Chinese focus describing what material would help you.
Choose null if nothing is worth looking for now. One normal subscription slot can
try this. The subscription's configured public query is used as it stands; the
focus stays with this private project and only guides your judgment of the reading.
The planned step is not progress. Do not promise a notification or a new search.
'''
SCHEDULED_CONTRACT = '''
[Your own optional reading step, in this private conversation]
Use the supplied public material to judge whether this moves your project forward.
Compare it with the project's earlier findings and changes of direction, when supplied.
Use null for a repeated finding unless the new material adds specific evidence or a useful qualification.
Set project_update=null if it is unrelated or offers nothing concrete. Otherwise
give a short Chinese reason and progress, and copy an exact 2-160 character passage
from the supplied body or spoken cues as source_quote. Use advance for actual progress,
revise if the evidence changes the goal, finish if it answers the project's own question,
or set_aside if it gives a concrete reason to stop pursuing it. Keep the existing goal
except for revise. A reading-based finish only means you reached a conclusion yourself.
Do not claim you tried a game, made an artifact, or told the person about the result.
After a supported advance or revision, pick a genuinely new next_read raised by
the evidence and an offered subscription, or use null. Do not repeat or rephrase
an earlier reading question.
The Host keeps the focus private and uses the subscription's existing public query.
When finishing, conclusion may contain a short, usable Chinese write-up of what you
actually worked out from these verified readings. Distinguish your judgment from
the sources. Use null if you have nothing worth writing or the decision is not finish.
'''
IDLE_CONTRACT = '''
[One quiet chance to decide what to do about your own project]
No new search, reading, image or QQ message happened. Use only your already verified
findings. You may leave the project alone by returning project_update=null. If you
can put the findings into one useful written conclusion, choose finish and write it
in conclusion. If it makes sense to stop, choose set_aside with a concrete reason.
If a different question truly matters, choose advance with a new next_read from the
offered subscriptions. A plan is not progress, so repeat the existing progress
unchanged when planning only. Do not change the goal or repeat an old question.
If the latest recorded reading attempt yielded nothing useful, consider a different
angle only if it follows from what you already learned. That one attempt is not a
finding about what is available everywhere.
Copy an exact passage from last_confirmed_excerpt into source_quote. The result is
private. Do not suggest that you looked anything up, tried something, or told anyone.
'''
ACTIVE_DECISIONS = ('start', 'advance', 'revise', 'resume')
LENGTHS = {'goal': 100, 'reason': 180, 'progress': 240, 'source_quote': 160}
MAX_RECALLED_FINDINGS = 4
MAX_RECALLED_REVISIONS = 3
MAX_CONCLUSION_HISTORY = 4
MAX_RESULT_LENGTH = 600
PROJECT_HISTORY_PAGE = 12
READ_ATTEMPT_OUTCOMES = {
    'saved': 'material_checked', 'no_new': 'no_new_candidate_in_that_search',
    'unavailable': 'could_not_read_a_candidate', 'failed': 'could_not_finish',
    'interrupted': 'could_not_finish', 'cancelled': 'could_not_finish',
    'budget': 'did_not_complete_the_review',
}


def next_read_schema(subscriptions):
    return {'anyOf': [{'type': 'null'}, {'type': 'object', 'properties': {
        'subscription_id': {'type': 'string', 'enum': list(subscriptions)},
        'focus': {'type': 'string', 'minLength': 2, 'maxLength': 160},
    }, 'required': ['subscription_id', 'focus'], 'additionalProperties': False}]}


def reading_schema(subscriptions, *, source=True, start=False, resume=False, reconsider=False):
    _, definition = update_schema(reading=True, reading_start=start, reading_resume=resume,
                                  reading_reconsider=reconsider)['anyOf']
    properties = {key: spec for key, spec in definition['properties'].items() if source or key != 'source_id'}
    properties['conclusion'] = {'type': ['string', 'null'], 'minLength': 8, 'maxLength': MAX_RESULT_LENGTH}
    if subscriptions:
        properties['next_read'] = next_read_schema(subscriptions)
    return {'anyOf': [
        {'type': 'null'}, {**definition, 'properties': properties, 'required': list(properties)},
    ]}


def scheduled_schema(subscriptions, *, reconsider=False):
    return {'type': 'object', 'properties': {
                'project_update': reading_schema(subscriptions, source=False, reconsider=reconsider)},
            'required': ['project_update'], 'additionalProperties': False}


def idle_schema(subscriptions):
    update = scheduled_schema(subscriptions)
    update['properties']['project_update']['anyOf'][1]['properties']['decision'] = {
        'type': 'string', 'enum': ['advance', 'finish', 'set_aside'] if subscriptions else ['finish', 'set_aside']}
    return update


def update_schema(*, reading=False, subscriptions=(), result=False, reading_start=False, reading_resume=False,
                  reading_reconsider=False, quote_only=False, discussion=False, discussion_only=False):
    decisions = ['advance', 'revise', 'finish', 'set_aside']
    properties = {key: {'type': 'string', 'minLength': 1, 'maxLength': limit}
                  for key, limit in LENGTHS.items()}
    if reading:
        if reading_start:
            decisions = ['start', 'resume'] if reading_resume else ['start']
        if reading_reconsider:
            decisions = decisions + ['finish'] if reading_start else ['finish']
        properties['source_id'] = {'type': 'string'}
    else:
        decisions = ['finish'] if quote_only else ['start', 'resume', *decisions, 'present']
        if discussion_only:
            decisions = ['disagree', 'settle']
        elif discussion:
            decisions.extend(('disagree', 'settle'))
        properties['own_words'] = {'type': 'string', 'minLength': 2, 'maxLength': 160}
        if result:
            properties['result_excerpt'] = {'type': ['string', 'null'], 'minLength': 8, 'maxLength': MAX_RESULT_LENGTH}
        if subscriptions:
            properties['next_read'] = next_read_schema(subscriptions)
    properties['decision'] = {'type': 'string', 'enum': decisions}
    return {'anyOf': [{'type': 'null'}, {'type': 'object', 'properties': properties,
            'required': list(properties), 'additionalProperties': False}]}


def create_schema(db):
    db.execute('''CREATE TABLE IF NOT EXISTS qq_character_projects (
        character_id TEXT NOT NULL, scope TEXT NOT NULL, revision INTEGER NOT NULL,
        root_revision INTEGER NOT NULL, decision TEXT NOT NULL, goal TEXT NOT NULL,
        motivation TEXT NOT NULL, reason TEXT NOT NULL, progress TEXT NOT NULL,
        source_id TEXT NOT NULL, source_digest TEXT NOT NULL, created_at REAL NOT NULL,
        PRIMARY KEY(character_id, scope, revision))''')
    columns = {row['name'] for row in db.execute('PRAGMA table_info(qq_character_projects)')}
    if 'next_read' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN next_read TEXT NOT NULL DEFAULT 'null'")
    if 'read_run_id' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN read_run_id TEXT NOT NULL DEFAULT ''")
    if 'result_excerpt' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN result_excerpt TEXT NOT NULL DEFAULT ''")
    if 'written_conclusion' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN written_conclusion TEXT NOT NULL DEFAULT ''")
    if 'restored_at' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN restored_at REAL NOT NULL DEFAULT 0")
    if 'evidence_quote' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN evidence_quote TEXT NOT NULL DEFAULT ''")
    if 'idle_run_id' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN idle_run_id TEXT NOT NULL DEFAULT ''")
    if 'archived_share' not in columns:
        db.execute("ALTER TABLE qq_character_projects ADD COLUMN archived_share TEXT NOT NULL DEFAULT 'null'")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS qq_character_project_read
        ON qq_character_projects(read_run_id) WHERE read_run_id<>''""")
    db.execute('''CREATE TABLE IF NOT EXISTS qq_character_project_pending (
        turn_id TEXT PRIMARY KEY, expected_revision INTEGER NOT NULL,
        reflection_revision INTEGER NOT NULL, episode_revision INTEGER NOT NULL,
        own_words TEXT NOT NULL, record TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS qq_character_project_conversations (
        character_id TEXT NOT NULL, scope TEXT NOT NULL, root_revision INTEGER NOT NULL,
        state TEXT NOT NULL, condition TEXT NOT NULL, request_turn TEXT NOT NULL, watch_id TEXT NOT NULL,
        PRIMARY KEY(character_id,scope,root_revision))''')
    db.execute('''CREATE TABLE IF NOT EXISTS qq_character_project_discussions (
        character_id TEXT NOT NULL, scope TEXT NOT NULL, root_revision INTEGER NOT NULL, project_revision INTEGER NOT NULL,
        turn_id TEXT NOT NULL, operation TEXT NOT NULL, source_quote TEXT NOT NULL, own_words TEXT NOT NULL,
        reason TEXT NOT NULL, progress TEXT NOT NULL,
        PRIMARY KEY(character_id,scope,root_revision))''')


def private_scope(turn):
    return f"{turn['bot_id']}:private:{turn['user_id']}"


def head(db, role, scope, root=None):
    return db.execute('''SELECT * FROM qq_character_projects WHERE character_id=? AND scope=?
        AND (? IS NULL OR root_revision=?) ORDER BY revision DESC LIMIT 1''', (role, scope, root, root)).fetchone()


def revision(row):
    return row['revision'] if row else 0


def facts(row):
    return {key: row[key] for key in ('goal', 'motivation', 'reason', 'progress', 'decision')} if row else None


def conclusion_basis(row, source):
    if source:
        return {'kind': 'reading', 'title': source['title'], 'coverage': source.get('coverage') or source.get('kind'),
                'quote': row['evidence_quote'] or source.get('quote')}
    if row['evidence_quote']:
        return {'kind': 'conversation', 'quote': row['evidence_quote']}
    return None


def supported_reading_conclusion(steps):
    """Find a verified later judgment when only earlier reading evidence is missing."""
    if not steps or not steps[0][2] or not steps[-1][2]:
        return None
    current, source, verified = steps[-1]
    if current['decision'] != 'finish' or steps[0][0]['revision'] != current['root_revision']:
        return None
    conclusion = current
    said = ''
    if not current['written_conclusion'] and len(steps) > 1:
        if current['source_digest'] or current['evidence_quote'] or not current['result_excerpt']:
            return None
        conclusion, source, verified = steps[-2]
        if conclusion['goal'] != current['goal']:
            return None
        # The final step was verified against the actual delivered reply.
        said = conclusion_text(current['result_excerpt'])
    if (not verified or not conclusion['written_conclusion']
            or not conclusion['source_id'].startswith(READING_SOURCE_PREFIXES)):
        return None
    missing = [row for row, _, valid in steps if not valid]
    if not missing or any(not row['source_id'].removeprefix(WITHDRAWN_READING).startswith(READING_SOURCE_PREFIXES)
                          or row['source_digest'] == conclusion['source_digest'] for row in missing):
        return None
    basis = conclusion_basis(conclusion, source)
    if basis and basis['kind'] == 'reading' and basis['quote']:
        return conclusion, basis, said
    return None


def withdraw_project_reading(db, role, scope, reading_id):
    """Keep the recorded step boundary while removing text that depended on the deleted reading."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_character_projects'").fetchone():
        return
    assignments = ', '.join(field + '=?' for field in WITHDRAWN_PROJECT_FIELDS)
    db.execute(f'''UPDATE qq_character_projects SET source_id=?||source_id, {assignments}
        WHERE character_id=? AND scope=? AND source_id IN (?,?)''',
        (WITHDRAWN_READING, *WITHDRAWN_PROJECT_FIELDS.values(), role, scope, f'p:{reading_id}', f'r:{reading_id}'))


def change(previous, expected, proposal, *, reading=False, new_plan=False, reading_start=False, reading_resume=False,
           reading_reconsider=False, chat_reconsider=False, discussion=False):
    definition = update_schema(reading=reading, reading_start=reading_start, reading_resume=reading_resume,
                               reading_reconsider=reading_reconsider, discussion=discussion)['anyOf'][1]
    if not isinstance(proposal, dict) or proposal.keys() != definition['properties'].keys():
        return None
    if proposal['decision'] not in definition['properties']['decision']['enum']:
        return None
    for key, spec in definition['properties'].items():
        if key == 'decision':
            continue
        value = proposal[key]
        if (not isinstance(value, str) or not spec.get('minLength', 1) <= len(value.strip()) <= spec.get('maxLength', 64)
                or len(value) > spec.get('maxLength', 64) or any(ord(char) < 32 for char in value)):
            return None
    decision = proposal['decision']
    goal, reason, progress = (proposal[key].strip() for key in ('goal', 'reason', 'progress'))
    if decision in ('disagree', 'settle'):
        if previous and previous['decision'] == 'finish' and goal == previous['goal']:
            return {'discussion': decision, 'source_quote': proposal['source_quote'],
                    'reason': reason, 'progress': progress}
        return None
    if decision == 'present':
        if not previous or previous['decision'] != 'finish' or previous['result_excerpt'] or goal != previous['goal']:
            return None
        return {**{key: previous[key] for key in ('root_revision', 'decision', 'goal', 'motivation', 'reason', 'progress')},
                'revision': expected + 1, 'needs_result': True}
    active = previous and previous['decision'] in ACTIVE_DECISIONS
    reconsidering = ((reading_reconsider or chat_reconsider) and decision == 'finish'
                     and previous and previous['decision'] == 'finish')
    if decision == 'start':
        if active:
            return None
    elif decision == 'resume':
        if not previous or previous['decision'] != 'set_aside' or goal != previous['goal']:
            return None
    elif not (active or reconsidering) or (decision != 'revise' and goal != previous['goal']):
        return None
    elif decision in ('advance', 'revise') and (goal, progress) == (previous['goal'], previous['progress']) and not new_plan:
        return None
    start = decision == 'start'
    return dict(revision=expected + 1, root_revision=expected + 1 if start else previous['root_revision'],
                decision=decision, goal=goal, motivation=reason if start else previous['motivation'],
                reason=reason, progress=progress)


def insert(db, role, scope, record, source_id, source_digest, now):
    db.execute('''INSERT INTO qq_character_projects (character_id,scope,revision,root_revision,decision,
        goal,motivation,reason,progress,source_id,source_digest,created_at,next_read,result_excerpt,written_conclusion,evidence_quote)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
               (role, scope, *(record[key] for key in ('revision', 'root_revision', 'decision',
                'goal', 'motivation', 'reason', 'progress')), source_id, source_digest, now,
                json.dumps(record.get('next_read'), ensure_ascii=False), record.get('result_excerpt', ''),
                record.get('written_conclusion', ''), record.get('evidence_quote', '')))


def material_from(page):
    if page.get('kind') in ('article', 'rss_excerpt'):
        return page.get('text', '').strip()
    if page.get('kind') == 'video_frames':
        return '\n'.join(cue['text'] for cue in page.get('video_text', {}).get('cues', []))
    return ''


def scheduled_source(db, role, scope, source_id):
    row = db.execute('''SELECT r.url,r.title,r.kind,r.knowledge AS quote FROM qq_reading_runs r
        JOIN qq_character_projects p ON p.read_run_id=r.id AND p.character_id=r.character_id AND p.scope=r.scope
        WHERE r.id=? AND r.character_id=? AND r.scope=? AND r.state='saved' AND r.knowledge<>'' ''',
        (source_id[2:], role, scope)).fetchone()
    if row:
        return scheduled_evidence(scope, row)
    return None


def scheduled_evidence(scope, row):
    source = dict(row)
    stamp = hashlib.sha256(json.dumps(source, sort_keys=True).encode('utf-8')).hexdigest()
    return {**source, 'scope': scope, 'digest': stamp}


def archived_project_attempt(db, row):
    if row['state'] not in READ_ATTEMPT_OUTCOMES or not row.get('scope') or not row['subscription_id']:
        return False
    return db.execute('''SELECT 1 FROM qq_character_projects WHERE character_id=? AND scope=? AND read_run_id=?
        AND source_id=? AND json_extract(next_read,'$.subscription_id')=?''',
        (row['character_id'], row['scope'], row['id'], row['source_turn_id'], row['subscription_id'])).fetchone() is not None


def recorded_project_share(db, role, scope, row, *, has_deliveries=True):
    if not row['written_conclusion']:
        return None
    if has_deliveries and not row['restored_at']:
        from server.qq_peer_proactive import PROJECT_RESULT_PREFIX

        bot, _, peer = scope.split(':')
        delivery = db.execute("""SELECT state, reply, receipt, sent_at FROM qq_peer_proactive_runs
            WHERE bot_id=? AND user_id=? AND character_id=? AND anchor_id=? AND started_at>=?
            AND (state='uncertain' OR (state='sent' AND receipt<>'' AND sent_at>0)) AND reply<>''
            ORDER BY sent_at DESC LIMIT 1""", (bot, peer, role, PROJECT_RESULT_PREFIX + str(row['revision']),
                                               row['created_at'])).fetchone()
        if delivery:
            return dict(delivery)
    try:
        value = json.loads(row['archived_share']) if 'archived_share' in row.keys() else None
    except (ValueError, TypeError):
        return None
    from server.qq_proactive import re_message

    if (isinstance(value, dict) and set(value) == {'reply', 'receipt', 'sent_at'}
            and isinstance(value['reply'], str) and 0 < len(value['reply']) <= 1000
            and isinstance(value['receipt'], str) and re_message(value['receipt'])
            and type(value['sent_at']) in (int, float) and row['created_at'] <= value['sent_at'] <= row['created_at'] + 8 * 86400):
        return {'state': 'sent', **value}
    return None


def subscription_option(row):
    target = json.dumps([row['platform'], row['query'], row['feed_url']], ensure_ascii=False)
    return {**{field: row[field] for field in ('id','query','platform','revision')},
            'target_digest': hashlib.sha256(target.encode()).hexdigest()}


def subscription_prompt_options(options):
    return [{field: row[field] for field in ('id','query','platform','revision')} for row in options.values()]


def same_subscription_target(plan, option):
    return bool(option and (plan['target_digest'] == option.get('target_digest') if plan.get('target_digest')
                            else plan['revision'] == option['revision']))


def selected_plan(db, role, offered, decision, value, *, conclusion_check=False):
    if (not (decision in ACTIVE_DECISIONS or decision == 'finish' and conclusion_check)
            or not isinstance(value, dict) or value.keys() != {'subscription_id', 'focus'}
            or not isinstance(value['subscription_id'], str) or value['subscription_id'] not in offered
            or not isinstance(value['focus'], str) or not 2 <= len(value['focus'].strip()) <= 160
            or len(value['focus']) > 160 or any(ord(char) < 32 for char in value['focus'])):
        return None
    sub_id = value['subscription_id']
    row = db.execute('SELECT id,query,platform,feed_url,revision FROM qq_reading_subscriptions WHERE id=? AND character_id=? AND enabled=1',
                     (sub_id, role)).fetchone()
    option = subscription_option(row) if row else None
    if same_subscription_target(offered[sub_id], option):
        return {'subscription_id': sub_id, 'revision': option['revision'], 'target_digest': option['target_digest'],
                'focus': value['focus'].strip()}
    return None


def subscriptions_for(db, role):
    return {row['id']: subscription_option(row) for row in db.execute('''SELECT id,query,platform,feed_url,revision
        FROM qq_reading_subscriptions WHERE character_id=? AND enabled=1 ORDER BY rowid''', (role,))}


def focus_key(value):
    return ''.join(char for char in value.casefold() if char.isalnum())


def order_project_sources(sources, focus):
    """Reorder already returned public candidates using the private focus locally."""
    key = focus_key(focus)
    short_terms = {key[index:index+2] for index in range(len(key)-1)}
    long_terms = {key[index:index+4] for index in range(len(key)-3)}

    def overlap(text):
        if not isinstance(text, str):
            return 0
        cleaned = focus_key(text[:800])
        return sum(term in cleaned for term in short_terms) + 3 * sum(term in cleaned for term in long_terms)

    def relevance(source):
        title = source.get('title') or ''
        description = source.get('summary') or source.get('snippet') or ''
        return 2 * overlap(title) + overlap(description)

    return sorted(sources, key=relevance, reverse=True)


def used_reading_focus(db, role, scope, root_revision):
    return [row['focus'] for row in db.execute('''SELECT json_extract(next_read,'$.focus') AS focus
        FROM qq_character_projects WHERE character_id=? AND scope=? AND root_revision=?
        AND read_run_id<>'' ORDER BY revision DESC''', (role, scope, root_revision)) if row['focus']]


def choice_after_reading(db, role, scope, current, offer, proposal, source_id, *, quiet=False):
    choice = {key: value for key, value in proposal.items() if key not in ('next_read', 'conclusion')}
    decision = choice.get('decision')
    start = offer.get('start', False)
    starting = start and decision == 'start'
    if starting:
        earlier = db.execute("SELECT goal FROM qq_character_projects WHERE character_id=? AND scope=? AND decision='start'",
                             (role, scope))
        if any(focus_key(choice['goal']) == focus_key(row['goal']) for row in earlier):
            return None
    conclusion = conclusion_text(proposal.get('conclusion')) if decision == 'finish' else ''
    plan = selected_plan(db, role, offer['subscriptions'], decision, proposal.get('next_read'),
                         conclusion_check=bool(conclusion and not offer.get('reconsider')))
    if plan:
        focus = focus_key(plan['focus'])
        used = [] if starting else used_reading_focus(db, role, scope, current['root_revision'])
        if not focus or any(focus == focus_key(earlier) for earlier in used):
            plan = None
    if quiet and decision == 'advance':
        if not plan:
            return None
        choice['progress'] = current['progress']
    record = change(current, offer['revision'], {**choice, 'source_id': source_id}, reading=True,
                    new_plan=bool(quiet and plan), reading_start=start, reading_resume=offer.get('resume', False),
                    reading_reconsider=offer.get('reconsider', False))
    if record is None:
        return None
    if not source_id.startswith('p:'):
        record['evidence_quote'] = choice['source_quote']
    if record['decision'] == 'finish':
        record['written_conclusion'] = conclusion
        if (quiet or offer.get('reconsider')) and not conclusion:
            return None
    record['next_read'] = plan
    return record


def chat_source(db, role, bot, peer, turn_id, *, archived_evidence=False):
    return db.execute('''SELECT text,reply,sent_message_id,extra_message_ids,sent_message_parts FROM qq_turns
        WHERE id=? AND character_id=? AND bot_id=? AND user_id=?
        AND state='sent' AND sent_message_id<>'' AND turn_kind='chat' AND (? OR restored_at=0)
        AND NOT EXISTS (SELECT 1 FROM qq_episode_exclusions WHERE kind='private' AND bot_id=?
          AND target_id=? AND character_id=? AND turn_id=?)''',
        (turn_id, role, bot, peer, archived_evidence, bot, peer, role, turn_id)).fetchone()


def project_discussion(db, role, scope, project):
    from server.qq_shared_projects import quote_in_bubbles

    if not project:
        return None
    row = db.execute('''SELECT * FROM qq_character_project_discussions
        WHERE character_id=? AND scope=? AND root_revision=? AND project_revision=?''',
        (role, scope, project['root_revision'], project['revision'])).fetchone()
    if row:
        bot, _, peer = scope.split(':')
        turn = chat_source(db, role, bot, peer, row['turn_id'], archived_evidence=True)
        if turn and row['source_quote'] in turn['text'] and quote_in_bubbles(turn,row['own_words']):
            return row
    return None


def discussion_context(discussion):
    if not discussion:
        return {}
    key = 'open_difference' if discussion['operation'] == 'disagree' else 'settled_difference'
    return {key: {'their_words': discussion['source_quote'], 'your_words': discussion['own_words'],
                  'your_reason': discussion['reason'], 'point': discussion['progress']}}


def discussion_root(db, role, scope, turn_id):
    if not turn_id:
        return None
    found = db.execute('''SELECT root_revision FROM qq_character_project_discussions
        WHERE character_id=? AND scope=? AND turn_id=?''', (role, scope, turn_id)).fetchone()
    if found:
        project = head(db, role, scope, root=found['root_revision'])
        discussion = project_discussion(db, role, scope, project)
        if discussion and discussion['turn_id'] == turn_id:
            return project['root_revision']
    return None


def conclusion_text(value):
    if (isinstance(value, str) and 8 <= len(value.strip()) <= MAX_RESULT_LENGTH
            and len(value) <= MAX_RESULT_LENGTH
            and not any(ord(char) < 32 and char != '\n' for char in value)):
        return value
    return ''


def delivered_excerpt(value, reply):
    text = conclusion_text(value)
    return text if text and text in reply else ''


def adds_new_conclusion(history, source_id, passage, conclusion):
    quote = focus_key(passage)
    updated = focus_key(conclusion)
    return bool(history and quote and updated) and all(
        updated != focus_key(row['written_conclusion'] or row['result_excerpt'])
        and row['source_id'] != source_id
        and quote not in focus_key((old or {}).get('text') or (old or {}).get('quote') or row['evidence_quote'])
        for row, old in history)


class QQCharacterProjects:
    def __init__(self, reflection):
        self.reflection = reflection
        self.private = reflection.private

    def view(self, episode_scope, config, project=None, before=None, *, window=None):
        kind, bot, peer, role = episode_scope
        result = {'character_id': role, 'enabled': False, 'projects': []}
        if kind != 'private':
            return result
        scope = f'{bot}:private:{peer}'
        with closing(self.private.store.connect()) as db, db:
            db.execute('BEGIN')
            episodes = settings_in(db, episode_scope)
            if (not episodes['enabled'] or not episodes['capture']
                    or not self.reflection.settings(db, role)['enabled']
                    or not self.reflection.permitted(db, role, scope, config)):
                return result
            if project is not None:
                row = head(db, role, scope, root=project)
                history = self.history(db, role, scope, config, row)
                if not history:
                    raise HTTPException(404, '项目记录已变化，请重新读取')
                if window:
                    first, last = (day.isoformat() for day in window)
                    history = [(entry, source) for entry, source in history if first <= reading_day(entry['created_at']) <= last]
                if before is not None and not any(entry['revision'] == before for entry, _ in history):
                    raise HTTPException(404, '项目记录已变化，请重新读取')
                ordered = [(entry, source) for entry, source in reversed(history) if before is None or entry['revision'] < before]
                page = ordered[:PROJECT_HISTORY_PAGE]
                steps = []
                for entry, source in page:
                    step = {**facts(entry), 'at': entry['created_at'], 'restored': bool(entry['restored_at'])}
                    if source:
                        step['evidence'] = {'title': source['title'], 'url': source.get('url') or next(iter(source.get('urls', ())), ''),
                                            'quote': source.get('quote') or entry['evidence_quote']}
                    plan = json.loads(entry['next_read'])
                    if plan:
                        step['reading_focus'] = plan['focus']
                    attempt = self.last_reading_attempt(db, role, scope, [(entry, source)], diagnostics=True)
                    if attempt:
                        step['reading_attempt'] = attempt
                    steps.append(step)
                return {'character_id': role, 'enabled': True, 'steps': steps,
                        'next_before': page[-1][0]['revision'] if len(ordered) > len(page) else None}
            subscriptions = subscriptions_for(db, role)
            rows = db.execute('''SELECT p.* FROM qq_character_projects p WHERE p.character_id=? AND p.scope=?
                AND NOT EXISTS (SELECT 1 FROM qq_character_projects newer WHERE newer.character_id=p.character_id
                    AND newer.scope=p.scope AND newer.root_revision=p.root_revision AND newer.revision>p.revision)
                ORDER BY p.revision DESC LIMIT 12''', (role, scope)).fetchall()
            for row in rows:
                history = self.history(db, role, scope, config, row)
                if not history:
                    continue
                project = self.chat_context(history, subscriptions)
                written = next((entry for entry, _ in reversed(history) if entry['written_conclusion']), None)
                if written:
                    project['written_conclusion'] = written['written_conclusion']
                shared = self.shared_result(db, role, scope, history)
                if shared:
                    project['shared_words'] = shared
                conclusions = self.conclusion_history(db, role, scope, history)
                if conclusions:
                    project['conclusion_history'] = conclusions
                attempt = self.last_reading_attempt(db, role, scope, history, diagnostics=True)
                if attempt:
                    project['last_reading_attempt'] = attempt
                project.update(discussion_context(project_discussion(db, role, scope, row)))
                conversation = self.conversation_state(db, role, scope, row['root_revision'])
                if conversation:
                    project['conversation'] = {field:conversation[field] for field in ('state','condition')}
                result['projects'].append({**project, 'id': row['root_revision'], 'at': row['created_at'],
                                           'restored': bool(row['restored_at'])})
        return {**result, 'enabled': True}

    def verified_steps(self, db, role, scope, config, current):
        if current is None:
            return
        bot, _, peer = scope.split(':')
        episode = settings_in(db, ('private', bot, peer, role))
        if not episode['enabled'] or not episode['capture']:
            return
        rows = db.execute('''SELECT * FROM qq_character_projects WHERE character_id=? AND scope=?
            AND root_revision=? AND revision<=? ORDER BY revision''',
            (role, scope, current['root_revision'], current['revision'])).fetchall()
        for row in rows:
            source = None
            if row['source_id'].startswith(WITHDRAWN_READING):
                valid = False
            elif row['source_digest']:
                source_id = row['source_id']
                if source_id.startswith('p:'):
                    source = scheduled_source(db, role, scope, source_id)
                elif source_id.startswith('q:'):
                    source = self.question_source(db, role, scope, source_id, config)
                else:
                    source = self.reflection.source(db, role, source_id, config, archived_evidence=True)
                valid = (bool(source) and source['scope'] == scope and source['digest'] == row['source_digest']
                         and (not row['evidence_quote'] or row['evidence_quote'] in source.get('text', source.get('quote', ''))))
            else:
                turn = chat_source(db, role, bot, peer, row['source_id'], archived_evidence=True)
                valid = (turn is not None
                         and (not row['evidence_quote'] or row['evidence_quote'] in turn['text'])
                         and (not row['result_excerpt'] or delivered_excerpt(row['result_excerpt'], turn['reply'])))
            yield row, source, bool(valid)

    def history(self, db, role, scope, config, current):
        history = []
        for row, source, valid in self.verified_steps(db, role, scope, config, current):
            if not valid:
                return []
            history.append((row, source))
        return history

    def independently_supported_conclusion(self, db, role, scope, config, current, *, written_revision=None):
        if not current or current['decision']!='finish':
            return None
        steps = list(self.verified_steps(db, role, scope, config, current))
        if not steps or steps[-1][0]['revision'] != current['revision']:
            return None
        supported = supported_reading_conclusion(steps)
        if not supported:
            return None
        conclusion, basis, said = supported
        if written_revision is not None and conclusion['revision'] != written_revision:
            return None
        result={'date':reading_day(conclusion['created_at']),'goal':conclusion['goal'],
                'text':conclusion['written_conclusion'],'reason':conclusion['reason'],'basis':basis}
        if said:
            result['said_to_user']=said
        if self.conversation_state(db,role,scope,current['root_revision']):
            result['conversation_on_hold']=True
        return result

    def question_source(self, db, role, scope, source_id, config, *, require_open=False):
        from server.qq_reflection import question_project_source

        def available(note, _refs):
            return self.reflection.live_sources(db, note, config) and (
                not require_open or not self.reflection.experience_clarifications(db, note))

        return question_project_source(db, role, scope, source_id, available, require_open=require_open)

    def question_settled(self, db, note, question, config):
        role, scope = note['character_id'], note['scope']
        rows = db.execute('''SELECT project.* FROM qq_character_projects origin
            JOIN qq_character_projects project USING (character_id,scope,root_revision)
            WHERE origin.character_id=? AND origin.scope=? AND origin.revision=origin.root_revision
            AND origin.source_id LIKE ? AND origin.evidence_quote=?
            AND json_extract(origin.next_read,'$.focus')=?
            AND project.decision IN ('finish','set_aside')
            AND NOT EXISTS (SELECT 1 FROM qq_character_projects later WHERE later.character_id=project.character_id
                AND later.scope=project.scope AND later.root_revision=project.root_revision AND later.revision>project.revision)
            ORDER BY project.revision DESC''',
            (role,scope,f"q:{note['id']}:%",question['question'],question['change_if']))
        return any(self.history(db, role, scope, config, row) for row in rows)

    def visible(self, db, role, scope, config, current):
        return current if self.history(db, role, scope, config, current) else None

    def dated_work(self, episode_scope, window, config):
        kind, bot, peer, role = episode_scope
        scope = f'{bot}:{kind}:{peer}'
        entries = []
        with closing(self.private.store.connect()) as db:
            db.execute('BEGIN')
            if (kind != 'private' or not self.reflection.settings(db, role)['enabled']
                    or not self.reflection.permitted(db, role, scope, config)):
                return entries
            dates = tuple(item.isoformat() for item in window) if window else ()
            step_window = "AND date(p.created_at,'unixepoch','+8 hours') BETWEEN ? AND ?" if dates else ''
            reading_window = "AND date(r.started_at,'unixepoch','+8 hours') BETWEEN ? AND ?" if dates else ''
            steps = db.execute('SELECT p.* FROM qq_character_projects p WHERE p.character_id=? AND p.scope=? '
                + step_window + ' ORDER BY p.created_at DESC,p.revision DESC LIMIT 24', (role, scope, *dates))
            events = [(row['created_at'], False, row) for row in steps]
            outcomes = ','.join('?' for _ in READ_ATTEMPT_OUTCOMES)
            attempts = db.execute('''SELECT p.*,r.started_at AS attempted_at FROM qq_character_projects p
                JOIN qq_reading_runs r ON r.id=p.read_run_id AND r.character_id=p.character_id AND r.scope=p.scope
                WHERE p.character_id=? AND p.scope=? AND r.state IN (''' + outcomes + ') '
                + reading_window + ' ORDER BY r.started_at DESC,p.revision DESC LIMIT 24',
                (role, scope, *READ_ATTEMPT_OUTCOMES, *dates))
            events.extend((row['attempted_at'], True, row) for row in attempts)
            for at, reading, row in sorted(events, key=lambda item:(item[0], item[1], item[2]['revision']), reverse=True):
                history = self.history(db, role, scope, config, row)
                if not history:
                    if reading or not row['written_conclusion']:
                        continue
                    latest = head(db, role, scope, row['root_revision'])
                    kept = self.independently_supported_conclusion(
                        db, role, scope, config, latest, written_revision=row['revision'])
                    if not kept:
                        continue
                    # Attribute the judgment to the day it was written, even if it was shared later.
                    entry = {'date': reading_day(at), 'goal': kept['goal'], 'written_conclusion': kept['text'],
                             'reason': kept['reason'], 'finding': kept['basis']}
                elif reading:
                    _, source = history[-1]
                    attempt = self.last_reading_attempt(db, role, scope, [(row, source)])
                    if not attempt:
                        continue
                    entry = {'date': reading_day(at), 'goal': row['goal'], 'reading_attempt': attempt}
                else:
                    _, source = history[-1]
                    entry = {'date': reading_day(at), **facts(row)}
                    if source:
                        entry['finding'] = {'title':source['title'], 'quote':source.get('quote') or row['evidence_quote']}
                    if row['written_conclusion']:
                        entry['written_conclusion'] = row['written_conclusion']
                    if row['result_excerpt']:
                        delivered = chat_source(db, role, bot, peer, row['source_id'], archived_evidence=True)
                        if delivered and delivered_excerpt(row['result_excerpt'], delivered['reply']):
                            entry['shared_words'] = row['result_excerpt']
                entries.append(entry)
                if len(entries) == 8:
                    break
        return list(reversed(entries))

    def last_completed_result(self, db, role, scope, config, history, root=None):
        row = db.execute("""SELECT * FROM qq_character_projects WHERE character_id=? AND scope=?
            AND decision='finish' AND result_excerpt<>'' AND (? IS NULL OR root_revision=?)
            ORDER BY revision DESC LIMIT 1""", (role, scope, root, root)).fetchone()
        if not row:
            return None
        if (not history or history[-1][0]['revision'] != row['revision']) and not self.history(db, role, scope, config, row):
            return None
        bot, _, peer = scope.split(':')
        source = chat_source(db, role, bot, peer, row['source_id'], archived_evidence=True)
        if source and delivered_excerpt(row['result_excerpt'], source['reply']):
            return row
        return None

    def last_written_history(self, db, role, scope, config, history, completed):
        row = db.execute("""SELECT * FROM qq_character_projects WHERE character_id=? AND scope=?
            AND decision='finish' AND source_digest<>'' AND written_conclusion<>''
            ORDER BY revision DESC LIMIT 1""", (role, scope)).fetchone()
        if not row:
            return []
        root = row['root_revision']
        delivered = (completed if completed and completed['root_revision'] == root
                     else self.last_completed_result(db, role, scope, config, history, root=root))
        if revision(delivered) >= row['revision']:
            return []
        if history and history[-1][0]['revision'] == row['revision']:
            return history
        return self.history(db, role, scope, config, row)

    @staticmethod
    def shared_result(db, role, scope, history):
        """Return the newest confirmed words from either QQ delivery route."""
        bot, _, peer = scope.split(':')
        for row, _ in reversed(history):
            if row['result_excerpt']:
                turn = chat_source(db, role, bot, peer, row['source_id'], archived_evidence=True)
                if turn and delivered_excerpt(row['result_excerpt'], turn['reply']):
                    return row['result_excerpt']
            delivery = recorded_project_share(db, role, scope, row)
            if delivery and delivery['state'] == 'sent':
                return delivery['reply']
        return ''

    @staticmethod
    def conclusion_versions(db, role, scope, history):
        """Recall changes of judgment without treating a delivery as another change."""
        bot, _, peer = scope.split(':')
        versions = []
        deliveries = {}
        previous = None
        for row, source in history:
            written, excerpt = row['written_conclusion'], row['result_excerpt']
            spoken = ''
            if excerpt:
                turn = chat_source(db, role, bot, peer, row['source_id'], archived_evidence=True)
                spoken = delivered_excerpt(excerpt, turn['reply']) if turn else ''
            if spoken and not row['evidence_quote'] and versions and previous == versions[-1]['order']:
                # A later presentation of the written result keeps the original basis and date.
                versions[-1]['said_to_user'] = spoken
            elif written or spoken:
                version = {'date': reading_day(row['created_at']), 'order': row['revision'],
                           'conclusion': written or spoken, 'reason': row['reason']}
                if basis := conclusion_basis(row, source):
                    version['basis'] = basis
                if written:
                    delivery = recorded_project_share(db, role, scope, row)
                    if delivery and delivery['state'] == 'sent':
                        spoken = delivery['reply']
                if spoken:
                    version['said_to_user'] = spoken
                versions.append(version)
            if spoken:
                deliveries[row['revision']] = {**versions[-1], 'said_to_user': spoken}
            previous = row['revision']
        return versions, deliveries

    @classmethod
    def conclusion_history(cls, db, role, scope, history):
        if sum(bool(row['written_conclusion'] or row['result_excerpt']) for row, _ in history) < 2:
            return []
        versions, _ = cls.conclusion_versions(db, role, scope, history)
        if len(versions) < 2:
            return []
        return [versions[0], *versions[1:][-(MAX_CONCLUSION_HISTORY - 1):]]

    def shareable_conclusion(self, db, role, scope, config):
        if not self.reflection.settings(db, role)['enabled'] or not self.reflection.permitted(db, role, scope, config):
            return None
        delivered = self.last_completed_result(db, role, scope, config, [])
        history = self.last_written_history(db, role, scope, config, [], delivered)
        written = history[-1][0] if history else None
        if (written and not written['restored_at'] and not recorded_project_share(db, role, scope, written)
                and not self.conversation_state(db, role, scope, written['root_revision'])):
            return written
        return None

    def situation_conclusions(self, db, role, scope, config, keys=None):
        rows = db.execute("""SELECT p.* FROM qq_character_projects p
            WHERE p.character_id=? AND p.scope=? AND p.decision='finish'
            AND NOT EXISTS (SELECT 1 FROM qq_character_projects newer
                WHERE newer.character_id=p.character_id AND newer.scope=p.scope
                AND newer.root_revision=p.root_revision AND newer.revision>p.revision)
            ORDER BY p.revision DESC LIMIT 12""", (role, scope))
        for current in rows:
            key = f"project:{current['root_revision']}"
            if keys is not None and key not in keys:
                continue
            if self.conversation_state(db, role, scope, current['root_revision']):
                continue
            discussion = project_discussion(db, role, scope, current)
            if discussion and discussion['operation'] == 'disagree':
                continue
            steps = list(self.verified_steps(db, role, scope, config, current))
            if any(not valid for _, _, valid in steps):
                supported = supported_reading_conclusion(steps)
                if supported:
                    row, basis, _ = supported
                    yield key, row['created_at'], current['revision'], {
                        'topic': row['goal'], 'stance': row['written_conclusion'], 'reason': row['reason'],
                        'basis_kind': basis['coverage'],
                    }
                continue
            for row, source, _ in reversed(steps):
                if row['written_conclusion'] and source and source.get('kind') != 'private_reflection':
                    facts = {
                        'topic': row['goal'], 'stance': row['written_conclusion'], 'reason': row['reason'],
                        'basis_kind': source.get('kind') or source.get('coverage'),
                    }
                    if discussion:
                        facts['later_agreement'] = discussion['own_words']
                    yield key, row['created_at'], current['revision'], facts
                    break
                if row['result_excerpt'] and row['evidence_quote']:
                    break

    @staticmethod
    def conversation_state(db, role, scope, root):
        return db.execute('''SELECT state,condition,request_turn,watch_id FROM qq_character_project_conversations
            WHERE character_id=? AND scope=? AND root_revision=?''', (role, scope, root)).fetchone()

    def conversation_links(self, db, role, scope, config):
        links = set()
        for item in db.execute('''SELECT root_revision FROM qq_character_project_conversations
            WHERE character_id=? AND scope=?''', (role, scope)):
            current = head(db, role, scope, root=item['root_revision'])
            for _, source in self.history(db, role, scope, config, current):
                if source:
                    links.update([source['url']] if source.get('url') else source.get('urls',[]))
        return links

    def conversation_anchor(self, db, turn, rows, config):
        from server.qq_peer_proactive import PROJECT_RESULT_PREFIX

        role, scope = turn['character_id'], private_scope(turn)
        if not self.reflection.settings(db, role)['enabled'] or not self.reflection.permitted(db, role, scope, config):
            return None
        root, spoken = None, ''
        if turn['reply_to']:
            root, _, spoken = self.quoted_project_result(db, role, scope, turn) or (None, None, '')
        else:
            held = db.execute('''SELECT DISTINCT c.root_revision FROM qq_character_project_conversations c
                JOIN qq_character_projects p ON p.character_id=c.character_id AND p.scope=c.scope
                    AND p.root_revision=c.root_revision
                WHERE c.character_id=? AND c.scope=? AND (c.request_turn=? OR
                    (length(p.goal)>=4 AND instr(?,p.goal)>0)) LIMIT 2''',
                (role, scope, rows[-1]['id'] if rows else '', turn['text'])).fetchall()
            if len(held) == 1:
                root = held[0]['root_revision']
            elif not held and rows:
                last = db.execute('''SELECT anchor_id,reply,sent_at FROM qq_peer_proactive_runs
                    WHERE bot_id=? AND user_id=? AND character_id=? AND state='sent' AND receipt<>''
                    ORDER BY sent_at DESC,rowid DESC LIMIT 1''',
                    (turn['bot_id'], turn['user_id'], role)).fetchone()
                latest_watch = self.private.peer_proactive.watch.last_delivery(
                    db,(turn['bot_id'],turn['user_id'],role))
                if (last and rows[-1]['created_at'] <= last['sent_at'] <= self.private.clock()
                        and last['sent_at'] > latest_watch
                        and self.private.clock() - last['sent_at'] < 86400
                        and last['anchor_id'].startswith(PROJECT_RESULT_PREFIX)):
                    row = db.execute('''SELECT root_revision FROM qq_character_projects WHERE character_id=?
                        AND scope=? AND revision=? AND written_conclusion<>'' AND restored_at=0''',
                        (role, scope, last['anchor_id'].removeprefix(PROJECT_RESULT_PREFIX))).fetchone()
                    if row:
                        root, spoken = row['root_revision'], last['reply']
        if root is None:
            return None
        current = head(db, role, scope, root=root)
        history = self.history(db, role, scope, config, current)
        if not history:
            return None
        topics = list(dict.fromkeys(source['title'] for _, source in reversed(history) if source and source.get('title')))[:4]
        saved = self.conversation_state(db, role, scope, root)
        return {'root':root,'goal':current['goal'],'spoken':spoken,'revision':current['revision'],
                'state':saved['state'] if saved else '', 'condition':saved['condition'] if saved else '', 'public_titles':topics}

    def conversation_offer(self, turn, rows, config):
        with closing(self.private.store.connect()) as db:
            anchor = self.conversation_anchor(db, turn, rows, config)
        if anchor is None:
            return None
        topic = self.private.store.topic(turn['bot_id'],turn['user_id'],turn['character_id'])['revision']
        return {'anchor':anchor,'rows':rows,'topic':topic,
                'reference':CONVERSATION_CONTRACT+json.dumps(anchor,ensure_ascii=False)}

    def complete_conversation(self, turn, offer, choice, config, original, reply):
        from server.qq_reading_watch import same_scope, valid_field

        with closing(self.private.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            action = choice.get('action') if isinstance(choice, dict) else None
            anchor = self.conversation_anchor(db, turn, offer['rows'], config) if offer else None
            topic = self.private.store.topic(*same_scope(turn))['revision']
            valid = (anchor is not None and anchor == offer['anchor'] and action in ('hold','wait','resume')
                     and topic == offer['topic']
                     and set(choice) == {'action','quote','condition','author','subject'} and valid_field(choice['quote'],200)
                     and len(choice['quote'].strip())>=2 and choice['quote'] in turn['text']
                     and valid_field(choice['condition'],100)
                     and all(valid_field(choice[key],60) for key in ('author','subject'))
                     and (2 <= len(choice['condition'].strip()) and (choice['condition'] in choice['quote']
                          or anchor['state']=='wait' and choice['condition']==anchor['condition'] and choice['author'])
                          if action=='wait' else not any(choice[key] for key in ('condition','author','subject')))
                     and (action != 'resume' or bool(anchor['state'])))
            if not valid:
                original = reply = '你指的是刚才哪个话题？'
            if valid:
                values = (turn['character_id'],private_scope(turn),anchor['root'])
                watch = self.private.peer_proactive.watch
                previous = self.conversation_state(db,*values)
                if previous and previous['watch_id']:
                    watch.cancel(db,same_scope(turn),previous['watch_id'])
                if action == 'resume':
                    db.execute('DELETE FROM qq_character_project_conversations WHERE character_id=? AND scope=? AND root_revision=?', values)
                else:
                    watch_id = ''
                    if action == 'wait':
                        author, subject = choice['author'].strip(), choice['subject'].strip()
                        if (len(author)>=2 and author in choice['quote'] and '://' not in author and len(subject)>=2
                                and any(subject in title for title in anchor['public_titles'])):
                            request = {'action':'start','topic':subject,'milestone':'','quote':choice['quote']}
                            inputs = {'subject_texts':anchor['public_titles'],'share':None}
                            original = reply = watch.start(db,turn,request,inputs,config,self.private.clock(),source_author=author)
                            pending = db.execute('SELECT id FROM qq_reading_watches WHERE request_turn=?',(turn['id'],)).fetchone()
                            watch_id = pending['id'] if pending else ''
                        else:
                            original = reply = ('好，先放放。你说的是这位作者的哪篇文章，或者哪个公开作品？'
                                                if len(author)>=2 and author in choice['quote']
                                                else '好，这件事先放放。你知道是哪位作者，或者手上有原文吗？')
                    db.execute('''INSERT INTO qq_character_project_conversations VALUES (?,?,?,?,?,?,?)
                        ON CONFLICT(character_id,scope,root_revision) DO UPDATE SET
                        state=excluded.state,condition=excluded.condition,request_turn=excluded.request_turn,
                        watch_id=excluded.watch_id''', (*values,action,choice['condition'],turn['id'],watch_id))
            if not self.private.store.generated_in_transaction(db,turn['id'],original,reply):
                db.rollback()
                return None
            return reply

    @staticmethod
    def chat_context(history, subscriptions):
        if not history:
            return None
        current = history[-1][0]
        context = facts(current)
        original_goal = history[0][0]['goal']
        if original_goal != current['goal']:
            context['initial_goal'] = original_goal
        findings, changes, seen = [], [], set()
        for row, source in reversed(history):
            if not source and row['evidence_quote'] and 'conversation_evidence' not in context:
                context['conversation_evidence'] = {'their_words': row['evidence_quote'], 'your_reason': row['reason'],
                                                    'your_conclusion': row['result_excerpt']}
            if source and source.get('kind') == 'private_reflection':
                context['starting_question'] = source['quote']
            elif source and len(findings) < MAX_RECALLED_FINDINGS:
                url = source['url'] if 'url' in source else source['urls'][0]
                quote = source.get('quote') or row['evidence_quote']
                if quote and url not in seen:
                    seen.add(url)
                    findings.append({'url': url, 'title': source['title'], 'quote': quote,
                                     'kind': source.get('kind') or source['coverage'],
                                     'learned': row['progress'], 'why_it_helped': row['reason'],
                                     'date': reading_day(row['created_at']), 'order': row['revision']})
            if row['decision'] in ('revise', 'set_aside', 'resume') and len(changes) < MAX_RECALLED_REVISIONS:
                changes.append({'date': reading_day(row['created_at']), 'order': row['revision'],
                                'decision': row['decision'], 'goal': row['goal'], 'reason': row['reason']})
            if len(findings) == MAX_RECALLED_FINDINGS and len(changes) == MAX_RECALLED_REVISIONS:
                break
        if findings:
            context['findings'] = list(reversed(findings))
        if changes:
            context['changes_of_direction'] = list(reversed(changes))
        plan = json.loads(current['next_read'])
        if plan and not current['read_run_id']:
            if current['restored_at']:
                context['archived_reading'] = plan['focus']
            elif same_subscription_target(plan, subscriptions.get(plan['subscription_id'])):
                context['planned_reading'] = plan['focus']
        return context

    @staticmethod
    def last_reading_attempt(db, role, scope, history, *, diagnostics=False):
        for row, _ in reversed(history):
            if not row['read_run_id']:
                continue
            plan = json.loads(row['next_read'])
            if not plan:
                continue
            run = db.execute('''SELECT started_at,state,knowledge,diagnostics FROM qq_reading_runs
                WHERE id=? AND character_id=? AND scope=? AND subscription_id=?''',
                (row['read_run_id'], role, scope, plan['subscription_id'])).fetchone()
            if run and run['state'] in READ_ATTEMPT_OUTCOMES:
                outcome = READ_ATTEMPT_OUTCOMES[run['state']]
                if run['state'] == 'saved' and not run['knowledge']:
                    outcome = 'material_checked_without_a_new_finding'
                result = {'question': plan['focus'], 'date': reading_day(run['started_at']), 'what_happened': outcome}
                if diagnostics and run['diagnostics']:
                    try:
                        log = json.loads(run['diagnostics'])
                    except (ValueError, TypeError):
                        log = None
                    if isinstance(log, dict) and log.get('own_project') is True:
                        result['diagnostics'] = log
                return result
        return None

    def quoted_project_result(self, db, role, scope, turn):
        if not turn.get('reply_to'):
            return None
        from server.qq_peer_proactive import PROJECT_RESULT_PREFIX, quoted_run

        quote = self.private.store.quote(turn, include_turn_id=True)
        if not quote:
            archived = db.execute('''SELECT * FROM qq_character_projects WHERE character_id=? AND scope=?
                AND json_valid(archived_share) AND json_extract(archived_share,'$.receipt')=? LIMIT 2''',
                (role, scope, turn['reply_to'])).fetchall()
            if len(archived) == 1:
                delivery = recorded_project_share(db, role, scope, archived[0], has_deliveries=False)
                if delivery:
                    return archived[0]['root_revision'], archived[0]['revision'], delivery['reply']
            return None
        if quote['speaker'] != 'assistant':
            return None
        if quote.get('turn_id'):
            row = db.execute('''SELECT root_revision,revision,result_excerpt FROM qq_character_projects WHERE character_id=? AND scope=?
                AND source_id=? AND result_excerpt<>'' ORDER BY revision DESC LIMIT 1''', (role, scope, quote['turn_id'])).fetchone()
            if row:
                excerpt, reply = row['result_excerpt'].strip(), (quote.get('text') or '').strip()
                text = excerpt if excerpt in reply else reply if reply and reply in excerpt else ''
                if text:
                    return row['root_revision'], row['revision'], text
            return None
        else:
            sent = quoted_run(db, turn)
            if not sent or not sent['anchor_id'].startswith(PROJECT_RESULT_PREFIX):
                return None
            version = sent['anchor_id'].removeprefix(PROJECT_RESULT_PREFIX)
            row = db.execute('''SELECT root_revision,revision FROM qq_character_projects WHERE character_id=? AND scope=?
                AND revision=? AND written_conclusion<>'' AND restored_at=0''', (role, scope, version)).fetchone()
        return (row['root_revision'], row['revision'], sent['reply']) if row else None

    def named_earlier_project(self, db, role, scope, current, config, turn, quoted_root, recent_root):
        root = quoted_root
        carried = False
        if root is None:
            matches = db.execute('''WITH names AS (
                SELECT root_revision,goal AS label FROM qq_character_projects WHERE character_id=? AND scope=?
                UNION ALL
                SELECT p.root_revision,r.title FROM qq_character_projects p JOIN qq_reading_runs r
                    ON r.id=p.read_run_id AND r.character_id=p.character_id AND r.scope=p.scope
                WHERE p.character_id=? AND p.scope=? AND r.state='saved'
                ) SELECT root_revision,max(length(label)) AS weight FROM names
                WHERE length(label)>=4 AND instr(lower(?),lower(label))>0
                GROUP BY root_revision ORDER BY weight DESC LIMIT 2''', (role,scope,role,scope,turn['text'])).fetchall()
            if len(matches) == 2 and matches[0]['weight'] == matches[1]['weight']:
                return None, None, False
            root = matches[0]['root_revision'] if matches else recent_root
            carried = not matches and root is not None
        if root is None or (current and current['root_revision'] == root):
            return None, None, False
        row = head(db, role, scope, root=root)
        history = self.history(db, role, scope, config, row)
        context = self.chat_context(history, {})
        if not context:
            kept=self.independently_supported_conclusion(db,role,scope,config,row)
            if kept:
                return (root, revision(row)), {'goal':row['goal'], 'decision':'finish',
                                               'latest_supported_conclusion':kept}, False
            return None, None, False
        attempt = self.last_reading_attempt(db, role, scope, history)
        if attempt:
            context['last_reading_attempt'] = attempt
        shared = self.shared_result(db, role, scope, history)
        if shared:
            context['shared_words'] = shared
        written = next((entry for entry, _ in reversed(history) if entry['written_conclusion']), None)
        if written:
            context['conclusion'] = written['written_conclusion']
        conclusions = self.conclusion_history(db, role, scope, history)
        if conclusions:
            context['conclusion_history'] = conclusions
        context.update(discussion_context(project_discussion(db, role, scope, row)))
        return (root, revision(row)), context, carried

    def chat_offer(self, turn, config, episode, *, project_conversation=None, dialogue_turn=None, situations=()):
        if not episode and not turn.get('reply_to'):
            return None
        role, scope = turn['character_id'], private_scope(turn)
        with closing(self.private.store.connect()) as db:
            cfg = self.reflection.settings(db, role)
            if not cfg['enabled'] or not self.reflection.permitted(db, role, scope, config):
                return None
            current = head(db, role, scope)
            quoted, quoted_revision, quoted_text = self.quoted_project_result(db, role, scope, turn) or (None, None, '')
            quoted_discussion = None
            if quoted is None and turn['reply_to'] and dialogue_turn is not None:
                reply = self.private.store.quote(turn, include_turn_id=True)
                if reply and reply['speaker'] == 'assistant':
                    quoted_discussion = discussion_root(db, role, scope, reply.get('turn_id'))
                    quoted = quoted_discussion
            if not episode and quoted is None:
                return None
            recent_discussion = discussion_root(db, role, scope, dialogue_turn) if not turn['reply_to'] else None
            if episode and recent_discussion is None and not turn['reply_to'] and situations:
                hits = [item for item in situations if item['id'].startswith('project:')]
                if len(hits) == 1 and self.reflection.situation_allowed(db,role,scope,config):
                    hit = hits[0]
                    matches = self.situation_conclusions(db,role,scope,config,{hit['id']})
                    if any((version,facts) == (hit['revision'],hit['facts']) for _,_,version,facts in matches):
                        recent_discussion = int(hit['id'].removeprefix('project:'))
            use_current = bool(episode or current and current['root_revision'] == quoted)
            history = self.history(db, role, scope, config, current) if use_current else []
            subscriptions = subscriptions_for(db, role)
            context = self.chat_context(history, subscriptions)
            named, earlier, carried = self.named_earlier_project(db, role, scope, current, config, turn,
                                                                 quoted, recent_discussion)
            quoted_conclusion = None
            if quoted_text and (earlier or history):
                quoted_history = (self.history(db, role, scope, config, head(db, role, scope, root=quoted))
                                  if earlier else history)
                _, deliveries = self.conclusion_versions(db, role, scope, quoted_history)
                quoted_conclusion = deliveries.get(quoted_revision)
            if earlier:
                context = {**(context or {}), 'named_earlier_project': earlier}
            supported=earlier.get('latest_supported_conclusion') if earlier else None
            if not earlier and use_current and not history:
                supported=self.independently_supported_conclusion(db,role,scope,config,current)
                if supported:
                    context={'latest_supported_conclusion':supported}
            if history and not named:
                conclusions = self.conclusion_history(db, role, scope, history)
                if conclusions:
                    context['conclusion_history'] = conclusions
            if not episode and not context:
                return None
            attempt = self.last_reading_attempt(db, role, scope, history)
            if attempt:
                context['last_reading_attempt'] = attempt
            completed = self.last_completed_result(db, role, scope, config, history) if use_current else None
            written_history = self.last_written_history(db, role, scope, config, history, completed) if use_current else []
            written, written_source = written_history[-1] if written_history else (None, None)
            written_basis = conclusion_basis(written, written_source) if written else None
            proactive = recorded_project_share(db, role, scope, written) if written else None
            written_on_hold = bool(written and self.conversation_state(db, role, scope, written['root_revision']))
            previously_shared = ''
            if written and history and history[-1][0]['root_revision'] == written['root_revision']:
                earlier_history = [(entry, source) for entry, source in history if entry['revision'] < written['revision']]
                previously_shared = self.shared_result(db, role, scope, earlier_history)
            current_conclusion = bool(history and current['decision'] == 'finish'
                                      and (current['written_conclusion'] or revision(completed) == revision(current)))
            discussion = project_discussion(db, role, scope, current) if current_conclusion and not named else None
            if discussion:
                context.update(discussion_context(discussion))
            can_address = bool(episode or project_conversation or quoted_discussion)
            earlier_discussion = bool(can_address and named and earlier['decision'] == 'finish' and earlier.get('shared_words'))
            discussion_only = earlier_discussion and not carried
            can_reconsider = current_conclusion and not named and can_address
            discussion_target = (current['root_revision'], revision(current)) if can_reconsider else None
            if earlier_discussion:
                discussion_target = named
                discussion = project_discussion(db, role, scope, head(db, role, scope, root=named[0]))
            current_update = bool(episode and (not named or carried))
            can_record_result = can_reconsider or bool(current_update and history and (
                current['decision'] in ACTIVE_DECISIONS or current['decision'] == 'finish' and not current['result_excerpt']))
            capture_revision = (episode['settings']['revision'] if episode else
                                settings_in(db, ('private', turn['bot_id'], turn['user_id'], role))['revision'])
        if completed:
            context = {**(context or {}), 'last_completed_result': {
                'goal': completed['goal'], 'date': reading_day(completed['created_at']), 'text': completed['result_excerpt'],
            }}
        if written:
            context = {**(context or {}), 'written_conclusion': {
                'goal': written['goal'], 'date': reading_day(written['created_at']), 'text': written['written_conclusion'],
                'reason': written['reason'],
            }}
            if written_basis:
                context['written_conclusion']['basis'] = written_basis
            if previously_shared:
                context['written_conclusion']['previously_shared'] = previously_shared
            if written_on_hold:
                context['written_conclusion']['conversation_on_hold'] = True
            if proactive and proactive['state'] == 'sent':
                context['written_conclusion']['actually_shared'] = {
                    'date': reading_day(proactive['sent_at']), 'text': proactive['reply'],
                }
        verified_quote = quoted is not None and (bool(earlier) or bool((history or supported) and current['root_revision'] == quoted))
        if verified_quote and quoted_text:
            if not supported or quoted_revision == (named[1] if named else revision(current)):
                context['quoted_project_words'] = quoted_text
            if quoted_conclusion:
                context['quoted_conclusion'] = quoted_conclusion
        reference = REFERENCE + json.dumps(context, ensure_ascii=False)
        if current_update:
            reference += CHAT_CONTRACT
        if current_update and subscriptions:
            reference += NEXT_READ_CONTRACT + json.dumps(subscription_prompt_options(subscriptions), ensure_ascii=False)
        if can_record_result and current_update:
            reference += FINISHED_RESULT_CONTRACT
        if can_reconsider:
            reference += CHAT_RECONSIDER_CONTRACT + CHAT_DIFFERENCE_CONTRACT
        elif earlier_discussion:
            reference += EARLIER_DISCUSSION_CONTRACT + CHAT_DIFFERENCE_CONTRACT
        return {'reflection_revision': cfg['revision'], 'expected': revision(current),
                'has_history': bool(history), 'completed_revision': revision(completed),
                'written_revision': revision(written), 'can_record_result': can_record_result,
                'can_update': current_update or can_reconsider or discussion_only, 'can_reconsider': can_reconsider,
                'discussion_target': discussion_target, 'discussion_only': discussion_only,
                'discussion_turn': discussion['turn_id'] if discussion else '',
                'capture_revision': capture_revision, 'quote_only': not episode,
                'named_earlier': named, 'subscriptions': subscriptions if current_update else {},
                'supported_conclusion': supported,
                'quoted_result': (context or {}).get('quoted_project_words',''), 'quoted_revision': quoted_revision,
                'reference': reference}

    def chat_valid(self, turn, offer, config):
        if not offer or not (offer['has_history'] or offer['completed_revision'] or offer['written_revision']
                             or offer['named_earlier'] or offer.get('supported_conclusion')):
            return True
        role, scope = turn['character_id'], private_scope(turn)
        latest = self.private.config_provider() if self.private.config_provider else config
        with closing(self.private.store.connect()) as db:
            cfg = self.reflection.settings(db, role)
            if (not cfg['enabled'] or cfg['revision'] != offer['reflection_revision']
                    or not self.reflection.permitted(db, role, scope, latest)):
                return False
            current = head(db, role, scope)
            history = self.history(db, role, scope, latest, current) if offer['has_history'] else []
            if offer['has_history'] and (revision(current) != offer['expected'] or not history):
                return False
            discussion_project = current
            supported=offer.get('supported_conclusion')
            if offer['named_earlier']:
                root, offered_revision = offer['named_earlier']
                previous = head(db, role, scope, root=root)
                if (revision(previous) != offered_revision
                        or not (supported or self.history(db, role, scope, latest, previous))):
                    return False
                discussion_project = previous
            if supported:
                expected_revision=offer['named_earlier'][1] if offer['named_earlier'] else offer['expected']
                if (revision(discussion_project)!=expected_revision
                        or self.independently_supported_conclusion(db,role,scope,latest,discussion_project)!=supported):
                    return False
            if offer['discussion_target']:
                discussion = project_discussion(db, role, scope, discussion_project)
                if (discussion['turn_id'] if discussion else '') != offer['discussion_turn']:
                    return False
            if offer['quoted_result']:
                quoted = self.quoted_project_result(db, role, scope, turn)
                if not quoted or quoted[1:] != (offer['quoted_revision'], offer['quoted_result']):
                    return False
            completed = self.last_completed_result(db, role, scope, latest, history)
            if offer['completed_revision'] and offer['completed_revision'] != revision(completed):
                return False
            if not offer['written_revision']:
                return True
            written = self.last_written_history(db, role, scope, latest, history, completed)
            return bool(written and written[-1][0]['revision'] == offer['written_revision'])

    def stage_chat(self, turn, offer, proposal, episode, config):
        if not offer or not offer['can_update'] or not isinstance(proposal, dict):
            return
        role, scope = turn['character_id'], private_scope(turn)
        choice = {key: value for key, value in proposal.items() if key not in ('next_read', 'result_excerpt')}
        decision = choice.get('decision')
        reconsidering = offer['can_reconsider'] and decision == 'finish'
        discussion_target = offer['discussion_target'] if decision in ('disagree', 'settle') else None
        if not discussion_target and (offer['discussion_only'] or (offer['quote_only'] and not reconsidering)):
            return
        root, expected = discussion_target or (None, offer['expected'])
        try:
            with closing(self.private.store.connect()) as db, db:
                db.execute('BEGIN IMMEDIATE')
                current = head(db, role, scope, root=root)
                cfg = self.reflection.settings(db, role)
                capture = settings_in(db, ('private', turn['bot_id'], turn['user_id'], role))
                if (revision(current) != expected or not cfg['enabled']
                        or cfg['revision'] != offer['reflection_revision']
                        or not capture['enabled'] or not capture['capture']
                        or capture['revision'] != offer['capture_revision']
                        or not self.reflection.permitted(db, role, scope, config)):
                    return
                history = self.history(db, role, scope, config, current)
                previous = current if history else None
                plan = selected_plan(db, role, offer['subscriptions'], decision, proposal.get('next_read'))
                prior_plan = json.loads(previous['next_read']) if previous else None
                repeats_plan = (plan and prior_plan and prior_plan['subscription_id'] == plan['subscription_id']
                                and prior_plan['focus'] == plan['focus'] and same_subscription_target(prior_plan,plan))
                new_plan = bool(plan and (not previous or previous['restored_at'] or previous['read_run_id']
                                          or not repeats_plan))
                record = change(previous, expected, choice, new_plan=new_plan,
                                chat_reconsider=reconsidering, discussion=bool(discussion_target))
                sources = [turn] if offer['quote_only'] else episode['sources']
                if record is None or sum(proposal['source_quote'] in item['text'] for item in sources) != 1:
                    return
                row = db.execute("SELECT reply FROM qq_turns WHERE id=? AND state='generated'", (turn['id'],)).fetchone()
                if row and proposal['own_words'] in row['reply']:
                    if discussion_target:
                        previous_discussion = project_discussion(db, role, scope, previous)
                        previous_turn = previous_discussion['turn_id'] if previous_discussion else ''
                        difference = previous_discussion and previous_discussion['operation'] == 'disagree'
                        first_qualification = not previous_discussion and discussion_target == offer['named_earlier']
                        if (previous_turn != offer['discussion_turn'] or proposal.get('next_read') is not None
                                or proposal.get('result_excerpt') is not None or not focus_key(record['source_quote'])
                                or (decision == 'settle' and not (difference or first_qualification))
                                or (decision == 'disagree' and difference and
                                    focus_key(previous_discussion['source_quote']) == focus_key(record['source_quote']))):
                            return
                        record.update(previous_turn=previous_turn, discussion_root=root)
                    else:
                        record['next_read'] = plan
                        if record['decision'] == 'finish' and offer['can_record_result']:
                            record['result_excerpt'] = delivered_excerpt(proposal.get('result_excerpt'), row['reply'])
                        if reconsidering:
                            quote = proposal['source_quote']
                            if not adds_new_conclusion(history, turn['id'], quote, record.get('result_excerpt', '')):
                                return
                            record.update(needs_result=True, evidence_quote=quote)
                        if record.get('needs_result') and not record.get('result_excerpt'):
                            return
                    db.execute('INSERT OR IGNORE INTO qq_character_project_pending VALUES(?,?,?,?,?,?)',
                               (turn['id'], expected, cfg['revision'], capture['revision'],
                                proposal['own_words'], json.dumps(record, ensure_ascii=False)))
        except sqlite3.Error:
            logging.getLogger(__name__).warning('QQ character project update could not be staged')

    def take_scheduled(self, run, config):
        role = run['character_id']
        if (run.get('reading_question') or run.get('retry_of') or not config.get('enabled')
                or not self.reflection.reading.interests.budget_available(role)):
            return None
        with closing(self.private.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            cfg = self.reflection.settings(db, role)
            if not cfg['enabled']:
                return None
            subscription = db.execute('''SELECT id,query,platform,feed_url,revision FROM qq_reading_subscriptions
                WHERE id=? AND character_id=? AND enabled=1''',(run['id'],role)).fetchone()
            if not subscription or subscription['revision'] != run['revision']:
                return None
            option = subscription_option(subscription)

            def candidates():
                rows = db.execute('''SELECT p.* FROM qq_character_projects p
                    WHERE p.character_id=? AND p.read_run_id='' AND p.restored_at=0
                    AND p.decision IN ('start','advance','revise','resume','finish')
                    AND json_extract(p.next_read,'$.subscription_id')=?
                    AND NOT EXISTS (SELECT 1 FROM qq_character_projects next WHERE next.character_id=p.character_id
                      AND next.scope=p.scope AND next.revision>p.revision)
                    ORDER BY p.created_at,p.scope''', (role, run['id'])).fetchall()
                yield from (row for row in rows if same_subscription_target(json.loads(row['next_read']), option))
                waiting = self.start_waiting_question(db,role,run,config)
                if waiting:
                    yield waiting

            for row in candidates():
                scope = row['scope']
                bot, _, peer = scope.split(':')
                reconsider = row['decision'] == 'finish'
                if (not self.reflection.reading.question_allowed(role, bot, peer, config)
                        or reconsider and self.conversation_state(db, role, scope, row['root_revision'])):
                    continue
                context = self.chat_context(self.scheduled_history(db, role, scope, config, row), {})
                if not context:
                    continue
                if reconsider:
                    context['previous_conclusion'] = row['written_conclusion'] or row['result_excerpt']
                changed = db.execute("""UPDATE qq_reading_runs SET scope=?, source_turn_id=?
                    WHERE id=? AND state='checking' AND scope=''""", (scope, row['source_id'], run['run_id'])).rowcount
                if not changed:
                    return None
                db.execute('UPDATE qq_character_projects SET read_run_id=? WHERE character_id=? AND scope=? AND revision=?',
                           (run['run_id'], role, scope, row['revision']))
                return {'scope': scope, 'revision': row['revision'], 'settings_revision': cfg['revision'],
                        'focus': json.loads(row['next_read'])['focus'], 'facts': context,
                        'subscriptions': {} if reconsider else subscriptions_for(db, role), 'reconsider': reconsider,
                        'used_focus': used_reading_focus(db, role, scope, row['root_revision'])[:8]}
        return None

    def scheduled_history(self, db, role, scope, config, row):
        source_id = row['source_id']
        if source_id.startswith('q:') and not self.question_source(db, role, scope, source_id, config, require_open=True):
            return []
        return self.history(db, role, scope, config, row)

    def scheduled_head(self, db, run, offer, config):
        role, scope = run['character_id'], offer['scope']
        bot, _, peer = scope.split(':')
        cfg = self.reflection.settings(db, role)
        if (not cfg['enabled'] or cfg['revision'] != offer['settings_revision']
                or not self.reflection.reading.question_allowed(role, bot, peer, config)):
            return None
        current = head(db, role, scope)
        if current and current['revision'] == offer['revision'] and current['read_run_id'] == run['run_id']:
            if offer['reconsider'] and self.conversation_state(db, role, scope, current['root_revision']):
                return None
            if self.scheduled_history(db, role, scope, config, current):
                return current
        return None

    def scheduled_valid(self, run, offer, config):
        if not offer:
            return True
        with closing(self.private.store.connect()) as db:
            return self.scheduled_head(db, run, offer, config) is not None

    def defer_unstarted_reading(self, run, offer, config):
        """Keep the plan when conversation interrupts discovery before model use."""
        role, scope, run_id = run['character_id'], offer['scope'], run['run_id']
        with closing(self.private.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            pending = db.execute("""SELECT 1 FROM qq_reading_runs WHERE id=? AND scope=?
                AND state='checking' AND model_claimed=0""", (run_id, scope)).fetchone()
            if not pending:
                return False
            sub = db.execute('SELECT enabled,revision FROM qq_reading_subscriptions WHERE id=?', (run['id'],)).fetchone()
            if not sub or not sub['enabled'] or sub['revision'] != run['revision']:
                return False
            current = self.scheduled_head(db, run, offer, config)
            if not current:
                return False
            db.execute('UPDATE qq_character_projects SET read_run_id=? WHERE character_id=? AND scope=? AND revision=?',
                       ('', role, scope, current['revision']))
            db.execute("UPDATE qq_reading_runs SET state='yielded' WHERE id=?", (run_id,))
            return True

    def complete_scheduled(self, run, offer, evidence, proposal, config):
        role, scope, run_id = run['character_id'], offer['scope'], run['run_id']
        store = self.reflection.reading.store
        with closing(self.private.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            current = self.scheduled_head(db, run, offer, config)
            pending = db.execute("SELECT state FROM qq_reading_runs WHERE id=? AND scope=?", (run_id, scope)).fetchone()
            sub = db.execute('SELECT enabled,revision FROM qq_reading_subscriptions WHERE id=?', (run['id'],)).fetchone()
            if (not current or not pending or pending['state'] != 'generating'
                    or not sub or not sub['enabled'] or sub['revision'] != run['revision']):
                return False
            record = None
            quote = ''
            source_id = 'p:' + run_id
            if isinstance(proposal, dict):
                candidate = proposal.get('source_quote')
                if isinstance(candidate, str) and 2 <= len(candidate.strip()) <= 160 and candidate in material_from(evidence):
                    record = choice_after_reading(db, role, scope, current, offer, proposal, source_id)
                    if record and offer['reconsider'] and not adds_new_conclusion(
                            self.history(db, role, scope, config, current), source_id, candidate,
                            record['written_conclusion']):
                        record = None
                    if record:
                        quote = candidate
            store.complete_in_transaction(db, run_id, 'saved', evidence, knowledge=quote)
            if record:
                source = scheduled_source(db, role, scope, source_id)
                insert(db, role, scope, record, source_id, source['digest'], self.private.clock())
        return True

    def question_reading_options(self, db, role, scope, config):
        bot, _, peer = scope.split(':')
        if not self.reflection.reading.question_allowed(role, bot, peer, config):
            return {}
        return subscriptions_for(db, role)

    def start_waiting_question(self, db, role, run, config):
        rows = db.execute("""SELECT n.* FROM qq_reflection_notes n WHERE n.character_id=? AND n.scope<>''
            AND n.restored_at=0 AND n.blocked=0 AND n.state<>'retired'
            AND json_extract(n.exploration,'$.reading_plan.subscription_id')=?
            AND NOT EXISTS (SELECT 1 FROM qq_reflection_notes newer WHERE newer.id=n.id AND newer.revision>n.revision)
            AND NOT EXISTS (SELECT 1 FROM qq_character_projects p WHERE p.character_id=n.character_id
                AND p.scope=n.scope AND p.source_id LIKE 'q:' || n.id || ':%'
                AND p.evidence_quote=json_extract(n.exploration,'$.question'))
            ORDER BY n.created_at,n.scope""",(role,run['id'])).fetchall()
        for note in rows:
            if self.start_from_question(db,note,config):
                return head(db,role,note['scope'])

    def waiting_question_subscription(self,db,note,config):
        from server.qq_reflection import saved_experience_question, saved_question_plan

        if 'restored_at' in note.keys() and note['restored_at']:
            return None
        plan=saved_question_plan(note)
        question=saved_experience_question(note)
        if not plan or not question:
            return None
        role,scope=note['character_id'],note['scope']
        bot,_,peer=scope.split(':')
        if not self.reflection.reading.question_allowed(role,bot,peer,config):
            return None
        row=db.execute("""SELECT id,query,platform,feed_url,revision FROM qq_reading_subscriptions
            WHERE character_id=? AND id=? AND enabled=1
            AND NOT EXISTS (SELECT 1 FROM qq_character_projects p WHERE p.character_id=? AND p.scope=?
                AND p.source_id LIKE ? AND p.evidence_quote=?)""",
            (role,plan['subscription_id'],role,scope,f"q:{note['id']}:%",question['question'])).fetchone()
        option=subscription_option(row) if row else None
        return option if same_subscription_target(plan,option) else None

    def start_from_question(self, db, note, config):
        from server.qq_reflection import saved_experience_question

        role, scope = note['character_id'], note['scope']
        current = head(db, role, scope)
        if current and current['decision'] in ACTIVE_DECISIONS:
            return
        subscription=self.waiting_question_subscription(db,note,config)
        if not subscription:
            return
        subscription_id=subscription['id']
        source_id = f"q:{note['id']}:{note['revision']}"
        source = self.question_source(db, role, scope, source_id, config, require_open=True)
        if not source:
            return
        question = saved_experience_question(note)
        offer = {'start': True, 'revision': revision(current), 'subscriptions': {subscription_id:subscription}}
        goal, reason = question['question'], note['reason']
        if len(goal) > LENGTHS['goal']:
            goal = goal[:LENGTHS['goal']-1] + '…'
        if len(reason) > LENGTHS['reason']:
            reason = reason[:LENGTHS['reason']-1] + '…'
        proposal = {'decision': 'start', 'goal': goal, 'reason': reason,
                    'progress': '有了想继续弄明白的问题。', 'source_quote': source['quote'],
                    'next_read': {'subscription_id': subscription_id, 'focus': question['change_if']}}
        record = choice_after_reading(db, role, scope, current, offer, proposal, source_id)
        if record and record['next_read']:
            insert(db, role, scope, record, source_id, source['digest'], self.private.clock())
            return True

    def reading_offer(self, db, role, scope, config):
        if ':private:' not in scope:
            return None
        bot, _, peer = scope.split(':')
        episode = settings_in(db, ('private', bot, peer, role))
        if not episode['enabled'] or not episode['capture'] or not self.reflection.permitted(db, role, scope, config):
            return None
        current = head(db, role, scope)
        subscriptions = subscriptions_for(db, role)
        if current and current['decision'] in ACTIVE_DECISIONS:
            context = self.chat_context(self.history(db, role, scope, config, current), subscriptions)
            if context:
                return {'revision': current['revision'], 'facts': context, 'subscriptions': subscriptions,
                        'used_focus': used_reading_focus(db, role, scope, current['root_revision'])[:8]}
            return None
        history = self.history(db, role, scope, config, current)
        conclusion = (current['written_conclusion'] or current['result_excerpt']
                      if history and current['decision'] == 'finish' else '')
        shelved = bool(history and current['decision'] == 'set_aside')
        context = self.chat_context(history, subscriptions) if shelved or conclusion else None
        if conclusion:
            context['previous_conclusion'] = conclusion
        return {'revision': revision(current), 'facts': context, 'subscriptions': subscriptions,
                'used_focus': used_reading_focus(db, role, scope, current['root_revision'])[:8] if context else [],
                'start': True, 'resume': shelved, 'reconsider': bool(conclusion)}

    def take_idle(self, db, role, config, after, run_id):
        subscriptions = subscriptions_for(db, role)
        rows = db.execute('''SELECT p.* FROM qq_character_projects p WHERE p.character_id=?
            AND p.created_at>=? AND p.restored_at=0 AND p.source_digest<>'' AND p.idle_run_id=''
            AND (p.decision IN ('advance','revise','resume') OR p.decision='start' AND p.read_run_id<>'')
            AND NOT EXISTS (SELECT 1 FROM qq_character_projects newer WHERE newer.character_id=p.character_id
                AND newer.scope=p.scope AND newer.revision>p.revision)
            AND NOT EXISTS (SELECT 1 FROM qq_character_projects reviewed WHERE reviewed.character_id=p.character_id
                AND reviewed.scope=p.scope AND reviewed.root_revision=p.root_revision
                AND reviewed.source_id=p.source_id AND reviewed.source_digest=p.source_digest AND reviewed.idle_run_id<>'')
            ORDER BY p.created_at,p.scope''', (role, after)).fetchall()
        for row in rows:
            scope = row['scope']
            if not self.reflection.permitted(db, role, scope, config):
                continue
            history = self.history(db, role, scope, config, row)
            context = self.chat_context(history, subscriptions)
            if not context or context.get('planned_reading'):
                continue
            attempt = self.last_reading_attempt(db, role, scope, history)
            if row['decision'] == 'start' and (not attempt or attempt['what_happened'] == 'material_checked'):
                continue
            if attempt:
                context['last_reading_attempt'] = attempt
            source = history[-1][1]
            quote = (source.get('quote') or row['evidence_quote']) if source else ''
            if not quote:
                continue
            db.execute('UPDATE qq_character_projects SET idle_run_id=? WHERE character_id=? AND scope=? AND revision=?',
                       (run_id, role, scope, row['revision']))
            return {'scope': scope, 'revision': row['revision'], 'facts': context, 'subscriptions': subscriptions,
                    'used_focus': used_reading_focus(db, role, scope, row['root_revision'])[:8],
                    'source_id': row['source_id'], 'source_digest': row['source_digest'], 'quote': quote}
        return None

    def idle_head(self, db, run, config):
        role, scope, offer = run['role'], run['scope'], run['project']
        current = head(db, role, scope)
        if (not current or current['revision'] != offer['revision'] or current['idle_run_id'] != run['id']
                or not self.reflection.permitted(db, role, scope, config)):
            return None
        history = self.history(db, role, scope, config, current)
        if not history or self.last_reading_attempt(db, role, scope, history) != offer['facts'].get('last_reading_attempt'):
            return None
        return current

    def complete_idle(self, db, run, proposal, config):
        if not proposal:
            return
        offer = run['project']
        if offer['source_id'].startswith('q:') and proposal['decision'] == 'finish':
            # A question by itself is not a finding to build a reading conclusion on.
            return
        candidate = proposal['source_quote']
        if not 2 <= len(candidate.strip()) <= 160 or candidate not in offer['quote']:
            return
        role, scope = run['role'], run['scope']
        current = self.idle_head(db, run, config)
        if current:
            record = choice_after_reading(db, role, scope, current, offer, proposal, offer['source_id'], quiet=True)
            if record:
                insert(db, role, scope, record, offer['source_id'], offer['source_digest'], self.private.clock())

    def complete_reading(self, db, run, proposal, config):
        offer = run.get('project')
        if not offer or proposal is None:
            return
        role, scope = run['role'], run['scope']
        if self.reading_offer(db, role, scope, config) != offer:
            return
        current = head(db, role, scope)
        source = next((item for item in run['sources'] if item['id'] == proposal['source_id']), None)
        if source and proposal['source_quote'] in source['text']:
            record = choice_after_reading(db, role, scope, current, offer, proposal, source['id'])
            if record:
                if offer.get('reconsider') and record['decision'] == 'finish':
                    history = self.history(db, role, scope, config, current)
                    if source['at'] <= current['created_at'] or not adds_new_conclusion(
                            history, source['id'], proposal['source_quote'], record['written_conclusion']):
                        return
                insert(db, role, scope, record, source['id'], source['digest'], self.private.clock())


def confirm_chat(db, turn_id, state, now):
    from server.qq_shared_projects import quote_in_bubbles

    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='qq_character_project_pending'").fetchone():
        return
    pending = db.execute('SELECT * FROM qq_character_project_pending WHERE turn_id=?', (turn_id,)).fetchone()
    if pending is None:
        return
    db.execute('DELETE FROM qq_character_project_pending WHERE turn_id=?', (turn_id,))
    if state != 'sent':
        return
    row = db.execute('SELECT * FROM qq_turns WHERE id=?', (turn_id,)).fetchone()
    role, bot, peer = (row[key] for key in ('character_id', 'bot_id', 'user_id'))
    scope = private_scope(row)
    reflection = db.execute('SELECT enabled,revision FROM qq_reflection_settings WHERE character_id=?', (role,)).fetchone()
    episode = settings_in(db, ('private', bot, peer, role))
    control = db.execute('SELECT paused FROM qq_peer_controls WHERE bot_id=? AND user_id=?', (bot, peer)).fetchone()
    source = chat_source(db, role, bot, peer, turn_id)
    record = json.loads(pending['record'])
    previous = head(db, role, scope, root=record.get('discussion_root'))
    if (source and quote_in_bubbles(source,pending['own_words']) and not (control and control['paused'])
            and reflection and reflection['enabled'] and reflection['revision'] == pending['reflection_revision']
            and episode['enabled'] and episode['capture'] and episode['revision'] == pending['episode_revision']
            and revision(previous) == pending['expected_revision']):
        if record.get('discussion'):
            discussion = project_discussion(db, role, scope, previous)
            if ((discussion['turn_id'] if discussion else '') != record['previous_turn']
                    or record['source_quote'] not in source['text']):
                return
            db.execute('''INSERT INTO qq_character_project_discussions VALUES (?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(character_id,scope,root_revision) DO UPDATE SET project_revision=excluded.project_revision,
                turn_id=excluded.turn_id,operation=excluded.operation,source_quote=excluded.source_quote,
                own_words=excluded.own_words,reason=excluded.reason,progress=excluded.progress''',
                (role, scope, previous['root_revision'], previous['revision'], turn_id, record['discussion'],
                 record['source_quote'], pending['own_words'], record['reason'], record['progress']))
            return
        if record.get('result_excerpt'):
            record['result_excerpt'] = delivered_excerpt(record['result_excerpt'], source['reply'])
        if record.get('needs_result'):
            if not record.get('result_excerpt'):
                return
            quote = record.get('evidence_quote')
            if quote and quote not in source['text']:
                return
            if not quote:
                if not previous['read_run_id'] and not previous['restored_at']:
                    record['next_read'] = json.loads(previous['next_read'])
                db.execute('''UPDATE qq_character_project_discussions SET project_revision=?
                    WHERE character_id=? AND scope=? AND root_revision=? AND project_revision=?''',
                    (record['revision'], role, scope, previous['root_revision'], previous['revision']))
        insert(db, role, scope, record, turn_id, '', now)
