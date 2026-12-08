"""Display projection only. Raw role tags stay with history and expression owners."""
import re
from typing import Any

_ROLE_CONTROL_TAG = re.compile(
    r"\[(?:DELEGATE|EMO|EXPR|PARAM|HOTKEY)\b[^\]]*\]", flags=re.IGNORECASE)
_OBSERVER_PREFIX = re.compile(r"^\s*\[WORK_OBSERVER\]\s*")


def display_role_text(value: Any) -> Any:
    """Hide machine controls at the display boundary, keeping raw history intact."""
    if not isinstance(value, str):
        return value
    visible = _OBSERVER_PREFIX.sub("", value)
    return re.sub(r"[ \t]{2,}", " ", _ROLE_CONTROL_TAG.sub("", visible)).strip()
