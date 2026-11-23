"""Protection against requests to internal addresses (SSRF) and a redirect-aware preflight."""

import asyncio
import ipaddress
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from app.messages import TEXTS

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str], Awaitable[list[str]]]

RESOLVE_TIMEOUT_SECONDS = 10
CREDENTIAL_HEADERS = frozenset({"authorization", "cookie"})
EXPIRED_STATUSES = frozenset({403, 404, 410})
MSG_HOST_NOT_FOUND = TEXTS["host_not_found"]
MSG_BAD_LINK = TEXTS["bad_link"]
MSG_ONLY_HTTP = TEXTS["only_http"]
MSG_LOCAL_NETWORK = TEXTS["local_network"]
MSG_TOO_MANY_REDIRECTS = TEXTS["too_many_redirects"]


class UrlRejected(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class HostLookupFailed(UrlRejected):
    """The host name could not be resolved right now (DNS down, network not up yet).

    Unlike other rejections this may pass on its own, so callers can retry it later.
    """

    def __init__(self) -> None:
        super().__init__(MSG_HOST_NOT_FOUND)


class LinkExpired(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"link expired (HTTP {status})")
        self.status = status


def is_forbidden_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    # Anything that is not globally routable (private, loopback, link-local,
    # reserved, unspecified, CGNAT 100.64.0.0/10, documentation ranges) is forbidden.
    return ip.is_multicast or not ip.is_global


def _parse_ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _is_localhost(host: str) -> bool:
    host = host.lower().rstrip(".")
    return host == "localhost" or host.endswith(".localhost")


def check_url_syntax(url: str, *, allow_private: bool = False) -> None:
    """Cheap check without DNS: scheme, non-empty host, literal private IPs and localhost.

    `allow_private` skips only the local-network part; tests use it to reach loopback servers.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise UrlRejected(MSG_BAD_LINK) from None
    if parts.scheme not in ("http", "https"):
        raise UrlRejected(MSG_ONLY_HTTP)
    if not host:
        raise UrlRejected(MSG_BAD_LINK)
    if allow_private:
        return
    ip = _parse_ip(host)
    if _is_localhost(host) or (ip is not None and is_forbidden_ip(ip)):
        raise UrlRejected(MSG_LOCAL_NETWORK)


async def default_resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    return list(dict.fromkeys(info[4][0] for info in infos))


async def check_host(host: str, resolver: Resolver = default_resolver) -> None:
    """Reject the host if any address it resolves to is forbidden."""
    literal = _parse_ip(host)
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            addresses = await asyncio.wait_for(resolver(host), RESOLVE_TIMEOUT_SECONDS)
        except UnicodeError:
            # A malformed name will never resolve: reject it for good.
            raise UrlRejected(MSG_HOST_NOT_FOUND) from None
        except (OSError, TimeoutError):
            raise HostLookupFailed() from None
        if not addresses:
            raise HostLookupFailed()
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
        except ValueError:
            raise UrlRejected(MSG_HOST_NOT_FOUND) from None
        if is_forbidden_ip(ip):
            raise UrlRejected(MSG_LOCAL_NETWORK)


@dataclass
class Preflight:
    final_url: str
    status: int
    content_type: str | None
    content_length: int | None


def _parse_int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _total_size(response: httpx.Response) -> int | None:
    content_range = response.headers.get("Content-Range")
    if content_range is not None:
        # "bytes 0-0/12345": the total is after the slash ("*" means unknown).
        return _parse_int(content_range.rpartition("/")[2].strip())
    return _parse_int(response.headers.get("Content-Length"))


def _origin(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    default = {"http": 80, "https": 443}.get(parts.scheme)
    return parts.scheme, (parts.hostname or "").lower(), parts.port or default


async def preflight(
    url: str,
    headers: dict[str, str],
    *,
    client: httpx.AsyncClient,
    allow_private: bool,
    resolver: Resolver = default_resolver,
    max_redirects: int = 5,
) -> Preflight:
    """Probe the URL with a one-byte ranged GET, validating every redirect hop."""
    request_headers = {k: v for k, v in headers.items() if k.lower() != "range"}
    request_headers["Range"] = "bytes=0-0"
    current = url
    for _ in range(max_redirects + 1):
        check_url_syntax(current, allow_private=allow_private)
        if not allow_private:
            try:
                host = urlsplit(current).hostname or ""
            except ValueError:
                raise UrlRejected(MSG_BAD_LINK) from None
            await check_host(host, resolver)
        request = client.build_request("GET", current, headers=request_headers)
        try:
            response = await client.send(request, stream=True, follow_redirects=False)
        except httpx.RemoteProtocolError as exc:
            # httpx itself refuses a Location it cannot parse, before we see the response.
            if "location header" in str(exc).lower():
                raise UrlRejected(MSG_BAD_LINK) from None
            raise
        try:
            status = response.status_code
            if 300 <= status < 400 and "Location" in response.headers:
                try:
                    target = urljoin(current, response.headers["Location"])
                    cross_origin = _origin(target) != _origin(current)
                except ValueError:
                    raise UrlRejected(MSG_BAD_LINK) from None
                if cross_origin:
                    # Never leak credentials to a different origin.
                    request_headers = {k: v for k, v in request_headers.items()
                                       if k.lower() not in CREDENTIAL_HEADERS}
                current = target
                continue
            if status in EXPIRED_STATUSES:
                raise LinkExpired(status)
            return Preflight(
                final_url=current,
                status=status,
                content_type=response.headers.get("Content-Type"),
                content_length=_total_size(response),
            )
        finally:
            await response.aclose()
    raise UrlRejected(MSG_TOO_MANY_REDIRECTS)
