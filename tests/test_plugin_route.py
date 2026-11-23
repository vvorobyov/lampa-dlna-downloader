import dataclasses
from pathlib import Path

import httpx

from app.main import create_app


async def fetch(settings, **changes):
    app = create_app(dataclasses.replace(settings, **changes))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            return await c.get("/plugin.js", headers={"Host": "nas:8787"})


async def test_plugin_js_headers_and_substitution(settings):
    r = await fetch(settings, api_token="tok", lampac_url="http://lampac.lan:9118/")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/javascript; charset=utf-8"
    assert r.headers["cache-control"] == "no-cache"
    assert 'var SERVER = "http://nas:8787";' in r.text
    assert 'var TOKEN = "tok";' in r.text
    assert 'var LAMPAC = "http://lampac.lan:9118";' in r.text
    assert "__LND_" not in r.text
    assert "window.lnd_plugin_ready" in r.text


async def test_plugin_js_defaults_lampac_to_request_host(settings):
    r = await fetch(settings)
    assert 'var LAMPAC = "http://nas:9118";' in r.text
    assert 'var TOKEN = "";' in r.text


async def test_plugin_js_lampac_follows_public_url_host(settings):
    r = await fetch(settings, public_url="http://192.168.1.20:8787/")
    assert 'var SERVER = "http://192.168.1.20:8787";' in r.text
    assert 'var LAMPAC = "http://192.168.1.20:9118";' in r.text
    r = await fetch(settings, public_url="http://[fd00::5]:8787")
    assert 'var LAMPAC = "http://[fd00::5]:9118";' in r.text
    # An explicit LAMPAC_URL still wins.
    r = await fetch(settings, public_url="http://192.168.1.20:8787", lampac_url="http://lampac.lan:9118")
    assert 'var LAMPAC = "http://lampac.lan:9118";' in r.text


async def test_plugin_js_substitution_is_escaped(settings):
    r = await fetch(settings, api_token='a"b</script>')
    assert r.text.count("</") == 0
    assert 'var TOKEN = "a\\"b<\\/script>";' in r.text
    assert "__LND_" not in r.text


async def test_plugin_template_is_shipped_with_the_app():
    from app import plugin_route

    assert Path(plugin_route.TEMPLATE_PATH).is_file()
