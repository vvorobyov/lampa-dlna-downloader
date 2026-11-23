"""CORS for the Lampa web app, including Chrome's Private Network Access preflights.

Lampa runs on a public origin and calls this service on the home network, so browsers
send a preflight asking whether a public page may reach a private address.
"""

from __future__ import annotations

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.messages import TEXTS, error_body

ALLOW_METHODS = "GET, POST, DELETE, OPTIONS"
ALLOW_HEADERS = "Content-Type, X-Api-Token"
MAX_AGE = "600"
MSG_INTERNAL = TEXTS["internal_service"]


class CorsPnaMiddleware:
    """Answers preflights itself and adds CORS headers to every other response, errors included."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_headers = Headers(scope=scope)
        private_network = "access-control-request-private-network" in request_headers

        if scope["method"] == "OPTIONS" and "access-control-request-method" in request_headers:
            headers = [
                (b"access-control-allow-origin", b"*"),
                (b"access-control-allow-methods", ALLOW_METHODS.encode()),
                (b"access-control-allow-headers", ALLOW_HEADERS.encode()),
                (b"access-control-max-age", MAX_AGE.encode()),
                (b"content-length", b"0"),
            ]
            if private_network:
                headers.append((b"access-control-allow-private-network", b"true"))
            await send({"type": "http.response.start", "status": 204, "headers": headers})
            await send({"type": "http.response.body", "body": b""})
            return

        started = False

        async def send_with_cors(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["Access-Control-Allow-Origin"] = "*"
                if private_network:
                    headers["Access-Control-Allow-Private-Network"] = "true"
            await send(message)

        try:
            await self.app(scope, receive, send_with_cors)
        except Exception:
            # Starlette renders a crash outside this middleware, without CORS headers, so the
            # browser would hide even the status from Lampa. Answer here, then let it be logged.
            if not started:
                await JSONResponse(error_body(MSG_INTERNAL), status_code=500)(scope, receive, send_with_cors)
            raise
