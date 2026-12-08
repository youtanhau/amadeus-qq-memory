"""QQ display projection; preserve original role speech and avoid new requests."""
import json
import logging
import re

from core.presentation_text import display_role_text
from server.assistant_language import text_matches_assistant_language

logger=logging.getLogger(__name__)
CONTRACT='''
[QQ visible text contract]
QQ sends translation as its chat text. This field MUST be natural Simplified
Chinese, regardless of say or metadata above. say retains original role speech.
If say is already Chinese, keep translation Chinese too; never reverse direction.
For a persona whose QQ dialogue language is Chinese, generate say directly in
Chinese and repeat that same speech in translation. The two existing fields do
not require two different languages or a Japanese intermediate reply.
Preserve every required optional field in the supplied response schema.
A normal QQ text reply does not generate or revise an image. Use the available
image-generation action for an explicit request when supported. If the user is
giving feedback, acknowledge it as feedback and speak about possible revisions
in the future tense. Describe an image as changed, made, attached or sent, or a drawing
as cancelled, only when the Host confirms the corresponding action in this turn. Past assistant
claims are dialogue, not proof of any image action.
'''

MESSAGE_BREAKS_CONTRACT = '''
[QQ message layout]
Use message_breaks to choose where QQ should start a new message. Choose based on
the conversation even for short replies. For example, a reaction followed by an
independent question can be two messages. Keep a single thought, a list, quoted
text or a code block together. Place any intended boundary at a newline in
translation and report the line numbers before the boundaries, counting from 1.
For two lines in two messages use [1]. Ordinary formatting newlines do not have
to become boundaries. Use [] for one message. Keep both dialogue strings free
of labels or separator markers.
'''
MESSAGE_BREAKS_SCHEMA = {'type': 'array', 'items': {'type': 'integer', 'minimum': 1}, 'maxItems': 3}


def with_message_breaks(schema):
    return {**schema, 'properties': {**schema['properties'], 'message_breaks': MESSAGE_BREAKS_SCHEMA},
            'required': [*schema['required'], 'message_breaks']}


def encode_message_breaks(text, breaks):
    if not isinstance(breaks, list) or not 0 < len(breaks) <= 3:
        return '[]'
    lines = text.split('\n')
    if (any(type(pos) is not int or not 0 < pos < len(lines) for pos in breaks)
            or breaks != sorted(set(breaks))):
        return '[]'
    if any(not any(line.strip() for line in lines[start:end])
           for start, end in zip([0, *breaks], [*breaks, len(lines)])):
        return '[]'
    fence = ''
    for index, line in enumerate(lines, 1):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})(.*)$', line)
        if marker:
            run, tail = marker.groups()
            if not fence:
                fence = run
            elif run.startswith(fence) and not tail.strip():
                fence = ''
        if fence and index in breaks:
            return '[]'
    return json.dumps(breaks)


def project_reply(say, translation):
    original, reply, _ = project_message(say, translation, None)
    return original, reply


def project_message(say, translation, message_breaks):
    original,reply=display_role_text(say),display_role_text(translation)
    # Reuse the existing presentation-language check. When Chinese was placed
    # in say and kana text in translation, QQ can use the Chinese already
    # generated. Do not swap canonical role speech or invent another reply.
    if (text_matches_assistant_language(original,'chinese')
            and text_matches_assistant_language(reply,'japanese')):
        logger.warning('QQ bilingual field reversal: projecting existing Chinese text; original role speech retained')
        reply=original
        message_breaks = None
    return original, reply, message_breaks
