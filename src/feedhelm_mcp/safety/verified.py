"""The VERIFIED matrix: which tools were tried live, as plain data (no I/O, no text).

A row changes only for an outcome the owner observed live, and holds placeholders only: no account
handle, id, link, name, home path or token. A tool keeps its [EXPERIMENTAL] label until its row says
`works` (live tested, dated, with the login path it was tried on); tests/test_verified_matrix.py ties
every listed tool's label to its row. Tools that were already unlabelled before this table existed are
recorded as `unlabelled_before_matrix` (not as live tested) and form GRANDFATHERED_TOOLS, a frozen set
that no new tool can join. docs/VERIFIED.md publishes the same rows in EN and pt-BR; a test keeps the
two equal. Wording lives in the catalog under `note_key`.
"""

import re
from dataclasses import dataclass
from typing import Final, Literal

type LoginPath = Literal["facebook_login", "instagram_login", "unified_login"]
type Outcome = Literal["works", "refused_locally", "meta_error", "not_tested", "unlabelled_before_matrix"]

DATE_PATTERN: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NOTE_BEFORE_MATRIX: Final = "verified.note_before_matrix"
NOTE_NOT_TESTED: Final = "verified.note_not_tested"
NOTE_LIVE_PUBLISH_IMAGE: Final = "verified.note_live_publish_image"
NOTE_LIVE_VERIFY_ACCOUNT: Final = "verified.note_live_verify_account"
NOTE_LIVE_LIST_MEDIA: Final = "verified.note_live_list_media"
NOTE_LIVE_LIST_COMMENTS: Final = "verified.note_live_list_comments"
NOTE_LIVE_LIST_COMMENT_REPLIES: Final = "verified.note_live_list_comment_replies"
NOTE_LIVE_REPLY_TO_COMMENT: Final = "verified.note_live_reply_to_comment"
NOTE_LIVE_SET_COMMENT_HIDDEN: Final = "verified.note_live_set_comment_hidden"
NOTE_LIVE_SCHEDULE_POST: Final = "verified.note_live_schedule_post"
NOTE_LIVE_LIST_SCHEDULED: Final = "verified.note_live_list_scheduled"
NOTE_LIVE_CANCEL_SCHEDULED: Final = "verified.note_live_cancel_scheduled"
NOTE_LIVE_RESCHEDULE_SCHEDULED: Final = "verified.note_live_reschedule_scheduled"
NOTE_LIVE_PUBLISH_CAROUSEL: Final = "verified.note_live_publish_carousel"
NOTE_LIVE_PUBLISH_IMAGE_FILE: Final = "verified.note_live_publish_image_file"
NOTE_LIVE_PUBLISH_REEL_FILE: Final = "verified.note_live_publish_reel_file"
NOTE_LIVE_PUBLISH_CAROUSEL_FILE: Final = "verified.note_live_publish_carousel_file"
NOTE_LIVE_PUBLISH_STORY_FILE: Final = "verified.note_live_publish_story_file"
NOTE_LIVE_DELETE_COMMENT: Final = "verified.note_live_delete_comment"
NOTE_LIVE_DELETE_MEDIA: Final = "verified.note_live_delete_media"
NOTE_LIVE_LIST_STORIES: Final = "verified.note_live_list_stories"
NOTE_TRIED_TAGGED: Final = "verified.note_tried_list_tagged_media"
NOTE_TRIED_INVITES: Final = "verified.note_tried_list_collaboration_invites"
NOTE_LIVE_PROFILE: Final = "verified.note_live_get_public_business_profile"


@dataclass(frozen=True)
class Verified:
    tool: str
    live_tested: bool
    date: str | None
    login_path: LoginPath | None
    outcome: Outcome
    note_key: str | None = None


# Unlabelled when the matrix was created (before the engagement tools). Frozen: a new tool cannot join.
GRANDFATHERED_TOOLS: Final[frozenset[str]] = frozenset(
    {
        "server_status",
        "verify_account",
        "get_publishing_quota",
        "list_media",
        "get_media",
        "get_container_status",
        "list_audit_log",
        "get_write_limits",
        "publish_image",
        "publish_carousel",
        "continue_publish",
    }
)


def _before_matrix(tool: str) -> Verified:
    return Verified(tool, False, None, None, "unlabelled_before_matrix", NOTE_BEFORE_MATRIX)


def _not_tested(tool: str) -> Verified:
    return Verified(tool, False, None, None, "not_tested", NOTE_NOT_TESTED)


VERIFIED_MATRIX: Final[tuple[Verified, ...]] = (
    Verified("cancel_scheduled", True, "2026-11-25", "facebook_login", "works", NOTE_LIVE_CANCEL_SCHEDULED),
    _before_matrix("continue_publish"),
    Verified("delete_comment", True, "2026-11-26", "facebook_login", "works", NOTE_LIVE_DELETE_COMMENT),
    Verified("delete_media", True, "2026-11-27", "facebook_login", "meta_error", NOTE_LIVE_DELETE_MEDIA),
    _not_tested("get_account_insights"),
    _before_matrix("get_container_status"),
    _before_matrix("get_media"),
    _not_tested("get_media_insights"),
    _not_tested("get_mention"),
    Verified(
        "get_public_business_profile",
        True,
        "2026-12-02",
        "facebook_login",
        "meta_error",
        NOTE_LIVE_PROFILE,
    ),
    _before_matrix("get_publishing_quota"),
    _before_matrix("get_write_limits"),
    _before_matrix("list_audit_log"),
    Verified("list_collaboration_invites", False, None, None, "not_tested", NOTE_TRIED_INVITES),
    _not_tested("list_collaborative_media"),
    Verified("list_comment_inbox", False, None, None, "not_tested", "verified.note_list_comment_inbox"),
    Verified(
        "list_comment_replies", True, "2026-11-23", "facebook_login", "works", NOTE_LIVE_LIST_COMMENT_REPLIES
    ),
    Verified("list_comments", True, "2026-11-22", "facebook_login", "works", NOTE_LIVE_LIST_COMMENTS),
    _not_tested("list_conversations"),
    Verified("list_media", True, "2026-11-21", "facebook_login", "works", NOTE_LIVE_LIST_MEDIA),
    Verified("list_scheduled", True, "2026-11-24", "facebook_login", "works", NOTE_LIVE_LIST_SCHEDULED),
    Verified("list_stories", True, "2026-12-02", "facebook_login", "works", NOTE_LIVE_LIST_STORIES),
    Verified("list_tagged_media", False, None, None, "not_tested", NOTE_TRIED_TAGGED),
    Verified("mark_comment_handled", False, None, None, "not_tested", "verified.note_mark_comment_handled"),
    Verified("publish_carousel", True, "2026-11-26", "facebook_login", "works", NOTE_LIVE_PUBLISH_CAROUSEL),
    Verified(
        "publish_carousel_file",
        True,
        "2026-11-30",
        "facebook_login",
        "works",
        NOTE_LIVE_PUBLISH_CAROUSEL_FILE,
    ),
    Verified("publish_image", True, "2026-11-21", "facebook_login", "works", NOTE_LIVE_PUBLISH_IMAGE),
    Verified(
        "publish_image_file", True, "2026-11-30", "facebook_login", "works", NOTE_LIVE_PUBLISH_IMAGE_FILE
    ),
    _not_tested("publish_reel"),
    Verified("publish_reel_file", True, "2026-11-30", "facebook_login", "works", NOTE_LIVE_PUBLISH_REEL_FILE),
    _not_tested("publish_story"),
    Verified(
        "publish_story_file", True, "2026-12-02", "facebook_login", "works", NOTE_LIVE_PUBLISH_STORY_FILE
    ),
    _not_tested("read_conversation"),
    Verified("reply_to_comment", True, "2026-11-23", "facebook_login", "works", NOTE_LIVE_REPLY_TO_COMMENT),
    Verified(
        "reschedule_scheduled", True, "2026-11-25", "facebook_login", "works", NOTE_LIVE_RESCHEDULE_SCHEDULED
    ),
    _not_tested("respond_to_collaboration_invite"),
    Verified("schedule_post", True, "2026-11-24", "facebook_login", "works", NOTE_LIVE_SCHEDULE_POST),
    _not_tested("schedule_reel"),
    _not_tested("send_dm_reply"),
    _before_matrix("server_status"),
    Verified(
        "set_comment_hidden", True, "2026-11-24", "facebook_login", "works", NOTE_LIVE_SET_COMMENT_HIDDEN
    ),
    _not_tested("set_comments_enabled"),
    Verified("verify_account", True, "2026-11-21", "facebook_login", "works", NOTE_LIVE_VERIFY_ACCOUNT),
)


def is_verified(row: Verified) -> bool:
    """True only for a dated live test that worked, on a known login path."""
    return (
        row.live_tested
        and row.outcome == "works"
        and row.date is not None
        and DATE_PATTERN.match(row.date) is not None
        and row.login_path is not None
    )


def row_for(tool: str) -> Verified:
    for row in VERIFIED_MATRIX:
        if row.tool == tool:
            return row
    raise KeyError(tool)


# Features that are not MCP tools (the helper's pass, the rules engine), so they cannot be rows above.
# Level 1 was tried live (2026-11-27); levels 2 and 3 are EXPERIMENTAL and were never tried live.
# docs/VERIFIED.md publishes them in a second table.
AUTOREPLY_FEATURES: Final[tuple[Verified, ...]] = (
    Verified(
        "autoreply_tier1", True, "2026-11-27", "facebook_login", "works", "verified.note_autoreply_tier1"
    ),
    Verified("autoreply_tier2", False, None, None, "not_tested", "verified.note_autoreply_tier2"),
    Verified("autoreply_tier3", False, None, None, "not_tested", "verified.note_autoreply_tier3"),
)
