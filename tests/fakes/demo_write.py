"""A demo write tool that exists ONLY under tests/. It is the template Phase 6 and 7 tools copy:
guard.run with a read-only preview and a single POST, behind the capability gate. Production code
never imports this module (a test greps src/ for it)."""

from typing import Annotated

from pydantic import Field

from feedhelm_mcp.graph.untrusted import untrusted
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import ConfirmToken, DryRun, IdemKey, NumericId
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.writes import WriteResult, to_write_result

TEXT_MAX = 300
DESCRIPTION = describe(
    "Demo only: posts one reply under a comment target. Use dry_run to preview first.",
    write=True,
)


def demo_write_specs(rt: ReadRuntime, guard: GuardPort) -> list[ToolSpec]:
    async def demo_write(
        target_id: NumericId,
        text: Annotated[str, Field(min_length=1, max_length=TEXT_MAX)],
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> WriteResult:
        async def preview(reader: ReadOnlyGraph) -> Preview:
            await reader.get(target_id, params={"fields": "id"})
            shown = untrusted("write_payload", text, TEXT_MAX)
            return Preview(
                summary_key="write.dry_run",
                fields={"target_id": target_id, "text": shown},
                would_change=True,
            )

        async def execute(writer: GraphWriter) -> str:
            response = await writer.post(target_id, "replies", data={"message": text})
            return str(response.data["id"])

        outcome = await guard.run(
            WriteRequest(
                tool="demo_write", capability="comments", args={"target_id": target_id, "text": text}
            ),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key,
        )
        return to_write_result(outcome, rt.lang)

    return [
        ToolSpec(
            name="demo_write",
            title=title("Demo write"),
            description=DESCRIPTION,
            fn=demo_write,
            read_only=False,
            destructive=True,
            idempotent=False,
            untrusted_output=True,
            capability="comments",
            permission="instagram_manage_comments",
        )
    ]
