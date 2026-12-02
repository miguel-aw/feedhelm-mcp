"""Which Meta permission each tool needs, and a pure check against the token's granted scopes.

No I/O. The granted scopes come only from the local scope cache (see scope_cache.py); this module
never asks Meta. A mapping marked `verified=False` was not observed live: it is Meta's documented
name, kept as a best guess. Only `delete_media` -> instagram_manage_contents was observed live
(2026-11-27: Meta refused the call, Graph code 10).
"""

from dataclasses import dataclass
from typing import Final

FACEBOOK_HOST: Final = "graph.facebook.com"
INSTAGRAM_HOST: Final = "graph.instagram.com"

_BASIC: Final = "basic"
_PUBLISH: Final = "content_publish"
_COMMENTS: Final = "manage_comments"
_MESSAGES: Final = "manage_messages"
_INSIGHTS: Final = "manage_insights"
_CONTENTS: Final = "manage_contents"


@dataclass(frozen=True)
class Requirement:
    stem: str  # permission without its login prefix
    verified: bool  # True only when observed live
    also: tuple[str, ...] = ()  # further stems the same call needs (Meta's page lists several)


# tool -> requirement. Local-only tools (cancel/reschedule/mark handled) never call Meta: not listed.
TOOL_REQUIREMENTS: Final[dict[str, Requirement]] = {
    "publish_image": Requirement(_PUBLISH, False),
    "publish_carousel": Requirement(_PUBLISH, False),
    "publish_reel": Requirement(_PUBLISH, False),
    "publish_reel_file": Requirement(_PUBLISH, False),
    "publish_image_file": Requirement(_PUBLISH, False),
    "publish_story": Requirement(_PUBLISH, False),
    "publish_story_file": Requirement(_PUBLISH, False),
    "publish_carousel_file": Requirement(_PUBLISH, False),
    "continue_publish": Requirement(_PUBLISH, False),
    "schedule_post": Requirement(_PUBLISH, False),
    "schedule_reel": Requirement(_PUBLISH, False),
    "reply_to_comment": Requirement(_COMMENTS, False),
    "set_comment_hidden": Requirement(_COMMENTS, False),
    "delete_comment": Requirement(_COMMENTS, False),
    "set_comments_enabled": Requirement(_COMMENTS, False),
    "send_dm_reply": Requirement(_MESSAGES, False),
    "respond_to_collaboration_invite": Requirement(_BASIC, False),
    "list_tagged_media": Requirement(_COMMENTS, False, (_BASIC,)),
    "get_mention": Requirement(_COMMENTS, False),
    # Business discovery: Meta's page lists instagram_basic and instagram_manage_insights. On 2026-12-02
    # Meta refused it (code 10) for a token without instagram_manage_insights (see docs/VERIFIED.md);
    # the flag below stays False because only the delete mapping is kept as "observed" here.
    "get_public_business_profile": Requirement(_INSIGHTS, False, (_BASIC,)),
    "list_stories": Requirement(_BASIC, False),
    "list_collaboration_invites": Requirement(_BASIC, False),
    "list_collaborative_media": Requirement(_BASIC, False),
    "list_media": Requirement(_BASIC, False),
    "get_media": Requirement(_BASIC, False),
    "get_container_status": Requirement(_PUBLISH, False),
    "get_publishing_quota": Requirement(_PUBLISH, False),
    "list_comments": Requirement(_COMMENTS, False),
    "list_comment_replies": Requirement(_COMMENTS, False),
    "list_conversations": Requirement(_MESSAGES, False),
    "read_conversation": Requirement(_MESSAGES, False),
    "get_media_insights": Requirement(_INSIGHTS, False),
    "get_account_insights": Requirement(_INSIGHTS, False),
    "delete_media": Requirement(_CONTENTS, True),
}
# write capability -> permission stem, for the doctor checklist.
CAPABILITY_STEMS: Final[dict[str, str]] = {
    "publish": _PUBLISH,
    "comments": _COMMENTS,
    "delete": _CONTENTS,
    "messages": _MESSAGES,
    "collaboration": _BASIC,
}


def permission_name(stem: str, host: str) -> str:
    """`instagram_<stem>` on the Facebook login host, `instagram_business_<stem>` on Instagram login."""
    return f"instagram_business_{stem}" if host == INSTAGRAM_HOST else f"instagram_{stem}"


def required_permission(tool: str, host: str) -> str | None:
    """The main permission of the tool (the first one it needs)."""
    req = TOOL_REQUIREMENTS.get(tool)
    return None if req is None else permission_name(req.stem, host)


def required_permissions(tool: str, host: str) -> list[str]:
    req = TOOL_REQUIREMENTS.get(tool)
    return [] if req is None else [permission_name(stem, host) for stem in (req.stem, *req.also)]


def _held(stem: str, host: str, granted: frozenset[str]) -> bool:
    """Either login's name counts, so a token from the other login style is never wrongly refused."""
    return (
        permission_name(stem, host) in granted
        or permission_name(stem, FACEBOOK_HOST) in granted
        or permission_name(stem, INSTAGRAM_HOST) in granted
    )


def missing_for_tool(tool: str, host: str, granted: frozenset[str] | None) -> str | None:
    """The first permission name a KNOWN scope set lacks for this tool; None when ok, unmapped or unknown."""
    req = TOOL_REQUIREMENTS.get(tool)
    if req is None or granted is None:
        return None
    for stem in (req.stem, *req.also):
        if not _held(stem, host, granted):
            return permission_name(stem, host)
    return None


def missing_for_capability(capability: str, host: str, granted: frozenset[str]) -> str | None:
    stem = CAPABILITY_STEMS.get(capability)
    if stem is None:
        return None
    name = permission_name(stem, host)
    return None if name in granted else name


WARN_UNKNOWN: Final = "perm.warn_unknown"
WARN_MISSING: Final = "perm.warn_missing"


def preview_warning(
    tool: str, host: str, granted: frozenset[str] | None
) -> tuple[str, dict[str, str]] | None:
    """The catalog key (and fields) of the dry-run warning, or None when nothing is worth saying.

    `granted` is None when the cache is missing or older than 24 h: say so, never guess."""
    if tool not in TOOL_REQUIREMENTS:
        return None
    if granted is None:
        return WARN_UNKNOWN, {}
    needed = missing_for_tool(tool, host, granted)
    return None if needed is None else (WARN_MISSING, {"permission": needed})
