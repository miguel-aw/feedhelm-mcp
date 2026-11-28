"""respx helpers for the publish flow: container create, status sequences, publish, read-back,
recent media and delete. Everything is fictional runtime data; no capture from a real account."""

from collections.abc import Callable, Sequence
from typing import Any

import httpx
import respx

from tests.fakes.graph_fixtures import error_body

IG = "1784000000"
VERSION = "v27.0"


def _path(*parts: str) -> str:
    return "/" + "/".join((VERSION, *parts))


def _sequence(responses: Sequence[httpx.Response | Exception]) -> Callable[[httpx.Request], httpx.Response]:
    """Answer in order; the last answer repeats (a status that stays FINISHED, for example)."""
    state = {"i": 0}

    def answer(request: httpx.Request) -> httpx.Response:
        item = responses[min(state["i"], len(responses) - 1)]
        state["i"] += 1
        if isinstance(item, Exception):
            raise item
        return item

    return answer


def create_route(router: respx.MockRouter, ids: Sequence[str] = ("17910000001",)) -> respx.Route:
    """POST /{ig}/media answering each id in order."""
    route = router.post(_path(IG, "media"))
    route.mock(side_effect=_sequence([httpx.Response(200, json={"id": i}) for i in ids]))
    return route


def status_route(
    router: respx.MockRouter, container_id: str, statuses: Sequence[tuple[str, str | None]]
) -> respx.Route:
    """GET /{container} answering (status_code, status text) in order; last repeats."""
    bodies = [
        httpx.Response(
            200,
            json={"id": container_id, "status_code": code, **({"status": text} if text else {})},
        )
        for code, text in statuses
    ]
    route = router.get(_path(container_id))
    route.mock(side_effect=_sequence(bodies))
    return route


def publish_route(
    router: respx.MockRouter, media_id: str = "17920000001", config_issue: str | None = None
) -> respx.Route:
    body: dict[str, Any] = {"id": media_id}
    if config_issue is not None:
        body["config_issue"] = config_issue
    return router.post(_path(IG, "media_publish")).respond(200, json=body)


def publish_fails(
    router: respx.MockRouter, status: int, code: int | None, subcode: int | None = None
) -> respx.Route:
    return router.post(_path(IG, "media_publish")).respond(status, json=error_body(code, subcode))


def publish_times_out(router: respx.MockRouter) -> respx.Route:
    return router.post(_path(IG, "media_publish")).mock(side_effect=httpx.ReadTimeout("slow"))


def readback_route(router: respx.MockRouter, media_id: str, **overrides: object) -> respx.Route:
    body: dict[str, object] = {
        "id": media_id,
        "permalink": "https://www.instagram.com/p/EXAMPLE1/",
        "timestamp": "2026-11-20T12:00:30+0000",
        "is_ai_generated": True,
        "caption": "A short example caption",
        "media_product_type": "FEED",
    }
    for key, value in overrides.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return router.get(_path(media_id)).respond(200, json=body)


def recent_media_route(router: respx.MockRouter, items: Sequence[dict[str, object]]) -> respx.Route:
    return router.get(_path(IG, "media")).respond(200, json={"data": list(items)})


def quota_route(router: respx.MockRouter, usage: int = 1, total: int = 50) -> respx.Route:
    return router.get(_path(IG, "content_publishing_limit")).respond(
        200,
        json={"data": [{"config": {"quota_total": total, "quota_duration": 86400}, "quota_usage": usage}]},
    )


def account_route(router: respx.MockRouter, account_id: str = IG) -> respx.Route:
    """GET /{ig}: the per-tick account read of the runner."""
    return router.get(_path(account_id)).respond(
        200, json={"id": account_id, "username": "example_account", "media_count": 3}
    )


def delete_route(router: respx.MockRouter, media_id: str) -> respx.Route:
    return router.delete(_path(media_id)).respond(200, json={"success": True})
