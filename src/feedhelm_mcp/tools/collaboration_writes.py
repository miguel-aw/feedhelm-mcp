"""respond_to_collaboration_invite: accept or decline one pending collaboration invitation.

EXPERIMENTAL: never tested against a live account. The capability `collaboration` is off by default and
is never offered in guided setup. The invitation is read first (one GET) and the call is refused when
the id is not among the pending invitations, so only an invitation that really exists can be answered.
The approval is tied to the invitation id and the answer (accept or decline). One invitation per call,
one request per write, never retried; Meta allows 50 of these per account per day.
"""

from typing import Final

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.payload import derived_key
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.services.collaboration import CollaborationInvite, list_invites
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.discovery_support import require_facebook_login
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey, NumericId
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.target_ids import target_fields
from feedhelm_mcp.tools.write_result import WriteResult, to_write_result

SEARCH_PAGE: Final = 25  # pending invitations looked through before the call is refused

RESPOND_DESCRIPTION = describe(
    "Accepts or declines one pending collaboration invitation from another account, one invitation "
    "at a time (media_id is the id shown by list_collaboration_invites; accept true or false). "
    "Accepting makes your account a collaborator on that account's post; the answer cannot be "
    "changed through this tool. An id that is not among your pending invitations is refused. Use "
    "dry_run first to see who invited you and the caption.",
    experimental=True,
    write=True,
    untrusted=True,
)


async def _find_invite(rt: ReadRuntime, media_id: str, ig: str) -> CollaborationInvite:
    page = await list_invites(rt.reader(), ig, limit=SEARCH_PAGE, after=None)
    for invite in page.items:
        if invite.media_id == media_id:
            return invite
    raise ToolProblem("tool.collaboration.invite_not_found")


def collaboration_write_specs(rt: ReadRuntime, guard: GuardPort, settings: Settings) -> list[ToolSpec]:
    async def respond_to_collaboration_invite(
        media_id: NumericId,
        accept: bool,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> WriteResult:
        require_facebook_login(rt)
        ig = rt.require_ig_user_id()
        invite = await _find_invite(rt, media_id, ig)  # one GET; nothing is sent yet

        async def preview(reader: ReadOnlyGraph) -> Preview:
            fields: dict[str, object] = {
                **target_fields(media_id=media_id),
                "answer": "accept" if accept else "decline",
                "invited_by": invite.owner_username,
                "caption": invite.caption,
            }
            return Preview(
                summary_key="write.dry_run", fields=fields, would_change=True, carries_untrusted=True
            )

        async def execute(writer: GraphWriter) -> str:
            response = await writer.post(
                ig,
                "collaboration_invites",
                data={"media_id": media_id, "accept": accept},
                account_key=ig,
            )
            if response.data.get("success") is not True:
                raise AmbiguousWriteError  # sent, but the answer was not a clear success
            return media_id

        args = {"media_id": media_id, "accept": accept}
        outcome = await guard.run(
            WriteRequest(tool="respond_to_collaboration_invite", capability="collaboration", args=args),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key or derived_key("respond_to_collaboration_invite", args),
        )
        return to_write_result(outcome, rt.lang)

    return [
        ToolSpec(
            name="respond_to_collaboration_invite",
            title=title("Accept or decline a collaboration invitation", experimental=True),
            description=RESPOND_DESCRIPTION,
            fn=respond_to_collaboration_invite,
            read_only=False,
            destructive=False,
            idempotent=False,
            experimental=True,
            untrusted_output=True,
            capability="collaboration",
            permission="instagram_basic",
        ),
    ]
