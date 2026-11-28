"""Undo where Meta allows it: delete_media and set_comments_enabled.

Both are thin shells over the write guard (capability gate, caps, pacing, approval, audit) and
are EXPERIMENTAL: Meta documents media delete only for the Facebook Login path, and the comment
toggle was never confirmed live. Neither sends anything unless the person's own request asks, and
nothing read from Instagram can reach them (they are registered only with their capability on).
A DELETE is one request, never retried.
"""

import re
from typing import Any, Final

from pydantic import Field

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.graph.errors import GraphError
from feedhelm_mcp.i18n.catalog import t
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.errors import INSTAGRAM_LOGIN_HOST
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey, NumericId
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.target_ids import target_fields
from feedhelm_mcp.tools.write_result import WriteResult, to_write_result

DELETE_PERMISSION: Final = "instagram_manage_contents"
COMMENTS_PERMISSION: Final = "instagram_manage_comments"
DELETE_FIELDS: Final = "id,media_type,media_product_type,permalink,timestamp"
_ENUM: Final = re.compile(r"^[A-Z_]{1,40}$")
_STAMP: Final = re.compile(r"^\d{4}-\d{2}-\d{2}T[0-9:.+\-Z]{1,32}$")
MAX_LINK_CHARS: Final = 300

DELETE_DESCRIPTION = describe(
    "Deletes one published post, Reel, Story or a whole carousel. This cannot be undone: its likes "
    "and comments are lost. Instagram documents deleting only for accounts connected through "
    "Facebook; on other connections this refuses and the person must delete it in the Instagram "
    "app. One picture inside a carousel cannot be deleted on its own. Use dry_run first to see "
    "which post would be deleted.",
    experimental=True,
    write=True,
    untrusted=True,
)
TOGGLE_DESCRIPTION = describe(
    "Turns comments on or off for one published post, then reads the setting back to confirm it. "
    "This does not delete existing comments. It does not work for live videos. Use dry_run first to "
    "see the current setting.",
    experimental=True,
    write=True,
    untrusted=True,
)


class UndoResult(WriteResult):
    warnings: list[str] = Field(default_factory=list)


def _clean_enum(value: object) -> str | None:
    return value if isinstance(value, str) and _ENUM.match(value) else None


def _clean_stamp(value: object) -> str | None:
    return value if isinstance(value, str) and _STAMP.match(value) else None


def _clean_link(value: object) -> str | None:
    if not isinstance(value, str) or not value.startswith("https://") or len(value) > MAX_LINK_CHARS:
        return None
    return None if any(ch.isspace() for ch in value) else value


def _state(value: object) -> str:
    return "unknown" if not isinstance(value, bool) else ("on" if value else "off")


def _result(outcome: Any, rt: ReadRuntime, warnings: list[str]) -> UndoResult:
    base = to_write_result(outcome, rt.lang)
    return UndoResult(**base.model_dump(), warnings=warnings)


def undo_specs(rt: ReadRuntime, guard: GuardPort, settings: Settings) -> list[ToolSpec]:
    async def delete_media(
        media_id: NumericId,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> UndoResult:
        if settings.graph_host == INSTAGRAM_LOGIN_HOST:
            raise ToolProblem("publish.delete_not_on_this_login")  # local refusal: nothing is sent
        ig = rt.require_ig_user_id()

        async def preview(reader: ReadOnlyGraph) -> Preview:
            response = await reader.get(media_id, params={"fields": DELETE_FIELDS}, account_key=ig)
            fields = {
                **target_fields(media_id=media_id),
                "media_type": _clean_enum(response.data.get("media_type")),
                "product_type": _clean_enum(response.data.get("media_product_type")),
                "timestamp": _clean_stamp(response.data.get("timestamp")),
                "permalink": _clean_link(response.data.get("permalink")),
                "warning": t("publish.delete_is_final", rt.lang),
            }
            return Preview(summary_key="write.dry_run", fields=fields, would_change=True)

        async def execute(writer: GraphWriter) -> str:
            response = await writer.delete(media_id, account_key=ig)
            if response.data.get("success") is not True:
                raise AmbiguousWriteError  # sent, but the answer was not a clear success
            deleted = response.data.get("deleted_id")
            return str(deleted) if isinstance(deleted, str | int) and str(deleted) else media_id

        outcome = await guard.run(
            WriteRequest(tool="delete_media", capability="delete", args={"media_id": media_id}),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        return _result(outcome, rt, [])

    async def set_comments_enabled(
        media_id: NumericId,
        enabled: bool,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> UndoResult:
        ig = rt.require_ig_user_id()
        warnings: list[str] = []

        async def preview(reader: ReadOnlyGraph) -> Preview:
            response = await reader.get(
                media_id, params={"fields": "is_comment_enabled,permalink"}, account_key=ig
            )
            current = _state(response.data.get("is_comment_enabled"))
            fields = {
                **target_fields(media_id=media_id),
                "permalink": _clean_link(response.data.get("permalink")),
                "current": current,
                "requested": _state(enabled),
            }
            return Preview(
                summary_key="write.dry_run", fields=fields, would_change=current != _state(enabled)
            )

        async def execute(writer: GraphWriter) -> str:
            await writer.post(media_id, data={"comment_enabled": enabled}, account_key=ig)
            try:
                back = await rt.reader().get(
                    media_id, params={"fields": "is_comment_enabled"}, account_key=ig
                )
                confirmed = back.data.get("is_comment_enabled") is enabled
            except GraphError:
                confirmed = False  # the write happened; only the check failed
            if not confirmed:
                warnings.append(t("publish.comments_toggle_not_confirmed", rt.lang))
            return media_id

        outcome = await guard.run(
            WriteRequest(
                tool="set_comments_enabled",
                capability="comments",
                args={"media_id": media_id, "enabled": enabled},
            ),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        return _result(outcome, rt, warnings)

    return [
        ToolSpec(
            name="delete_media",
            title=title("Delete a post", experimental=True),
            description=DELETE_DESCRIPTION,
            fn=delete_media,
            read_only=False,
            destructive=True,
            idempotent=False,
            experimental=True,
            untrusted_output=True,
            capability="delete",
            permission=DELETE_PERMISSION,
        ),
        ToolSpec(
            name="set_comments_enabled",
            title=title("Turn comments on or off for a post", experimental=True),
            description=TOGGLE_DESCRIPTION,
            fn=set_comments_enabled,
            read_only=False,
            destructive=False,
            idempotent=False,
            experimental=True,
            untrusted_output=True,
            capability="comments",
            permission=COMMENTS_PERMISSION,
        ),
    ]
