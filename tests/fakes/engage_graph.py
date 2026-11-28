"""respx helpers for Phase 7: comment reads and comment writes. Fictional runtime data only."""

import json
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs

import httpx
import respx

from tests.fakes.graph_fixtures import error_body
from tests.fakes.publish_graph import IG, VERSION

__all__ = [
    "IG",
    "ReplyThread",
    "comment_delete",
    "comment_payload",
    "comment_read",
    "comments_list",
    "conversations_list",
    "dm_message",
    "dm_send",
    "dm_send_fails",
    "dm_send_timeout",
    "hide_post",
    "reply_post",
    "reply_thread",
    "thread",
]


def _path(*parts: str) -> str:
    return "/" + "/".join((VERSION, *parts))


def _sequence(items: Sequence[httpx.Response]) -> Callable[[httpx.Request], httpx.Response]:
    state = {"i": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        item = items[min(state["i"], len(items) - 1)]
        state["i"] += 1
        return item

    return answer


def comment_read(
    router: respx.MockRouter,
    comment_id: str,
    *,
    hidden: bool | Sequence[bool] = False,
    parent_id: str | None = None,
    product_type: str = "FEED",
    text: str = "Nice post",
    username: str = "fan_one",
) -> respx.Route:
    """GET /{comment}; a sequence of `hidden` values answers in order (last repeats)."""
    flags = [hidden] if isinstance(hidden, bool) else list(hidden)
    responses = []
    for flag in flags:
        body: dict[str, Any] = {
            "id": comment_id,
            "hidden": flag,
            "text": text,
            "username": username,
            "timestamp": "2026-11-20T10:00:00+0000",
            "media": {"id": "17920000001", "media_product_type": product_type},
        }
        if parent_id is not None:
            body["parent_id"] = parent_id
        responses.append(httpx.Response(200, json=body))
    route = router.get(_path(comment_id))
    route.mock(side_effect=_sequence(responses))
    return route


def reply_post(
    router: respx.MockRouter, comment_id: str, answer: object = None, status: int = 200
) -> respx.Route:
    body = answer if answer is not None else {"id": "17860000009"}
    return router.post(_path(comment_id, "replies")).respond(status, json=body)


def hide_post(
    router: respx.MockRouter, comment_id: str, answer: object = None, status: int = 200
) -> respx.Route:
    body = answer if answer is not None else {"success": True}
    return router.post(_path(comment_id)).respond(status, json=body)


def comment_delete(
    router: respx.MockRouter, comment_id: str, answer: object = None, status: int = 200
) -> respx.Route:
    body = answer if answer is not None else {"success": True}
    return router.delete(_path(comment_id)).respond(status, json=body)


def comment_fails(
    router: respx.MockRouter, comment_id: str, code: int, subcode: int | None = None
) -> respx.Route:
    return router.post(_path(comment_id, "replies")).respond(400, json=error_body(code, subcode))


def dm_message(
    created_time: datetime,
    sender_id: str,
    sender_username: str | None,
    text: str | None,
    to_id: str,
    to_username: str | None,
    *,
    message_id: str = "mid.example0001",
) -> dict[str, Any]:
    """One message as Meta returns it inside a thread."""
    sender: dict[str, Any] = {"id": sender_id}
    target: dict[str, Any] = {"id": to_id}
    if sender_username is not None:
        sender["username"] = sender_username
    if to_username is not None:
        target["username"] = to_username
    body: dict[str, Any] = {
        "id": message_id,
        "created_time": created_time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "from": sender,
        "to": {"data": [target]},
    }
    if text is not None:
        body["message"] = text
    return body


def conversations_list(
    router: respx.MockRouter,
    node: str,
    rows: Sequence[dict[str, Any]],
    *,
    next_cursor: str | None = None,
    nested: bool = True,
) -> respx.Route:
    """GET /{node}/conversations; with nested=False the nested field list is refused (code 100)."""
    paging: dict[str, Any] = {"cursors": {"after": next_cursor or "END"}}
    if next_cursor is not None:
        paging["next"] = "https://graph.example.invalid/next"
    ok = httpx.Response(200, json={"data": list(rows), "paging": paging})

    def answer(request: httpx.Request) -> httpx.Response:
        if not nested and "messages" in request.url.params.get("fields", ""):
            return httpx.Response(400, json=error_body(100, None))
        return ok

    route = router.get(_path(node, "conversations"))
    route.mock(side_effect=answer)
    return route


def thread(router: respx.MockRouter, conversation_id: str, messages: Sequence[dict[str, Any]]) -> respx.Route:
    """GET /{conversation}: newest message first, as Meta lists them."""
    body = {"id": conversation_id, "messages": {"data": list(messages)}}
    return router.get(_path(conversation_id)).respond(200, json=body)


def dm_send(router: respx.MockRouter, node: str, answer: object = None, status: int = 200) -> respx.Route:
    """POST /{node}/messages; the default answer carries both ids Meta returns."""
    body = answer if answer is not None else {"recipient_id": "9990000042", "message_id": "mid.sent0001"}
    return router.post(_path(node, "messages")).respond(status, json=body)


def dm_send_fails(
    router: respx.MockRouter, node: str, code: int, subcode: int | None = None, status: int = 400
) -> respx.Route:
    return router.post(_path(node, "messages")).respond(status, json=error_body(code, subcode))


def dm_send_timeout(router: respx.MockRouter, node: str) -> respx.Route:
    return router.post(_path(node, "messages")).mock(side_effect=httpx.ReadTimeout("slow"))


class ReplyThread:
    """A comment's replies edge: GET lists what was posted, POST adds a reply (or fails, per `mode`).

    Modes: ok, accept_then_timeout (stored, then the client sees a timeout), lose_then_timeout (never
    stored), no_id (stored, answer without an id), locked (200/5258005), rate_limited, error.
    `posts` counts every POST that reached the fake, so a test can assert zero or one.
    """

    def __init__(self, comment_id: str, own_username: str, now: Callable[[], datetime]) -> None:
        self.comment_id = comment_id
        self.own_username = own_username
        self.now = now
        self.replies: list[dict[str, Any]] = []
        self.mode = "ok"
        self.posts = 0
        self.gets = 0
        self.sent_texts: list[str] = []
        self.more_pages = False
        self.on_get: Callable[[], None] | None = None

    def add_reply(
        self, username: str, text: str, at: datetime | None = None, reply_id: str | None = None
    ) -> None:
        stamp = (at or self.now()).strftime("%Y-%m-%dT%H:%M:%S+0000")
        self.replies.append(
            {
                "id": reply_id or f"1786{len(self.replies):07d}",
                "text": text,
                "username": username,
                "timestamp": stamp,
                "like_count": 0,
                "hidden": False,
            }
        )

    def _get(self, request: httpx.Request) -> httpx.Response:
        self.gets += 1
        if self.on_get is not None:
            self.on_get()
        paging: dict[str, Any] = {"cursors": {"after": "END"}}
        if self.more_pages:
            paging = {"cursors": {"after": "NEXTPAGE"}, "next": "https://graph.example.invalid/next"}
        return httpx.Response(200, json={"data": list(self.replies), "paging": paging})

    @staticmethod
    def _message(request: httpx.Request) -> str:
        raw = request.content.decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
            if isinstance(body, dict):
                return str(body.get("message", ""))
        except ValueError:
            pass
        return parse_qs(raw).get("message", [""])[0]

    def _post(self, request: httpx.Request) -> httpx.Response:
        self.posts += 1
        text = self._message(request)
        match self.mode:
            case "locked":
                return httpx.Response(400, json=error_body(200, 5258005))
            case "rate_limited":
                return httpx.Response(400, json=error_body(4, None))
            case "error":
                return httpx.Response(400, json=error_body(100, None))
            case "lose_then_timeout":
                raise httpx.ReadTimeout("slow")
        self.sent_texts.append(text)
        self.add_reply(self.own_username, text, reply_id="17860000009")
        if self.mode == "accept_then_timeout":
            raise httpx.ReadTimeout("slow")
        if self.mode == "no_id":
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"id": "17860000009"})


def reply_thread(
    router: respx.MockRouter, comment_id: str, own_username: str, now: Callable[[], datetime]
) -> ReplyThread:
    """Mock both GET and POST on /{comment}/replies and return the controller."""
    fake = ReplyThread(comment_id, own_username, now)
    router.get(_path(comment_id, "replies")).mock(side_effect=fake._get)
    router.post(_path(comment_id, "replies")).mock(side_effect=fake._post)
    return fake


def stamp(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S+0000")


def comment_payload(
    comment_id: str,
    *,
    text: str | None = "Nice post",
    username: str | None = "fan_one",
    at: datetime,
    hidden: bool = False,
    replies: Sequence[dict[str, Any]] | None = None,
    more_replies: bool = False,
) -> dict[str, Any]:
    """One comment as the comments edge returns it, with the optional replies expansion."""
    body: dict[str, Any] = {
        "id": comment_id,
        "timestamp": stamp(at),
        "like_count": 0,
        "hidden": hidden,
    }
    if text is not None:
        body["text"] = text
    if username is not None:
        body["username"] = username
    if replies is not None or more_replies:
        paging: dict[str, Any] = {"cursors": {"after": "END"}}
        if more_replies:
            paging = {"cursors": {"after": "MORE"}, "next": "https://graph.example.invalid/next"}
        body["replies"] = {"data": list(replies or []), "paging": paging}
    return body


def comments_list(router: respx.MockRouter, media_id: str, items: Sequence[dict[str, Any]]) -> respx.Route:
    """GET /{media}/comments, newest first (the caller orders `items`)."""
    return router.get(_path(media_id, "comments")).respond(200, json={"data": list(items)})
