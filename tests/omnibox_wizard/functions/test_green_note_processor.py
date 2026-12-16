from unittest.mock import AsyncMock, Mock

import pytest
from opentelemetry import trace

from omnibox_wizard.worker.functions.html_reader.processors.green_note import (
    GreenNoteProcessor,
)

URL = "https://mp.weixin.qq.com/s/example"
CDN = "https://mmbiz.qpic.cn/example/"


def page(count, loaded, data):
    slides = [
        '<div class="swiper_item_img"><img id="img_item_placeholder" src="skip"></div>'
    ]
    for i in range(count):
        img = f'<img src="{CDN}{i}?dom">' if i < loaded else "<img>" if i < 6 else ""
        slides.append(f'<div class="swiper_item_img">{img}</div>')
    return (
        '<div id="js_image_content"><h1>Title</h1></div><p id="js_image_desc">Text</p>'
        + "".join(slides)
        + "<script>window.cgiDataNew = {"
        + data
        + "};</script>"
    )


@pytest.fixture
def capture(monkeypatch):
    span = Mock()
    monkeypatch.setattr(trace, "get_current_span", lambda: span)
    monkeypatch.setattr(
        GreenNoteProcessor, "fetch_img", AsyncMock(return_value=("image/jpeg", "YQ=="))
    )
    return span


@pytest.mark.asyncio
@pytest.mark.parametrize("count,loaded", [(13, 4), (13, 6), (1, 0)])
async def test_gallery(count, loaded, capture):
    items = "".join(
        r"{cdn_url: '"
        + CDN
        + str(i)
        + r"?a=1&amp;b=2', width: '1' * 1, poi_info: [{cdn_url:'other', text:'it\'s ]}'}],},"
        for i in range(count)
    )
    result = await GreenNoteProcessor(config=Mock()).convert(
        page(count, loaded, "picture_page_info_list: [" + items + "]"), URL
    )
    assert [img.link for img in result.images] == [
        f"{CDN}{i}?a=1&b=2" for i in range(count)
    ]
    assert result.title == "Title" and "Text" in result.markdown
    capture.set_attribute.assert_any_call("green_note.image_source", "structured")
    capture.set_attribute.assert_any_call("green_note.dom_image_count", loaded)
    capture.set_attribute.assert_any_call("green_note.result_image_count", count)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        "",
        "picture_page_info_list: []",
        "picture_page_info_list: [{cdn_url:'https://mmbiz.qpic.cn/1'}]",
        "picture_page_info_list: [{cdn_url:'https://mmbiz.qpic.cn/1'},{}]",
        "picture_page_info_list: [{cdn_url:'https://mmbiz.qpic.cn/1'}, {cdn_url:'javascript:bad'}]",
        "picture_page_info_list: [{cdn_url:'https://mmbiz.qpic.cn/1'}, {cdn_url:'https://mmbiz.qpic.cn/2'}",
    ],
)
async def test_dom_fallback(data, capture):
    result = await GreenNoteProcessor(config=Mock()).convert(page(2, 2, data), URL)
    assert [img.link for img in result.images] == [f"{CDN}{i}?dom" for i in range(2)]
    capture.set_attribute.assert_any_call("green_note.image_source", "dom")


def test_normal_article_not_matched():
    assert not GreenNoteProcessor(config=Mock()).hit(
        '<div id="js_content">Article</div>', URL
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "separator",
    [r"\x26", r"\x26amp;", r"\x26amp;amp;", r"\u0026amp;amp;", "&amp;amp;", "&"],
)
async def test_escaped_query_separator_does_not_discard_gallery(separator, capture):
    data = (
        "picture_page_info_list: ["
        f"{{cdn_url:'{CDN}1'}},"
        f"{{cdn_url:'{CDN}2?from=appmsg{separator}tp=webp{separator}wx_lazy=1'}}]"
    )
    result = await GreenNoteProcessor(config=Mock()).convert(page(2, 1, data), URL)
    assert [img.link for img in result.images] == [
        f"{CDN}1",
        f"{CDN}2?from=appmsg&tp=webp&wx_lazy=1",
    ]
    capture.set_attribute.assert_any_call("green_note.image_source", "structured")


@pytest.mark.asyncio
async def test_gallery_preserves_query_names_that_look_like_html_entities(capture):
    src = f"{CDN}1?a=1&copy=2&notices=3&reg=4&amp;amp;tp=webp"
    data = f"picture_page_info_list: [{{cdn_url:'{src}'}}]"
    result = await GreenNoteProcessor(config=Mock()).convert(page(1, 0, data), URL)
    assert result.images[0].link == f"{CDN}1?a=1&copy=2&notices=3&reg=4&tp=webp"
