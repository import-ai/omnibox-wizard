import base64

import httpx
import pytest

from omnibox_wizard.worker.functions.html_reader.html_reader import HTMLReaderV2
from omnibox_wizard.worker.functions.html_reader.processors.base import (
    HTMLReaderBaseProcessor,
)
from omnibox_wizard.worker.functions.html_reader.processors.x import XProcessor

SRC = "https://cdn.example/image.jpg?token=private"
PAGE = "https://user:password@site.example:8443/article?key=private#fragment"
ORIGIN = "https://site.example:8443/"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page,statuses,expected",
    [
        (PAGE, [200], True),
        (PAGE, [403, 200], True),
        (PAGE, [403, 403], False),
        (PAGE, [404], False),
        (None, [403], False),
        ("not a url", [403], False),
        ("file:///article", [403], False),
        ("https://example:bad", [403], False),
    ],
)
async def test_image_retry(monkeypatch, caplog, page, statuses, expected):
    calls = []

    def respond(request):
        calls.append(request.headers.get("referer"))
        return httpx.Response(
            statuses[len(calls) - 1],
            content=b"photo",
            headers={"Content-Type": "image/jpeg"},
        )

    monkeypatch.setattr(
        httpx, "AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(respond)
    )
    reader = object.__new__(HTMLReaderV2)
    images = await reader.get_images(
        f'<img src="{SRC}"><img src="https://cdn.example/unused">',
        f"![photo]({SRC})",
        page_url=page,
    )
    assert calls == [ORIGIN if page == PAGE else None, None][: len(statuses)]
    assert bool(images) is expected
    if expected:
        assert images[0].link == SRC
        assert base64.b64decode(images[0].data) == b"photo"
    else:
        assert "Image download failed" in caplog.text
    assert "private" not in caplog.text
    assert "password" not in caplog.text


@pytest.mark.asyncio
async def test_site_specific_fetch_signature():
    class CustomProcessor(HTMLReaderBaseProcessor):
        @classmethod
        async def fetch_img(cls, src):
            return "image/jpeg", "YQ=="

    images = await CustomProcessor.get_images([(SRC, "photo")])
    assert images[0].link == SRC


@pytest.mark.asyncio
async def test_https_downgrade_skips_referer_and_retry(monkeypatch):
    calls = []

    def respond(request):
        calls.append(request.headers.get("referer"))
        return httpx.Response(403)

    monkeypatch.setattr(
        httpx, "AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(respond)
    )
    assert (
        await HTMLReaderBaseProcessor.fetch_img("http://cdn.example/image.jpg", PAGE)
        is None
    )
    assert calls == [None]


@pytest.mark.asyncio
@pytest.mark.parametrize("mime", ["image/png", "text/plain"])
async def test_invalid_idna_does_not_abort_batch(monkeypatch, mime):
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    calls = []

    def respond(request):
        calls.append(request.url.raw_host)
        return httpx.Response(200, content=png, headers={"Content-Type": mime})

    monkeypatch.setattr(
        httpx, "AsyncHTTPTransport", lambda **kwargs: httpx.MockTransport(respond)
    )
    bad = "https://xn--a.example/photo"
    images = await HTMLReaderBaseProcessor.get_images(
        [(bad, "broken"), (SRC, "valid")], page_url=PAGE
    )
    assert [image.link for image in images] == [SRC]
    assert base64.b64decode(images[0].data) == png
    assert calls == [b"cdn.example"]


@pytest.mark.asyncio
async def test_only_x_images_use_scrape_proxy_without_referer(monkeypatch):
    proxy = "http://proxy.example:8080"
    src = "https://pbs.twimg.com/media/photo.jpg?name=orig"
    calls = []

    def transport(**kwargs):
        def respond(request):
            calls.append((kwargs.get("proxy"), request.headers.get("referer")))
            return httpx.Response(200, content=b"photo")

        return httpx.MockTransport(respond)

    monkeypatch.setattr(httpx, "AsyncHTTPTransport", transport)
    monkeypatch.delenv("OB_SCRAPE_PROXY", raising=False)
    await XProcessor.fetch_img(src)
    monkeypatch.setenv("OB_SCRAPE_PROXY", proxy)
    await XProcessor.fetch_img(src)
    await XProcessor.fetch_img("https://pbs.twimg.com.example/photo.jpg")
    await HTMLReaderBaseProcessor.fetch_img(src)
    assert calls == [(None, None), (proxy, None), (None, None), (None, None)]
