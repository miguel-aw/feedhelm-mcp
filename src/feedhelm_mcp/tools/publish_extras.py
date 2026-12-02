"""The optional publish settings as tool inputs: bounded types, the per-kind rules, plain-words preview.

Meta allows each setting only on some kinds of post (media reference, read 2026-12-02); everything
else is refused here, before any request, with a plain message. All text from the model (usernames,
place id, sponsor ids, links) passes a strict shape first, so none of it can carry instructions or
markup to Meta or back to the model. Every setting is [EXPERIMENTAL]: built against a fake Graph only.
"""

from dataclasses import replace
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.publish.extras import (
    LOCATION_PATTERN,
    MAX_COLLABORATORS,
    MAX_SPONSORS,
    MAX_USER_TAGS,
    SPONSOR_PATTERN,
    PublishExtras,
    Surface,
    TagSpec,
    TrialStrategy,
)
from feedhelm_mcp.publish.urls import MAX_URL_CHARS
from feedhelm_mcp.services.media import FACEBOOK_LOGIN_HOST
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.publish_run import PublishRequest
from feedhelm_mcp.tools.shapes import SHORT_SCHEMA_MAX, USERNAME, Shape

X = "[EXPERIMENTAL] "
Username = Annotated[
    str, Field(max_length=SHORT_SCHEMA_MAX, description="Instagram username, no @"), USERNAME
]
_LOCATION_SHAPE = Shape("tool.shape.id", LOCATION_PATTERN)
_SPONSOR_SHAPE = Shape("tool.shape.id", SPONSOR_PATTERN)


class UserTag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: Username
    x: Annotated[
        float | None,
        Field(default=None, ge=0, le=1, allow_inf_nan=False, description="From the left edge, 0 to 1"),
    ] = None
    y: Annotated[
        float | None,
        Field(default=None, ge=0, le=1, allow_inf_nan=False, description="From the top edge, 0 to 1"),
    ] = None


UserTags = Annotated[
    list[UserTag] | None,
    Field(
        max_length=MAX_USER_TAGS,
        description=X + "People to tag, notified by Instagram. A picture needs x and y for each; a Reel "
        "takes none; a Story may give both or neither. Not for carousels.",
    ),
]
LocationId = Annotated[
    str | None,
    Field(
        max_length=SHORT_SCHEMA_MAX,
        description=X + "Id of a Facebook Page that has a location, numbers only. Not for Stories.",
    ),
    _LOCATION_SHAPE,
]
Collaborators = Annotated[
    list[Username] | None,
    Field(
        max_length=MAX_COLLABORATORS,
        description=X + "Up to 3 usernames invited as collaborators. The invitation goes to other "
        "people. Pictures, Reels and carousels only, never Stories.",
    ),
]
CoverUrl = Annotated[
    str | None,
    Field(
        min_length=1,
        max_length=MAX_URL_CHARS,
        description=X + "Public https link of a JPEG used as the Reel cover; wins over thumb_offset_ms.",
    ),
]
TrialGraduation = Annotated[
    Literal["MANUAL", "SS_PERFORMANCE"] | None,
    Field(
        description=X + "Publish the Reel as a trial Reel, shown only to people who do not follow the "
        "account. MANUAL: the person moves it to followers in the app. SS_PERFORMANCE: Instagram does it "
        "if the Reel does well.",
    ),
]
PaidPartnership = Annotated[
    bool,
    Field(
        description=X + "Show the 'Paid partnership' label. A legal disclosure, only on Facebook Login; "
        "set it only when the person says the post is paid or sponsored."
    ),
]
SponsorIds = Annotated[
    list[Annotated[str, Field(max_length=SHORT_SCHEMA_MAX), _SPONSOR_SHAPE]] | None,
    Field(
        max_length=MAX_SPONSORS,
        description=X + "Numeric Instagram ids of up to 2 brand accounts to name as partners (they must "
        "be professional accounts). Facebook Login only.",
    ),
]

# What Meta's reference allows where (media reference and publishing guide, 2026-12-02).
_ALLOWED: Final[dict[str, frozenset[Surface]]] = {
    "user_tags": frozenset({"image", "reel", "story"}),
    "location_id": frozenset({"image", "reel", "carousel"}),
    "collaborators": frozenset({"image", "reel", "carousel"}),
    "cover_url": frozenset({"reel"}),
    "trial_graduation_strategy": frozenset({"reel"}),
    "is_paid_partnership": frozenset({"image", "reel", "carousel"}),
    "branded_content_sponsor_ids": frozenset({"image", "reel", "carousel"}),
}


_SURFACE_KEYS: Final[dict[str, str]] = {
    "image": "publish.surface_image",
    "reel": "publish.surface_reel",
    "carousel": "publish.surface_carousel",
    "story": "publish.surface_story",
}
_TRIAL_KEYS: Final[dict[str, str]] = {
    "MANUAL": "publish.pv_trial_manual",
    "SS_PERFORMANCE": "publish.pv_trial_ss_performance",
}


def _check_surface(surface: Surface, lang: Lang, given: dict[str, bool]) -> None:
    for name, present in given.items():
        if present and surface not in _ALLOWED[name]:
            where = t(_SURFACE_KEYS[surface], lang)
            raise ToolProblem("publish.extra_not_for", param=name, where=where)


def _tags(surface: Surface, tags: list[UserTag] | None) -> tuple[TagSpec, ...]:
    found: list[TagSpec] = []
    seen: set[str] = set()
    for tag in tags or []:
        if tag.username.lower() in seen:
            raise ToolProblem("publish.extra_duplicate")
        seen.add(tag.username.lower())
        if (tag.x is None) != (tag.y is None):
            raise ToolProblem("publish.extra_tag_position_pair")
        if surface == "image" and tag.x is None:
            raise ToolProblem("publish.extra_tag_position_needed")
        if surface == "reel" and tag.x is not None:
            raise ToolProblem("publish.extra_tag_position_reel")
        found.append(TagSpec(tag.username, tag.x, tag.y))
    return tuple(found)


def build_extras(
    surface: Surface,
    *,
    lang: Lang,
    graph_host: str,
    user_tags: list[UserTag] | None = None,
    location_id: str | None = None,
    collaborators: list[str] | None = None,
    cover_url: str | None = None,
    cover_from_file: bool = False,
    trial_graduation: TrialStrategy | None = None,
    paid_partnership: bool = False,
    sponsor_ids: list[str] | None = None,
) -> PublishExtras:
    """Check the settings against the kind of post and build the validated value. Raises ToolProblem."""
    _check_surface(
        surface,
        lang,
        {
            "user_tags": bool(user_tags),
            "location_id": location_id is not None,
            "collaborators": bool(collaborators),
            "cover_url": cover_url is not None or cover_from_file,
            "trial_graduation_strategy": trial_graduation is not None,
            "is_paid_partnership": paid_partnership,
            "branded_content_sponsor_ids": bool(sponsor_ids),
        },
    )
    if (paid_partnership or sponsor_ids) and graph_host != FACEBOOK_LOGIN_HOST:
        raise ToolProblem("publish.partnership_needs_facebook_login")
    names = [name.lower() for name in collaborators or []]
    if len(set(names)) != len(names) or len(set(sponsor_ids or [])) != len(sponsor_ids or []):
        raise ToolProblem("publish.extra_duplicate")
    return PublishExtras(
        user_tags=_tags(surface, user_tags),
        location_id=location_id,
        collaborators=tuple(collaborators or ()),
        cover_url=cover_url,
        cover_from_file=cover_from_file,
        trial=trial_graduation,
        paid_partnership=paid_partnership or bool(sponsor_ids),
        sponsor_ids=tuple(sponsor_ids or ()),
    )


def _person(tag: TagSpec) -> str:
    return tag.username if tag.x is None else f"{tag.username} (x {tag.x:.2f}, y {tag.y or 0:.2f})"


def extras_preview(extras: PublishExtras, lang: Lang) -> dict[str, Any]:
    """The dry-run lines, in plain words. Empty when nothing was set."""
    fields: dict[str, Any] = {}
    if extras.user_tags:
        names = ", ".join(_person(tag) for tag in extras.user_tags)
        fields["people_tagged"] = t("publish.pv_people", lang, count=len(extras.user_tags), names=names)
    if extras.location_id is not None:
        fields["place"] = t("publish.pv_place", lang, place=extras.location_id)
    if extras.collaborators:
        names = ", ".join(extras.collaborators)
        fields["collaborators"] = t("publish.pv_collab", lang, count=len(extras.collaborators), names=names)
    if extras.cover_url is not None:
        host = extras.cover_url.split("/")[2] if extras.cover_url.count("/") >= 2 else "?"
        fields["cover"] = t("publish.pv_cover_url", lang, host=host)
    if extras.cover_from_file:
        fields["cover"] = t("publish.pv_cover_file", lang)
    if extras.trial is not None:
        how = t(_TRIAL_KEYS[extras.trial], lang)
        fields["trial_reel"] = t("publish.pv_trial", lang, how=how)
    if extras.paid_partnership:
        sponsors = ", ".join(extras.sponsor_ids)
        key = "publish.pv_partnership_with" if sponsors else "publish.pv_partnership"
        fields["partnership_label"] = t(key, lang, sponsors=sponsors)
    return fields


def attach_extras(request: PublishRequest, extras: PublishExtras, lang: Lang) -> PublishRequest:
    """The request with the settings' dry-run lines (nothing changes when no setting was given)."""
    if extras.is_empty:
        return request
    return replace(
        request,
        preview_fields={**request.preview_fields, **extras_preview(extras, lang)},
        cover_url=extras.cover_url,
    )
