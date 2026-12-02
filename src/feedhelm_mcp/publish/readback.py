"""Read a just-published post back and report what Meta actually stored.

Reports facts, never remote text: the caption is only compared to what was sent, and the result
holds a verdict, not a single character of it. Problems are catalog keys for the tool layer.
"""

import unicodedata
from collections.abc import Mapping
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.publish.builder import AI_FLAG
from feedhelm_mcp.services.media import FACEBOOK_LOGIN_HOST
from feedhelm_mcp.services.rawfields import flag_field, text_field
from feedhelm_mcp.services.reader import GraphReader

READBACK_FIELDS: Final = ("id", "permalink", "timestamp", AI_FLAG, "caption")
PRODUCT_FIELD: Final = "media_product_type"
PERMALINK_PREFIX: Final = "https://www.instagram.com/"
KNOWN_PRODUCTS: Final = frozenset({"FEED", "REELS", "STORY", "AD"})
ISSUE_CAPTION: Final = "CAPTION_NOT_ATTACHED"
ISSUE_TAGGING: Final = "USER_TAGGING_FAILURE"

W_AI_FALSE: Final = "publish.ai_label_false"
W_AI_MISSING: Final = "publish.ai_label_not_returned"
W_CAPTION: Final = "publish.caption_not_attached"
W_TAGGING: Final = "publish.user_tagging_failed"
W_READBACK: Final = "publish.readback_failed"
W_PRODUCT: Final = "publish.reel_product_mismatch"
W_STORY_UNREAD: Final = "publish.story_not_read_back"
W_STORY_PRODUCT: Final = "publish.story_product_mismatch"
STORY_FIELDS: Final = ("id", "permalink", "timestamp")

type AiLabel = Literal["true", "false", "not_returned"]
type CaptionState = Literal["yes", "no", "not_checkable"]
type ProductCheck = Literal["yes", "no", "not_checkable", "not_applicable"]


class Verification(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ai_label: AiLabel
    caption_attached: CaptionState
    permalink: str | None = None
    product_type: str | None = None
    product_check: ProductCheck = "not_applicable"
    warnings: tuple[str, ...] = ()


def _normal(text: str) -> str:
    return unicodedata.normalize("NFC", text).strip()


def _ai_label(raw: Mapping[str, Any]) -> AiLabel:
    flag = flag_field(raw, AI_FLAG)
    return "not_returned" if flag is None else ("true" if flag else "false")


def _caption_state(raw: Mapping[str, Any], sent: str | None, issue: str | None) -> CaptionState:
    if issue == ISSUE_CAPTION:
        return "no"
    if not sent:
        return "not_checkable"
    returned = raw.get("caption")
    if returned is None and "caption" not in raw:
        return "not_checkable"
    if not isinstance(returned, str):
        return "no"
    return "yes" if _normal(returned) == _normal(sent) else "no"


def _permalink(raw: Mapping[str, Any]) -> str | None:
    link = text_field(raw, "permalink")
    return link if link is not None and link.startswith(PERMALINK_PREFIX) and link.isascii() else None


def _product(raw: Mapping[str, Any]) -> str | None:
    value = text_field(raw, PRODUCT_FIELD)
    return value if value in KNOWN_PRODUCTS else None


def _product_check(raw: Mapping[str, Any], expected: str | None, graph_host: str) -> ProductCheck:
    if expected is None:
        return "not_applicable"
    if graph_host != FACEBOOK_LOGIN_HOST:
        return "not_checkable"  # Meta documents the field for Facebook Login only
    return "yes" if _product(raw) == expected else "no"


def _warnings(
    ai: AiLabel,
    caption: CaptionState,
    issue: str | None,
    product: ProductCheck = "not_applicable",
) -> tuple[str, ...]:
    found: list[str] = []
    if ai == "false":
        found.append(W_AI_FALSE)
    elif ai == "not_returned":
        found.append(W_AI_MISSING)
    if caption == "no":
        found.append(W_CAPTION)
    if issue == ISSUE_TAGGING:
        found.append(W_TAGGING)
    if product == "no":
        found.append(W_PRODUCT)
    return tuple(found)


def build_verification(
    raw: Mapping[str, Any],
    sent_caption: str | None,
    config_issue: str | None,
    *,
    expected_product: str | None = None,
    graph_host: str = FACEBOOK_LOGIN_HOST,
) -> Verification:
    """Pure: compare what Meta returned with what was sent."""
    ai = _ai_label(raw)
    caption = _caption_state(raw, sent_caption, config_issue)
    product = _product_check(raw, expected_product, graph_host)
    return Verification(
        ai_label=ai,
        caption_attached=caption,
        permalink=_permalink(raw),
        product_type=_product(raw),
        product_check=product,
        warnings=_warnings(ai, caption, config_issue, product),
    )


async def read_back(
    reader: GraphReader,
    media_id: str,
    graph_host: str,
    sent_caption: str | None,
    config_issue: str | None,
    *,
    account_key: str,
    expected_product: str | None = None,
) -> Verification:
    fields = READBACK_FIELDS + ((PRODUCT_FIELD,) if graph_host == FACEBOOK_LOGIN_HOST else ())
    try:
        response = await reader.get(media_id, params={"fields": ",".join(fields)}, account_key=account_key)
    except GraphError:
        # The post is live whatever happens here: say what could not be checked, undo nothing.
        caption: CaptionState = "no" if config_issue == ISSUE_CAPTION else "not_checkable"
        extra = (W_CAPTION,) if caption == "no" else ()
        tagging = (W_TAGGING,) if config_issue == ISSUE_TAGGING else ()
        return Verification(
            ai_label="not_returned", caption_attached=caption, warnings=(W_READBACK, *extra, *tagging)
        )
    return build_verification(
        response.data, sent_caption, config_issue, expected_product=expected_product, graph_host=graph_host
    )


async def read_back_story(
    reader: GraphReader, media_id: str, graph_host: str, *, account_key: str
) -> Verification:
    """Read a just-published Story back as far as Meta allows: link, time and (Facebook Login) product type.

    Stories are not read back like feed posts. The AI label and a caption are NOT requested (the media
    reference does not list them for Stories, and one unsupported field would fail the whole read), so
    the verdict always says so. The Story is live whatever happens here.
    """
    fields = STORY_FIELDS + ((PRODUCT_FIELD,) if graph_host == FACEBOOK_LOGIN_HOST else ())
    try:
        response = await reader.get(media_id, params={"fields": ",".join(fields)}, account_key=account_key)
    except GraphError:
        return Verification(
            ai_label="not_returned", caption_attached="not_checkable", warnings=(W_READBACK, W_STORY_UNREAD)
        )
    raw = response.data
    product = _product_check(raw, "STORY", graph_host)
    extra = (W_STORY_PRODUCT,) if product == "no" else ()
    return Verification(
        ai_label="not_returned",
        caption_attached="not_checkable",
        permalink=_permalink(raw),
        product_type=_product(raw),
        product_check=product,
        warnings=(W_STORY_UNREAD, *extra),
    )
