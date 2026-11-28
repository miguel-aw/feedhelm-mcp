"""DM and comment-reply size rules. Pure: returns problem codes, never text."""

from typing import Final, Literal

from feedhelm_mcp.graph.untrusted import strip_controls

DM_TEXT_MAX_BYTES: Final = 1000
DM_TEXT_MAX_CHARS: Final = 999
COMMENT_REPLY_MAX_CHARS: Final = 2200

type ProblemCode = Literal["empty", "too_many_chars", "too_many_bytes"]
type TextProblem = tuple[ProblemCode, int]


def _is_empty(text: str) -> bool:
    return not strip_controls(text).strip()


def dm_text_problems(text: str) -> list[TextProblem]:
    if _is_empty(text):
        return [("empty", 0)]
    problems: list[TextProblem] = []
    if len(text) > DM_TEXT_MAX_CHARS:
        problems.append(("too_many_chars", len(text)))
    size = len(text.encode("utf-8"))
    if size > DM_TEXT_MAX_BYTES:
        problems.append(("too_many_bytes", size))
    return problems


def reply_text_problems(text: str) -> list[TextProblem]:
    if _is_empty(text):
        return [("empty", 0)]
    if len(text) > COMMENT_REPLY_MAX_CHARS:
        return [("too_many_chars", len(text))]
    return []
