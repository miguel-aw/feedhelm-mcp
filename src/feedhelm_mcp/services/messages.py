"""GET-only DM reads: conversations and one thread. No i18n; message bodies are never logged.

Every message text and username is returned wrapped as UntrustedText. Other people's ids (IGSIDs)
stay inside ThreadFacts, a dataclass that is never an output model, so no tool can echo them.
The reply window, from_me and the recipient are decided here, from the data, never by the model.
Only the opaque `after` cursor is surfaced; Meta-built paging URLs are neither returned nor followed.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from feedhelm_mcp.engage.identity import Sender, counterpart, is_own
from feedhelm_mcp.engage.window import DmFact, window_verdict
from feedhelm_mcp.graph.errors import ErrorKind, GraphError
from feedhelm_mcp.graph.untrusted import UNTRUSTED_NOTICE, UntrustedText, untrusted
from feedhelm_mcp.services.account import read_account
from feedhelm_mcp.services.paging import next_cursor, valid_cursor
from feedhelm_mcp.services.rawfields import time_field
from feedhelm_mcp.services.reader import GraphReader

CONVERSATION_PAGE_MAX: Final = 20
CONVERSATION_PAGE_DEFAULT: Final = 10
MESSAGE_DETAIL_MAX: Final = 20  # Meta only lets the 20 most recent messages be read
MESSAGE_TEXT_MAX_CHARS: Final = 2000
USERNAME_MAX_CHARS: Final = 100

CONVERSATION_LIST_FIELDS: Final = "id,updated_time,messages.limit(1){from,to,created_time}"
CONVERSATION_LIST_FALLBACK_FIELDS: Final = "id,updated_time"
THREAD_FIELDS: Final = "messages.limit(20){id,created_time,from,to,message}"

INSTAGRAM_LOGIN_HOST: Final = "graph.instagram.com"

type ReplyWindow = Literal["open", "closed", "unknown"]


@dataclass(frozen=True)
class OwnIdentity:
    ids: frozenset[str]
    username: str | None


class ConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str
    updated_time: datetime | None = None
    other_username: UntrustedText | None = None


class ConversationPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    items: list[ConversationSummary]
    next_cursor: str | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


class DmMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    created_time: datetime | None = None
    from_me: bool | None = None
    text: UntrustedText | None = None


class DmThread(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    conversation_id: str
    other_username: UntrustedText | None = None
    messages: list[DmMessage]
    reply_window: ReplyWindow
    window_closes_at: datetime | None = None
    untrusted_notice: str = UNTRUSTED_NOTICE


@dataclass(frozen=True)
class ThreadFacts:
    """Server-side only: the output thread plus the recipient id the send tool needs."""

    thread: DmThread
    recipient_id: str | None


def messaging_node(graph_host: str, ig_user_id: str) -> str:
    """Instagram Login addresses the account as `me`; Facebook Login uses the numeric id."""
    return "me" if graph_host == INSTAGRAM_LOGIN_HOST else ig_user_id


async def read_own_identity(client: GraphReader, ig_user_id: str) -> OwnIdentity:
    account = await read_account(client, ig_user_id)
    name = account.username.casefold() if account.username else None
    return OwnIdentity(ids=frozenset({ig_user_id}), username=name)


def _rows(container: object) -> list[Mapping[str, Any]]:
    if not isinstance(container, Mapping):
        return []
    rows = container.get("data")
    return [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []


def _str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _sender(raw: object) -> Sender:
    if not isinstance(raw, Mapping):
        return Sender(None, None)
    return Sender(_str(raw.get("id")), _str(raw.get("username")))


def _participants(raw: Mapping[str, Any]) -> list[Sender]:
    return [_sender(raw.get("from")), *[_sender(row) for row in _rows(raw.get("to"))]]


def _other_username(raws: list[Mapping[str, Any]], own: OwnIdentity) -> UntrustedText | None:
    """The first participant, newest message first, who is not the account (and is identifiable)."""
    for raw in raws:
        for person in _participants(raw):
            if is_own(person, own.ids, own.username) is False and person.username is not None:
                return untrusted("username", person.username, USERNAME_MAX_CHARS)
    return None


def _validated_params(fields: str, limit: int, after: str | None) -> dict[str, str | int]:
    if not 1 <= limit <= CONVERSATION_PAGE_MAX:
        raise ValueError(f"limit must be between 1 and {CONVERSATION_PAGE_MAX}")
    params: dict[str, str | int] = {"platform": "instagram", "fields": fields, "limit": limit}
    if after is not None:
        if not valid_cursor(after):
            raise ValueError("cursor has an invalid format")
        params["after"] = after
    return params


def _summary(row: Mapping[str, Any], own: OwnIdentity) -> ConversationSummary | None:
    conversation_id = _str(row.get("id"))
    if conversation_id is None:
        return None
    return ConversationSummary(
        conversation_id=conversation_id,
        updated_time=time_field(row, "updated_time"),
        other_username=_other_username(_rows(row.get("messages")), own),
    )


def _is_nested_refusal(err: GraphError) -> bool:
    return err.kind is ErrorKind.INVALID_REQUEST and err.code == 100


async def list_conversations(
    client: GraphReader,
    node: str,
    ig_user_id: str,
    own: OwnIdentity,
    *,
    limit: int,
    after: str | None,
) -> ConversationPage:
    params = _validated_params(CONVERSATION_LIST_FIELDS, limit, after)
    try:
        response = await client.get(node, "conversations", params=params, account_key=ig_user_id)
    except GraphError as err:
        if not _is_nested_refusal(err):
            raise
        params["fields"] = CONVERSATION_LIST_FALLBACK_FIELDS
        response = await client.get(node, "conversations", params=params, account_key=ig_user_id)
    items = [item for row in _rows(response.data) if (item := _summary(row, own)) is not None]
    return ConversationPage(items=items, next_cursor=next_cursor(response.data))


def _newest_first(raws: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Newest first; messages without a readable time keep Meta's order after the dated ones."""
    dated = [(time_field(raw, "created_time"), raw) for raw in raws]
    known = sorted((pair for pair in dated if pair[0] is not None), key=lambda pair: pair[0], reverse=True)  # type: ignore[arg-type, return-value]
    unknown = [pair for pair in dated if pair[0] is None]
    return [raw for _, raw in [*known, *unknown]]


def _from_me(raw: Mapping[str, Any], own: OwnIdentity) -> bool | None:
    return is_own(_sender(raw.get("from")), own.ids, own.username)


def _message(raw: Mapping[str, Any], own: OwnIdentity) -> DmMessage:
    return DmMessage(
        created_time=time_field(raw, "created_time"),
        from_me=_from_me(raw, own),
        text=untrusted("message", raw.get("message"), MESSAGE_TEXT_MAX_CHARS),
    )


async def read_thread(
    client: GraphReader,
    conversation_id: str,
    ig_user_id: str,
    own: OwnIdentity,
    now: datetime,
    margin_s: int,
) -> ThreadFacts:
    response = await client.get(conversation_id, params={"fields": THREAD_FIELDS}, account_key=ig_user_id)
    raws = _newest_first(_rows(response.data.get("messages")))[:MESSAGE_DETAIL_MAX]
    messages = [_message(raw, own) for raw in raws]
    verdict = window_verdict(
        [DmFact(m.created_time, m.from_me) for m in messages], now=now, margin_s=margin_s
    )
    senders = [person for raw in raws for person in _participants(raw)]
    thread = DmThread(
        conversation_id=conversation_id,
        other_username=_other_username(raws, own),
        messages=messages,
        reply_window=verdict.state,
        window_closes_at=verdict.closes_at,
    )
    return ThreadFacts(thread=thread, recipient_id=counterpart(senders, own.ids, own.username))
