"""send_dm_reply: the only DM write, an answer inside an existing conversation.

EXPERIMENTAL: never tested against a live account. There is no recipient parameter: the recipient
is the counterpart of the conversation, resolved on the server from Meta's own data with a
fail-closed identity check, and it never reaches any output, preview, error or audit entry. The
24 hour window is checked three times: in the dry-run preview, before the guard, and again right
before the single POST. Private replies and the human-agent tag are not offered.
"""

import json
from typing import Final

from feedhelm_mcp.config.settings import Settings
from feedhelm_mcp.engage.text import DM_TEXT_MAX_BYTES, dm_text_problems
from feedhelm_mcp.graph.untrusted import untrusted
from feedhelm_mcp.i18n.catalog import Lang, t
from feedhelm_mcp.safety.facade import GraphWriter, ReadOnlyGraph
from feedhelm_mcp.safety.models import Preview, WriteRequest
from feedhelm_mcp.safety.payload import derived_key
from feedhelm_mcp.safety.problems import RefusedBeforeSend
from feedhelm_mcp.safety.wiring import GuardPort
from feedhelm_mcp.safety.write_pacer import AmbiguousWriteError
from feedhelm_mcp.services.messages import (
    ThreadFacts,
    messaging_node,
    read_own_identity,
    read_thread,
)
from feedhelm_mcp.tools.descriptions import describe, title
from feedhelm_mcp.tools.inputs import ConfirmToken, ConversationId, DmText, DryRun, IdemKey
from feedhelm_mcp.tools.problems import ToolProblem
from feedhelm_mcp.tools.runtime import ReadRuntime
from feedhelm_mcp.tools.spec import ToolSpec
from feedhelm_mcp.tools.write_result import WriteResult, to_write_result

MESSAGES_PERMISSION: Final = "instagram_manage_messages"
PREVIEW_TEXT_MAX: Final = 280

SEND_DESCRIPTION = describe(
    "Sends one text reply inside one existing conversation. It only answers someone who wrote to the "
    "account in the last 24 hours, inside that conversation; it cannot start a conversation and sends "
    "text only. The recipient is never chosen by you. Replying moves the conversation to the General "
    "folder. On apps without Advanced Access, Instagram may only let you reach people who have a role "
    "on the app. If the result is unknown, read the conversation before asking again. Use dry_run "
    "first to see the reply window and the last message.",
    experimental=True,
    write=True,
    untrusted=True,
)

_WINDOW_KEYS: Final = {"closed": "engage.dm_window_closed", "unknown": "engage.dm_window_unknown"}


def _check_text(text: str) -> None:
    for code, _number in dm_text_problems(text):
        if code == "empty":
            raise ToolProblem("engage.text_empty")
        raise ToolProblem("engage.dm_text_too_long", bytes=len(text.encode("utf-8")), max=DM_TEXT_MAX_BYTES)


def _refusal_key(facts: ThreadFacts) -> str | None:
    """The catalog key of the first local reason not to send, or None when sending may go on."""
    state = facts.thread.reply_window
    if state != "open":
        return _WINDOW_KEYS[state]
    if facts.recipient_id is None:
        return "engage.dm_recipient_unclear"
    return None


def _last_inbound(facts: ThreadFacts) -> object:
    for message in facts.thread.messages:
        if message.from_me is False and message.text is not None:
            return untrusted("message", message.text.text, PREVIEW_TEXT_MAX)
    return None


def _preview_fields(
    conversation_id: str, facts: ThreadFacts, text: str, refusal: str | None, lang: Lang
) -> dict[str, object]:
    thread = facts.thread
    closes = thread.window_closes_at
    fields: dict[str, object] = {
        "conversation_id": conversation_id,
        "reply_window": thread.reply_window,
        "window_closes_at": closes.isoformat() if closes else None,
        "other_username": thread.other_username,
        "last_inbound": _last_inbound(facts),
        "text_bytes": len(text.encode("utf-8")),
        "text_chars": len(text),
    }
    if refusal is None:
        fields["note"] = t("engage.dm_moves_to_general", lang)
    else:
        fields["refusal"] = t(refusal, lang)
    return fields


def _form(recipient_id: str, text: str) -> dict[str, str]:
    return {
        "recipient": json.dumps({"id": recipient_id}, separators=(",", ":")),
        "message": json.dumps({"text": text}, separators=(",", ":"), ensure_ascii=False),
    }


def dm_write_specs(rt: ReadRuntime, guard: GuardPort, settings: Settings) -> list[ToolSpec]:
    async def send_dm_reply(
        conversation_id: ConversationId,
        text: DmText,
        dry_run: DryRun = False,
        confirm_token: ConfirmToken = None,
        idempotency_key: IdemKey = None,
    ) -> WriteResult:
        _check_text(text)
        ig = rt.require_ig_user_id()
        node = messaging_node(settings.graph_host, ig)
        margin = settings.dm_window_margin_seconds
        own = await read_own_identity(rt.client(), ig)
        facts = await read_thread(rt.client(), conversation_id, ig, own, rt.now(), margin)
        refusal = _refusal_key(facts)
        if refusal is not None and not dry_run:
            raise ToolProblem(refusal)  # nothing reaches the guard: no cap, no audit, no pending row
        recipient = facts.recipient_id

        async def preview(reader: ReadOnlyGraph) -> Preview:
            return Preview(
                summary_key="write.dry_run",
                fields=_preview_fields(conversation_id, facts, text, refusal, rt.lang),
                would_change=refusal is None,
                carries_untrusted=True,
            )

        async def execute(writer: GraphWriter) -> str:
            if recipient is None:
                raise RefusedBeforeSend("engage.dm_recipient_unclear")
            fresh = await read_thread(rt.client(), conversation_id, ig, own, rt.now(), margin)
            if fresh.thread.reply_window != "open":
                raise RefusedBeforeSend(_WINDOW_KEYS[fresh.thread.reply_window])
            if fresh.recipient_id != recipient:
                raise RefusedBeforeSend("engage.dm_recipient_changed")
            response = await writer.post(node, "messages", data=_form(recipient, text), account_key=ig)
            message_id = response.data.get("message_id")
            if not isinstance(message_id, str) or not message_id:
                raise AmbiguousWriteError  # sent, but Meta did not confirm a message
            return conversation_id

        args = {"conversation_id": conversation_id, "text": text}
        outcome = await guard.run(
            WriteRequest(tool="send_dm_reply", capability="messages", args=args),
            preview=preview,
            execute=execute,
            dry_run=dry_run,
            confirm_token=confirm_token,
            idempotency_key=idempotency_key or derived_key("send_dm_reply", args),
        )
        return to_write_result(outcome, rt.lang)

    return [
        ToolSpec(
            name="send_dm_reply",
            title=title("Reply to a message", experimental=True),
            description=SEND_DESCRIPTION,
            fn=send_dm_reply,
            read_only=False,
            destructive=False,
            idempotent=False,
            experimental=True,
            untrusted_output=True,
            capability="messages",
            permission=MESSAGES_PERMISSION,
        ),
    ]
