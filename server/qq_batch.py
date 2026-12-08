"""Host admission for one bounded burst of same-friend ordinary text messages."""
from server.qq_channel import CHAT_DEFAULTS, incoming


def validate_batch(values, config, now):
    window = config.get('merge_window_seconds', CHAT_DEFAULTS['merge_window_seconds'])
    if (type(window) is not int or not 1 <= window <= 5 or not isinstance(values, list)
            or not 2 <= len(values) <= 40):
        raise ValueError('QQ message batching is disabled or out of bounds')
    messages = [incoming(value, config['allowed_users'], now) for value in values]
    first = messages[0]
    if (any((v['bot_id'], v['user_id']) != (first['bot_id'], first['user_id'])
            or v.get('reply_to') or v.get('image_url') or v.get('image_urls') or v.get('record_file') or v.get('video_url') or v.get('file_info') or v.get('forward') or v['text'].startswith('/')
            for v in messages)
            or len({v['message_id'] for v in messages}) != len(messages)
            or max(v['timestamp'] for v in messages) - min(v['timestamp'] for v in messages) > window
            or len('\n\n'.join(v['text'] for v in messages)) > 12000):
        raise ValueError('Only bounded, distinct ordinary texts from one friend may be batched')
    return messages
