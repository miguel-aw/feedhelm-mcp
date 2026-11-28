"""A fake rupload host: reads the body chunk by chunk (MockTransport would buffer it)."""

import httpx


class Recorder(httpx.AsyncBaseTransport):
    """A transport that reads the request body chunk by chunk (MockTransport would buffer it)."""

    def __init__(self, status: int = 200, body: dict[str, object] | None = None) -> None:
        self.status = status
        self.body = {"success": True, "message": "Upload successful."} if body is None else body
        self.requests: list[httpx.Request] = []
        self.sizes: list[int] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        async for chunk in request.stream:  # type: ignore[union-attr]
            self.sizes.append(len(chunk))
        return httpx.Response(self.status, json=self.body, request=request)
