"""Caption limits checked before any Meta call. Pure: returns catalog keys, never text."""

import re
from typing import Final

from feedhelm_mcp.publish.limits_table import CAPTION_LIMITS

_HASHTAG: Final = re.compile(r"#\w+")
_MENTION: Final = re.compile(r"@[A-Za-z0-9._]+")


def caption_problems(text: str) -> list[str]:
    problems: list[str] = []
    if len(text) > CAPTION_LIMITS.max_chars:
        problems.append("publish.caption_too_long")
    if len(_HASHTAG.findall(text)) > CAPTION_LIMITS.max_hashtags:
        problems.append("publish.caption_too_many_hashtags")
    if len(set(_MENTION.findall(text))) > CAPTION_LIMITS.max_mentions:
        problems.append("publish.caption_too_many_mentions")
    return problems
