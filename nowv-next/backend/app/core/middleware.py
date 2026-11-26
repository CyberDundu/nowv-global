import re

class RequestSizeLimitMiddleware:

    def __init__(
        self,
        app,
        max_body_size: int = 64 * 1024,
        route_limits: tuple[tuple[str, str, int], ...] = (),
    ):
        self.app = app
        self.max_body_size = max_body_size
        self.route_limits = tuple(
            (method.upper(), re.compile(pattern), limit)
            for method, pattern, limit in route_limits
        )

    def body_limit(self, scope) -> int:
        method = scope.get("method", "").upper()
        path = scope.get("path", "")
        for route_method, pattern, limit in self.route_limits:
            if method == route_method and pattern.fullmatch(path):
                return limit
        return self.max_body_size

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        max_body_size = self.body_limit(scope)
        headers = dict(scope.get("headers", []))
        content_length = headers.get(b"content-length")

        if content_length:
            try:
                if int(content_length) > max_body_size:
                    await self.reject(send)
                    return
            except ValueError:
                pass

        body = bytearray()

        while True:
            message = await receive()

            if message["type"] == "http.disconnect":
                return

            if message["type"] != "http.request":
                continue

            body.extend(message.get("body", b""))

            if len(body) > max_body_size:
                await self.reject(send)
                return

            if not message.get("more_body", False):
                break

        sent = False

        async def replay_receive():
            nonlocal sent
            if not sent:
                sent = True
                return {
                    "type": "http.request",
                    "body": bytes(body),
                    "more_body": False,
                }
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    async def reject(send):
        body = b'{"detail":"Request body too large."}'
        await send({
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        })
        await send({
            "type": "http.response.body",
            "body": body,
        })
