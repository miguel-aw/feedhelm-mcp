"""The optional publish parameters (people tags, place, collaborators, cover, trial Reel, partnership
label) as plain data. Pure: no I/O, no text for the person.

Meta's media reference (checked 2026-12-02) allows each one only on some kinds of post; the tool layer
refuses the rest before anything is sent (see `tools/publish_extras.py`). This module only turns the
already validated values into container parameters and into the arguments that are hashed for the
approval code and the repeat check, so changing any of them changes both. Nothing here is verified
live: every field was built and tested against a fake Graph only.
"""

import json
from dataclasses import dataclass
from typing import Any, Final, Literal

from feedhelm_mcp.publish.builder import ContainerParams

USERNAME_PATTERN: Final = r"^[A-Za-z0-9._]{1,30}$"
LOCATION_PATTERN: Final = r"^\d{1,32}$"
SPONSOR_PATTERN: Final = r"^\d{1,32}$"
MAX_USER_TAGS: Final = 20  # our own cap; the reference does not state one
MAX_COLLABORATORS: Final = 3
MAX_SPONSORS: Final = 2

type Surface = Literal["image", "reel", "carousel", "story"]
type TrialStrategy = Literal["MANUAL", "SS_PERFORMANCE"]


@dataclass(frozen=True)
class TagSpec:
    username: str
    x: float | None = None
    y: float | None = None

    def as_dict(self) -> dict[str, Any]:
        found: dict[str, Any] = {"username": self.username}
        if self.x is not None and self.y is not None:
            found.update(x=self.x, y=self.y)
        return found


@dataclass(frozen=True)
class PublishExtras:
    user_tags: tuple[TagSpec, ...] = ()
    location_id: str | None = None
    collaborators: tuple[str, ...] = ()
    cover_url: str | None = None
    cover_from_file: bool = False  # the cover is uploaded with the video; its link is filled in later
    trial: TrialStrategy | None = None
    paid_partnership: bool = False
    sponsor_ids: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return self == PublishExtras()

    def hash_args(self) -> dict[str, Any]:
        """What the approval code and the repeat check cover. Only what was set, so a call without
        extras hashes exactly as before this feature existed."""
        found: dict[str, Any] = {}
        if self.user_tags:
            found["user_tags"] = [tag.as_dict() for tag in self.user_tags]
        if self.location_id is not None:
            found["location_id"] = self.location_id
        if self.collaborators:
            found["collaborators"] = list(self.collaborators)
        if self.cover_url is not None:
            found["cover_url"] = self.cover_url
        if self.cover_from_file:
            found["cover_from_file"] = True
        if self.trial is not None:
            found["trial_graduation"] = self.trial
        if self.paid_partnership:
            found["is_paid_partnership"] = True
        if self.sponsor_ids:
            found["sponsor_ids"] = list(self.sponsor_ids)
        return found

    def container_params(self) -> ContainerParams:
        """The Graph parameters. Lists and objects travel as JSON text in the form body."""
        params: ContainerParams = {}
        if self.user_tags:
            params["user_tags"] = _json([tag.as_dict() for tag in self.user_tags])
        if self.location_id is not None:
            params["location_id"] = self.location_id
        if self.collaborators:
            params["collaborators"] = _json(list(self.collaborators))
        if self.cover_url is not None:
            params["cover_url"] = self.cover_url
        if self.trial is not None:
            params["trial_params"] = _json({"graduation_strategy": self.trial})
        if self.paid_partnership or self.sponsor_ids:
            params["is_paid_partnership"] = True
        if self.sponsor_ids:
            params["branded_content_sponsor_ids"] = _json([int(sponsor) for sponsor in self.sponsor_ids])
        return params


def _json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def with_extras(args: dict[str, Any], extras: PublishExtras) -> dict[str, Any]:
    """Business args plus an `extras` entry only when something was set."""
    return args if extras.is_empty else {**args, "extras": extras.hash_args()}


def extras_from_args(args: Any) -> PublishExtras:
    """Rebuild the extras from hashed args (used when a stored request is replayed)."""
    stored = args.get("extras") if hasattr(args, "get") else None
    if not isinstance(stored, dict):
        return PublishExtras()
    return PublishExtras(
        user_tags=tuple(
            TagSpec(str(tag["username"]), tag.get("x"), tag.get("y")) for tag in stored.get("user_tags", [])
        ),
        location_id=stored.get("location_id"),
        collaborators=tuple(stored.get("collaborators", [])),
        cover_url=stored.get("cover_url"),
        cover_from_file=bool(stored.get("cover_from_file", False)),
        trial=stored.get("trial_graduation"),
        paid_partnership=bool(stored.get("is_paid_partnership", False)),
        sponsor_ids=tuple(stored.get("sponsor_ids", [])),
    )
