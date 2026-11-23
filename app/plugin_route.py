"""Serves the Lampa plugin with this server's addresses and token filled in."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Request, Response

from app.urls import lampac_base, server_url

router = APIRouter()

TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "plugin" / "plugin.js"
# Read once at startup: the template does not change while the service runs.
_TEMPLATE = TEMPLATE_PATH.read_text(encoding="utf-8")


def _literal(value: str) -> str:
    """A JS string literal that also cannot close a surrounding <script> element."""
    return json.dumps(value).replace("</", "<\\/")


def render(server: str, token: str, lampac: str) -> str:
    return (_TEMPLATE
            .replace('"__LND_SERVER__"', _literal(server))
            .replace('"__LND_TOKEN__"', _literal(token))
            .replace('"__LND_LAMPAC__"', _literal(lampac)))


@router.get("/plugin.js")
async def plugin_js(request: Request) -> Response:
    settings = request.app.state.settings
    body = render(server_url(settings, request), settings.api_token, lampac_base(settings, request))
    return Response(body, media_type="application/javascript; charset=utf-8",
                    headers={"Cache-Control": "no-cache"})
