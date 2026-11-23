"""Public addresses of this service and of Lampac, derived from settings or the incoming request."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Request

from app.config import Settings

LAMPAC_PORT = 9118


def host_for_url(hostname: str) -> str:
    """Hostname as it appears in a URL: IPv6 literals need brackets."""
    return f"[{hostname}]" if ":" in hostname else hostname


def server_url(settings: Settings, request: Request) -> str:
    """Address the Lampa client uses to reach this service: PUBLIC_URL, else the request's own scheme and Host."""
    public_url = settings.public_url.rstrip("/")
    return public_url or f"{request.url.scheme}://{request.headers.get('host', request.url.netloc)}"


def lampac_base(settings: Settings, request: Request) -> str:
    """Lampac address: LAMPAC_URL, else Lampac's port on the PUBLIC_URL host, else on the request's host.

    Lampac runs on the same NAS, so the host Lampa reaches this service by also reaches Lampac.
    """
    configured = settings.lampac_url.rstrip("/")
    if configured:
        return configured
    hostname = urlsplit(settings.public_url).hostname if settings.public_url else None
    hostname = hostname or request.url.hostname or "localhost"
    return f"http://{host_for_url(hostname)}:{LAMPAC_PORT}"
