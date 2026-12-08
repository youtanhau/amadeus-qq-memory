"""Main Chat latency policy and a presentation-only bilingual transport.

The outer say string carries the original role protocol unchanged. Only that
string reaches the existing Host decoder, history and speech; translation is
saved in the existing display cache after a complete, validated response.
"""
from __future__ import annotations

import logging
import sqlite3

from config import settings
from config.catalog import read_catalog_value, runtime_fields
from server.cooperative_delivery import ConversationSayDecoder, DelegateRoleDecoder, load_consistent_json, query_role_messages

logger = logging.getLogger(__name__)
_KEYS = ("chat_fast_mode", "chat_bilingual_reply_enabled")
_values = {key: read_catalog_value(settings._ENV, runtime_fields()[key]["key"]) for key in _KEYS}

BILINGUAL_TRANSPORT = """
[Application presentation transport]
The preceding role, language and Host action rules still govern your original
reply. For this request ONLY, serialize that entire original reply as the say
STRING inside this display transport, in this exact field order:
{"action":null,"say":"original reply","translation":"简体中文译文"}
The outer action is always null and has no execution meaning. If the original
role protocol requires JSON, encode that original JSON as the say string;
otherwise put the original natural reply in its configured language and inline tags inside say.
First finish say, then render its spoken content in natural Simplified
Chinese in translation. The language lock applies to say, while translation
is the explicitly permitted Chinese display field. Preserve names and facts.
The target of translation is ALWAYS Simplified Chinese, never Japanese. If
say is already Chinese, copy that Chinese speech into translation; do not generate
a Japanese intermediate reply or reverse direction.
Do not translate or repeat emotion/delegation/control tags, JSON keys, or
action arguments. Do not add new facts or instructions in translation.
Return exactly this JSON object, without fences, extra fields or prose.
"""
BILINGUAL_SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "null"},
        "say": {"type": "string", "description": "Original role speech in its configured language, not the Chinese display translation."},
        "translation": {"type": "string", "description": "简体中文译文。Always natural Simplified Chinese for say, never Japanese. If say is Chinese already, keep this field Chinese too."},
    },
    "required": ["action", "say", "translation"],
    "additionalProperties": False,
}
IMAGE_TRANSPORT = """
[Application presentation transport]
The preceding role, language and Host action rules still govern your original
reply. Serialize that entire original reply as the say STRING inside this
display transport, in this field order: {"action":null,"say":"original reply","sticker":null}.
The outer action is always null and has no execution meaning. If the original
role protocol requires JSON, encode that original JSON as the say string;
otherwise put the original natural speech and inline tags inside say.
Return exactly this JSON object without fences, extra fields or prose.
"""


def get_config():
    return dict(_values)


def set_config(values):
    for key in _KEYS:
        if key in values and not isinstance(values[key], bool):
            raise ValueError(f"{key} must be a boolean")
    changed = [key for key in _KEYS if key in values and values[key] != _values[key]]
    _values.update({key: values[key] for key in changed})
    return changed


async def query_main_chat(query, messages, *, source_kind, provider, presentation_session_id="", **kwargs):
    """Apply per-turn choices only to explicit user role generation."""
    from server.assistant_language import current_assistant_language
    from server import chat_translation_runtime as subtitles

    role_turn = source_kind in {"user", "game_observer"}
    if role_turn and kwargs.get("turn_id"):
        from tts.latency_clock import mark_llm_stream_request_sent
        mark_llm_stream_request_sent()
    if role_turn and _values["chat_fast_mode"] and provider in {"openai", "hybrid3"}:
        kwargs["reasoning_effort"] = "none"
    bilingual = (role_turn and provider in {"openai", "hybrid3"} and _values["chat_bilingual_reply_enabled"]
                 and subtitles.is_enabled() and current_assistant_language() == "japanese")
    from server.chat_stickers import get_stickers, presentation_contract, STICKER_SCHEMA
    stickers = get_stickers()
    catalog = None
    if source_kind == "user" and presentation_session_id and kwargs.get("turn_id") and provider in {"openai", "hybrid3"}:
        try:
            catalog = await stickers.catalog()
        except (OSError, sqlite3.Error):
            logger.exception("reaction image catalog unavailable")
    images = bool(catalog and catalog["enabled"] and (catalog["items"] or catalog["online"]))
    if role_turn and kwargs.get("turn_id"):
        logger.info("main_chat_generation turn_id=%s effort=%s bilingual=%s",
                    kwargs["turn_id"], kwargs.get("reasoning_effort", "low"), bilingual)
    if not bilingual and not images:
        return await query_role_messages(query, messages, **kwargs)

    wrapped = [dict(message) for message in messages]
    transport = BILINGUAL_TRANSPORT if bilingual else IMAGE_TRANSPORT
    schema = {**BILINGUAL_SCHEMA, "properties": dict(BILINGUAL_SCHEMA["properties"]),
              "required": list(BILINGUAL_SCHEMA["required"])}
    if not bilingual:
        del schema["properties"]["translation"]
        schema["required"].remove("translation")
    if images:
        transport += "\n" + presentation_contract(catalog)
        schema["properties"]["sticker"] = STICKER_SCHEMA
        schema["required"].append("sticker")
    wrapped[0]["content"] += "\n\n" + transport
    kwargs["json_output"] = True
    kwargs["response_schema"] = schema
    kwargs["max_tokens"] = min(32768, 2 * kwargs.get("max_tokens", 900))
    consumer = kwargs.pop("on_text", None)
    decoder = ConversationSayDecoder()

    async def accept(delta):
        original = decoder.feed(delta)
        if original and consumer is not None:
            await consumer(original)

    raw = await query_role_messages(query, wrapped, on_text=accept if consumer is not None else None, **kwargs)
    value = load_consistent_json(raw)
    if (not isinstance(value, dict) or set(value) != set(schema["required"])
            or value["action"] is not None or not isinstance(value["say"], str)
            or (bilingual and not isinstance(value["translation"], str))):
        raise ValueError("Invalid bilingual presentation response")
    if consumer is not None:
        if not decoder.started:
            raise ValueError("Bilingual response did not stream the original reply first")
        decoder.finish({"action": None, "say": value["say"]})

    # Passive observation may explicitly choose silence. An empty speech
    # string is not JSON and must not be fed to the original role decoder.
    # Caption-only answers cannot turn silence into an asserted game event.
    if not value["say"].strip():
        if source_kind == "game_observer" and (not bilingual or not value["translation"].strip()):
            return value["say"]
        raise ValueError("角色本次没有返回有效回复；本次不会自动重试，请重新提问。")

    # Reuse the original role decoder to find the display source. Control
    # proposals stay with its existing owner; only ordinary conversation is
    # eligible for this completed display cache, never an interrupted handoff.
    role = DelegateRoleDecoder()
    role.feed(value["say"])
    decoded = role.value()
    if decoded["action"] is None:
        from server.handlers.session_handler import _display_text
        source = _display_text(decoded["say"])
        if bilingual:
            await subtitles.save_generated_translation(source, value["translation"])
        if images:
            stickers.offer(presentation_session_id, kwargs["turn_id"], source, value["sticker"], catalog)
    return value["say"]
