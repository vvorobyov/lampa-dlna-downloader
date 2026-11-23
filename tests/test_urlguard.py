import asyncio
import ipaddress

import httpx
import pytest

from app.urlguard import (
    HostLookupFailed,
    LinkExpired,
    UrlRejected,
    check_host,
    check_url_syntax,
    default_resolver,
    is_forbidden_ip,
    preflight,
)


async def public_resolver(host: str) -> list[str]:
    return ["93.184.216.34"]


def test_syntax_rejects_schemes_and_literal_private():
    for bad in ["ftp://x/a", "file:///etc/passwd", "http://127.0.0.1/a", "http://[::1]/a",
                "http://192.168.1.5/a", "http://169.254.169.254/latest",
                "http://localhost:8787/api", "http:///nohost"]:
        with pytest.raises(UrlRejected):
            check_url_syntax(bad)
    check_url_syntax("https://cdn.example/a.m3u8")


def test_syntax_messages_are_russian():
    with pytest.raises(UrlRejected) as e:
        check_url_syntax("ftp://x/a")
    assert e.value.message == "Поддерживаются только ссылки http и https"
    with pytest.raises(UrlRejected) as e:
        check_url_syntax("http://10.0.0.1/a")
    assert e.value.message == "Ссылка ведёт в локальную сеть, такие не скачиваются"


def test_forbidden_ip_mapped():
    assert is_forbidden_ip(ipaddress.ip_address("::ffff:10.0.0.1"))
    assert not is_forbidden_ip(ipaddress.ip_address("8.8.8.8"))
    assert not is_forbidden_ip(ipaddress.ip_address("::ffff:8.8.8.8"))


async def test_check_host_any_private_address_rejects():
    async def resolver(host):
        return ["93.184.216.34", "10.0.0.7"]

    with pytest.raises(UrlRejected):
        await check_host("mixed.example", resolver)


async def test_check_host_public_ok_and_literal_skips_dns():
    await check_host("cdn.example", public_resolver)

    async def boom(host):
        raise AssertionError("DNS must not be used for literal IP")

    await check_host("8.8.8.8", boom)
    with pytest.raises(UrlRejected):
        await check_host("10.1.1.1", boom)


async def test_check_host_dns_failure():
    async def resolver(host):
        raise OSError("nxdomain")

    with pytest.raises(HostLookupFailed) as e:
        await check_host("nope.example", resolver)
    assert e.value.message == "Не удалось найти сервер по ссылке"
    assert isinstance(e.value, UrlRejected)


async def test_check_host_literal_public_ip_without_resolver():
    await check_host("93.184.216.34")


async def test_preflight_rejects_redirect_to_private():
    def handler(request):
        return httpx.Response(302, headers={"Location": "http://10.0.0.1/x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UrlRejected):
            await preflight("https://a.example/v", {}, client=client,
                            allow_private=False, resolver=public_resolver)


async def test_preflight_rejects_redirect_to_host_resolving_private():
    async def resolver(host):
        return ["93.184.216.34"] if host == "a.example" else ["192.168.0.9"]

    def handler(request):
        return httpx.Response(302, headers={"Location": "http://evil.example/x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UrlRejected):
            await preflight("https://a.example/v", {}, client=client,
                            allow_private=False, resolver=resolver)


async def test_preflight_follows_redirect_and_sends_range():
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers.get("range"), request.headers.get("x-h")))
        if request.url.path == "/v":
            return httpx.Response(301, headers={"Location": "/real.mp4"})
        return httpx.Response(200, headers={"Content-Type": "video/mp4", "Content-Length": "123"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await preflight("https://a.example/v", {"X-H": "1"}, client=client,
                                 allow_private=False, resolver=public_resolver)
    assert result.final_url == "https://a.example/real.mp4"
    assert result.status == 200
    assert result.content_type == "video/mp4"
    assert result.content_length == 123
    assert seen == [("https://a.example/v", "bytes=0-0", "1"),
                    ("https://a.example/real.mp4", "bytes=0-0", "1")]


async def test_preflight_too_many_redirects():
    def handler(request):
        return httpx.Response(302, headers={"Location": "/loop"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UrlRejected) as e:
            await preflight("https://a.example/v", {}, client=client, allow_private=False,
                            resolver=public_resolver, max_redirects=3)
    assert e.value.message == "Слишком много перенаправлений"


@pytest.mark.parametrize("status", [403, 404, 410])
async def test_preflight_expired_raises_link_expired(status):
    def handler(request):
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(LinkExpired) as e:
            await preflight("https://a.example/v", {}, client=client,
                            allow_private=False, resolver=public_resolver)
    assert e.value.status == status


async def test_preflight_server_error_returned_not_raised():
    def handler(request):
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await preflight("https://a.example/v", {}, client=client,
                                 allow_private=False, resolver=public_resolver)
    assert result.status == 500


async def test_preflight_reads_total_from_content_range():
    def handler(request):
        return httpx.Response(206, headers={"Content-Range": "bytes 0-0/7580000000",
                                            "Content-Length": "1"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await preflight("https://a.example/v", {}, client=client,
                                 allow_private=False, resolver=public_resolver)
    assert result.status == 206
    assert result.content_length == 7580000000


async def test_preflight_allow_private_skips_host_checks_but_not_scheme():
    def handler(request):
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await preflight("http://10.0.0.5/v", {}, client=client, allow_private=True)
        assert result.content_length is None
        assert result.content_type is None
        with pytest.raises(UrlRejected):
            await preflight("ftp://10.0.0.5/v", {}, client=client, allow_private=True)


def test_forbidden_ip_not_globally_routable():
    assert is_forbidden_ip(ipaddress.ip_address("100.64.0.1"))
    assert not is_forbidden_ip(ipaddress.ip_address("8.8.8.8"))
    assert not is_forbidden_ip(ipaddress.ip_address("2606:4700::1111"))


def test_syntax_rejects_non_global_ipv6_literal():
    with pytest.raises(UrlRejected):
        check_url_syntax("http://[2001:db8::1]/a")


async def test_check_host_empty_answer_rejected():
    async def resolver(host):
        return []

    with pytest.raises(HostLookupFailed):
        await check_host("empty.example", resolver)


async def test_check_host_timeout_is_lookup_failure(monkeypatch):
    monkeypatch.setattr("app.urlguard.RESOLVE_TIMEOUT_SECONDS", 0.01)

    async def resolver(host):
        await asyncio.sleep(1)
        return ["93.184.216.34"]

    with pytest.raises(HostLookupFailed):
        await check_host("slow.example", resolver)


async def test_check_host_malformed_name_is_permanent_rejection():
    with pytest.raises(UrlRejected) as e:
        await check_host("a..b")
    assert not isinstance(e.value, HostLookupFailed)
    assert e.value.message == "Не удалось найти сервер по ссылке"


@pytest.mark.parametrize("host", ["a..b", "a" * 64 + ".example"])
async def test_check_host_invalid_idna_rejected(host):
    with pytest.raises(UrlRejected) as e:
        await check_host(host)
    assert e.value.message == "Не удалось найти сервер по ссылке"


@pytest.mark.parametrize("host", ["a..b", "a" * 64 + ".example"])
async def test_preflight_redirect_to_invalid_host_rejected(host):
    async def resolver(h):
        if h == "a.example":
            return ["93.184.216.34"]
        return await default_resolver(h)

    def handler(request):
        return httpx.Response(302, headers={"Location": f"http://{host}/x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UrlRejected):
            await preflight("https://a.example/v", {}, client=client,
                            allow_private=False, resolver=resolver)


async def test_check_host_resolver_timeout(monkeypatch):
    import app.urlguard as ug

    monkeypatch.setattr(ug, "RESOLVE_TIMEOUT_SECONDS", 0.01)

    async def resolver(host):
        await asyncio.sleep(1)
        return ["93.184.216.34"]

    with pytest.raises(UrlRejected):
        await check_host("slow.example", resolver)


async def test_preflight_drops_credentials_on_cross_origin_redirect_only():
    seen = []

    def handler(request):
        seen.append((request.url.host, request.url.path, request.headers.get("authorization"),
                     request.headers.get("cookie"), request.headers.get("x-keep")))
        if request.url.path == "/v":
            return httpx.Response(302, headers={"Location": "/same"})
        if request.url.path == "/same":
            return httpx.Response(302, headers={"Location": "https://b.example/other"})
        if request.url.path == "/other":
            return httpx.Response(302, headers={"Location": "https://a.example/back"})
        return httpx.Response(200)

    headers = {"authorization": "Bearer t", "COOKIE": "s=1", "X-Keep": "k"}
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await preflight("https://a.example/v", headers, client=client,
                        allow_private=False, resolver=public_resolver)
    assert seen == [
        ("a.example", "/v", "Bearer t", "s=1", "k"),
        ("a.example", "/same", "Bearer t", "s=1", "k"),
        ("b.example", "/other", None, None, "k"),
        ("a.example", "/back", None, None, "k"),
    ]


async def test_preflight_overrides_caller_range_header():
    ranges = []

    def handler(request):
        ranges.append(request.headers.get_list("range"))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await preflight("https://a.example/v", {"range": "bytes=5-", "RANGE": "x"},
                        client=client, allow_private=False, resolver=public_resolver)
    assert ranges == [["bytes=0-0"]]


@pytest.mark.parametrize("location", ["http://[::1/x", "http://a.example:99999/"])
@pytest.mark.parametrize("allow_private", [False, True])
async def test_preflight_malformed_redirect_location_rejected(location, allow_private):
    def handler(request):
        return httpx.Response(302, headers={"Location": location})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UrlRejected) as e:
            await preflight("https://a.example/v", {}, client=client,
                            allow_private=allow_private, resolver=public_resolver)
    assert e.value.message == "Некорректная ссылка"


def test_syntax_allow_private_still_checks_scheme_and_host():
    check_url_syntax("http://127.0.0.1:8080/a", allow_private=True)
    check_url_syntax("http://localhost/a", allow_private=True)
    for bad, message in [("ftp://x/a", "Поддерживаются только ссылки http и https"),
                         ("http:///nohost", "Некорректная ссылка")]:
        with pytest.raises(UrlRejected) as e:
            check_url_syntax(bad, allow_private=True)
        assert e.value.message == message
