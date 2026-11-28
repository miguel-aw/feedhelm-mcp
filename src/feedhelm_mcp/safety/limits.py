"""What Meta does NOT allow (after publishing, for comments, for DMs), as plain data (no I/O, no text).

The publishing tools import this so they never promise an undo that Meta does not offer. The publishing facts
come from research of 2026-11-17; the comment and DM facts come from Meta pages
fetched on 2026-11-20. All of them must be re-verified live: `unverified` and `medium` say so honestly
instead of hiding it. Every messaging window rule that is not offered has a "no" row here with the same
note key as engage/window.py WINDOW_RULES; a test keeps the two in step. Wording lives in the catalog
under `note_key`.
"""

from dataclasses import dataclass
from typing import Final, Literal

type Support = Literal["yes", "no", "unverified"]
type Confidence = Literal["high", "medium"]


@dataclass(frozen=True)
class Limit:
    key: str
    capability: str
    supported: Support
    confidence: Confidence
    note_key: str


CAPABILITY_LIMITS: Final[tuple[Limit, ...]] = (
    Limit("caption_edit", "publish", "no", "high", "limits.caption_edit"),
    Limit("media_replace", "publish", "no", "high", "limits.media_replace"),
    Limit("carousel_child_delete", "delete", "no", "high", "limits.carousel_child_delete"),
    Limit("media_delete", "delete", "unverified", "medium", "limits.media_delete"),
    Limit("comment_edit", "comments", "no", "high", "limits.comment_edit"),
    Limit(
        "comment_reply_hide_delete_toggle",
        "comments",
        "yes",
        "high",
        "limits.comment_reply_hide_delete_toggle",
    ),
    Limit(
        "publish_caption_silently_dropped",
        "publish",
        "yes",
        "medium",
        "limits.publish_caption_silently_dropped",
    ),
    Limit("carousel_child_edit", "publish", "no", "high", "limits.carousel_child_edit"),
    Limit(
        "correction_is_delete_and_republish",
        "publish",
        "yes",
        "high",
        "limits.correction_is_delete_and_republish",
    ),
    Limit(
        "media_delete_facebook_login", "delete", "unverified", "medium", "limits.media_delete_facebook_login"
    ),
    Limit("media_delete_instagram_login", "delete", "no", "medium", "limits.media_delete_instagram_login"),
    Limit("comment_toggle", "comments", "unverified", "medium", "limits.comment_toggle"),
    Limit("resumable_upload", "publish", "unverified", "medium", "limits.resumable_upload"),
    Limit("carousel_max_items", "publish", "yes", "high", "limits.carousel_max_items"),
    Limit("ai_label_read_back", "publish", "yes", "high", "limits.ai_label_read_back"),
    # Comments and direct messages
    Limit("comment_reply_hidden", "comments", "no", "high", "limits.comment_reply_hidden"),
    Limit("comment_live_video", "comments", "no", "high", "limits.comment_live_video"),
    Limit("comment_hide_owner_comment", "comments", "no", "high", "limits.comment_hide_owner_comment"),
    Limit("comment_moderation_live", "comments", "unverified", "medium", "limits.comment_moderation_live"),
    Limit("dm_window_standard", "messages", "yes", "high", "limits.dm_window_standard"),
    Limit("dm_human_agent", "messages", "no", "high", "limits.dm_human_agent"),
    Limit("dm_ctd_ad", "messages", "no", "medium", "limits.dm_ctd_ad"),
    Limit("private_reply", "messages", "no", "high", "limits.private_reply"),
    Limit("dm_last_20_messages", "messages", "yes", "high", "limits.dm_last_20_messages"),
    Limit("dm_text_only", "messages", "yes", "high", "limits.dm_text_only"),
    Limit("dm_moves_to_general", "messages", "yes", "medium", "limits.dm_moves_to_general"),
    Limit("dm_requests_30_days", "messages", "yes", "medium", "limits.dm_requests_30_days"),
    Limit(
        "dm_standard_access_role_only",
        "messages",
        "unverified",
        "medium",
        "limits.dm_standard_access_role_only",
    ),
    Limit("dm_unified_login_node", "messages", "unverified", "medium", "limits.dm_unified_login_node"),
    Limit("dm_send_live", "messages", "unverified", "medium", "limits.dm_send_live"),
)
