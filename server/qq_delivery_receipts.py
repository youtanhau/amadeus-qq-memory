"""Persist confirmed QQ bubbles and resolve their individual quote text."""

import json
import re


MAX_RECEIPT_BYTES = 98_304
MAX_PART_CHARS = 12_000
HAS_CONFIRMED_REPLY = "(state='sent' OR (state='uncertain' AND sent_message_id<>'' AND sent_message_parts<>'[]'))"
PORTRAIT_WITHOUT_ATTACHMENT = '图画出来了，但这次没能附上。'


def encode_receipts(state, primary, message_ids, message_parts):
    if message_ids is None and message_parts is None:
        if state == 'uncertain' and primary:
            raise ValueError('An uncertain QQ reply needs text for each confirmed receipt')
        return '[]', '[]'
    if state not in ('sent', 'uncertain') or not isinstance(message_ids, list) or len(message_ids) > 4:
        raise ValueError('Invalid QQ delivery receipts')
    ids = [primary, *message_ids]
    if any(not isinstance(item, str) or not re.fullmatch(r'-?[1-9]\d{0,19}', item) for item in ids):
        raise ValueError('Invalid QQ delivery receipt ID')
    if len(set(ids)) != len(ids):
        raise ValueError('Duplicate QQ delivery receipt ID')
    if message_parts is None:
        if state == 'uncertain':
            raise ValueError('An uncertain QQ reply needs text for each confirmed receipt')
        return json.dumps(message_ids), '[]'
    if (not isinstance(message_parts, list) or len(message_parts) != len(ids)
            or (state == 'sent' and not message_ids)
            or (state == 'uncertain' and not message_parts[0])
            or any(not isinstance(text, str) or not text.strip() for text in message_parts[:-1])
            or (message_parts[-1] is not None
                and (not isinstance(message_parts[-1], str) or not message_parts[-1].strip()))
            or sum(len(text) for text in message_parts if text is not None) > MAX_PART_CHARS):
        raise ValueError('Invalid QQ bubble text for delivery receipts')
    return json.dumps(message_ids), json.dumps(message_parts, ensure_ascii=False)


def sent_bubbles(row):
    parts = json.loads(row['sent_message_parts'])
    if not parts:
        return {}
    ids = [row['sent_message_id'], *json.loads(row['extra_message_ids'])]
    return dict(zip(ids, parts))


def project_partial_reply(row):
    """Show only confirmed bubble text when an exchange is partially delivered."""
    if row['state'] == 'uncertain':
        delivered = '\n'.join(text for text in sent_bubbles(row).values() if text is not None)
        row.update(reply=delivered, original=delivered)
    return row


def quoted_bubble(row, message_id):
    bubbles = sent_bubbles(row)
    if message_id not in bubbles:
        return {'text': row['reply']}
    return {
        'text': bubbles[message_id] if bubbles[message_id] is not None else '[QQ 表情包，历史图像不可用]',
        'same_reply_background': [text for receipt, text in bubbles.items() if receipt != message_id and text is not None],
    }
