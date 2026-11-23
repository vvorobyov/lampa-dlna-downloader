import dataclasses

import httpx

from app.main import create_app

PREFLIGHT = {"Origin": "https://lampa.mx", "Access-Control-Request-Method": "POST"}


async def test_preflight_with_pna(client):
    r = await client.options("/api/downloads", headers={**PREFLIGHT, "Access-Control-Request-Private-Network": "true"})
    assert r.status_code == 204 and r.headers["access-control-allow-private-network"] == "true"
    assert r.headers["access-control-allow-origin"] == "*" and "X-Api-Token" in r.headers["access-control-allow-headers"]
    assert r.headers["access-control-allow-methods"] == "GET, POST, DELETE, OPTIONS"
    assert r.headers["access-control-allow-headers"] == "Content-Type, X-Api-Token"
    assert r.headers["access-control-max-age"] == "600"


async def test_preflight_without_pna_has_no_pna_header(client):
    r = await client.options("/api/downloads/anything", headers=PREFLIGHT)
    assert r.status_code == 204
    assert "access-control-allow-private-network" not in r.headers
    assert r.headers["access-control-allow-origin"] == "*"


async def test_every_response_gets_allow_origin(client):
    for r in (
        await client.get("/health"),
        await client.get("/api/downloads"),
        await client.get("/api/downloads/missing"),
        await client.get("/no-such-route"),
        await client.post("/api/downloads", json={"title": "x"}),
    ):
        assert r.headers["access-control-allow-origin"] == "*", r.request.url


async def test_unauthorized_response_gets_allow_origin(settings):
    app = create_app(dataclasses.replace(settings, api_token="secret"))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            r = await c.get("/api/downloads")
            assert r.status_code == 401
            assert r.headers["access-control-allow-origin"] == "*"
            r = await c.options("/api/downloads", headers=PREFLIGHT)
            assert r.status_code == 204


async def test_unexpected_error_still_gets_cors_headers(settings):
    app = create_app(settings)

    @app.get("/boom")
    async def boom():
        raise RuntimeError("boom")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        r = await c.get("/boom", headers={"Access-Control-Request-Private-Network": "true"})
    assert r.status_code == 500
    assert r.json()["detail"] == "Внутренняя ошибка сервиса"
    assert r.headers["access-control-allow-origin"] == "*"
    assert r.headers["access-control-allow-private-network"] == "true"
