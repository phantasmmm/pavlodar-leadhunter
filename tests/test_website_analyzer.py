import asyncio

import httpx

from services.website_analyzer import WebsiteAnalyzer


def test_analyze_modern_responsive_site():
    html = """
    <!doctype html>
    <html lang="ru">
      <head>
        <title>Стоматология Павлодар</title>
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>@media (max-width: 768px) { body { font-size: 14px; } }</style>
      </head>
      <body>
        <header>
          <nav>
            <a href="#services">Услуги</a>
            <a href="#about">О клинике</a>
            <a href="#prices">Цены</a>
            <a href="#contacts">Контакты</a>
          </nav>
        </header>
        <main>
          <h1>Современная стоматология в Павлодаре</h1>
          <p>Телефон: +7 (7182) 65-43-21, почта info@dental-pvl.kz</p>
        </main>
        <footer><a href="tel:+77182654321">Позвонить</a></footer>
      </body>
    </html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html, headers={"content-type": "text/html; charset=utf-8"})

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            analyzer = WebsiteAnalyzer(use_lighthouse=False, client=client)
            return await analyzer.analyze("https://dental-pvl.kz")

    res = asyncio.run(_run())
    assert res.is_reachable is True
    assert res.uses_https is True
    assert res.has_viewport_meta is True
    assert res.mobile_friendly is True
    assert res.has_main_sections is True
    assert "Услуги / Каталог" in res.detected_sections
    assert "Контакты" in res.detected_sections
    assert res.has_contacts is True
    assert len(res.detected_contacts["phones"]) >= 1
    assert "info@dental-pvl.kz" in res.detected_contacts["emails"]
    assert res.navigation_score is not None and res.navigation_score >= 80


def test_analyze_outdated_http_site_without_contacts_or_viewport():
    html = """
    <html>
      <head><title>Мастерская</title></head>
      <body>
        <table><tr><td>Добро пожаловать</td></tr></table>
      </body>
    </html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            analyzer = WebsiteAnalyzer(use_lighthouse=False, client=client)
            return await analyzer.analyze("http://old-workshop.kz")

    res = asyncio.run(_run())
    assert res.is_reachable is True
    assert res.uses_https is False
    assert res.has_viewport_meta is False
    assert res.mobile_friendly is False
    assert res.has_contacts is False
    assert res.has_main_sections is False
    assert res.navigation_score is not None and res.navigation_score < 40


def test_analyze_unreachable_500_site():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="Service Unavailable")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            analyzer = WebsiteAnalyzer(use_lighthouse=False, client=client)
            return await analyzer.analyze("https://down-site.kz")

    res = asyncio.run(_run())
    assert res.is_reachable is False
    assert res.http_status == 503
    assert "503" in (res.error_message or "")


def test_analyze_social_link_detection():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><head><title>Instagram</title></head><body></body></html>")

    async def _run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            analyzer = WebsiteAnalyzer(use_lighthouse=False, client=client)
            return await analyzer.analyze("https://www.instagram.com/pvl_coffee")

    res = asyncio.run(_run())
    assert res.is_social_or_directory_only is True


def test_analyze_malformed_url_does_not_crash():
    async def _run():
        analyzer = WebsiteAnalyzer(use_lighthouse=False)
        r1 = await analyzer.analyze("http://bad url with spaces")
        r2 = await analyzer.analyze("http://example.kz:99999")
        return r1, r2

    r1, r2 = asyncio.run(_run())
    assert r1.is_reachable is False
    assert r2.is_reachable is False

