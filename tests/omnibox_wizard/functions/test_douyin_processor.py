import json
from unittest.mock import AsyncMock
from urllib.parse import quote

import pytest

from omnibox_wizard.worker.functions.html_reader.processors.douyin import (
    DouyinProcessor,
)

URL = "https://www.douyin.com/jingxuan?modal_id=123"


def cdn(i):
    return f"https://p1.douyinpic.com/post/{i}~large?sig=abc"


def shown(i):
    return f"https://p2.douyinpic.com/post/{i}~small?sig=def"


def page(groups, panel, *, active="123", nested=False):
    detail = {"awemeId": "123", "itemTitle": "Title", "desc": "Structured"}
    items = [{"urlList": group} for group in groups]
    if nested:
        detail["video"] = {"images": items}
    else:
        detail["images"] = items
    state = quote(json.dumps({"app": {"videoDetail": detail}}))
    feed = (
        f'<div data-e2e="feed-active-video" class="video_{active}"></div>'
        if active
        else ""
    )
    images = "".join(f'<img src="{src}">' for src in panel)
    return (
        f'<script id="RENDER_DATA">{state}</script>{feed}'
        '<div data-e2e="video-desc">On screen</div>'
        + (f'<div class="focusPanel">{images}</div>' if panel else "")
    )


@pytest.fixture
def processor(monkeypatch):
    fetch = AsyncMock(return_value=("image/jpeg", "AA=="))
    monkeypatch.setattr(DouyinProcessor, "fetch_img", fetch)
    return DouyinProcessor(config=None)


async def test_fill_visible_subset_in_source_order(processor):
    visible = {3, 7, 16, 21, 60, 81, 85}
    panel = [shown(i) for i in sorted(visible)] + [shown(3)]
    html = page([[cdn(i)] for i in range(1, 100)], panel)
    result = await processor.convert(html, URL)
    expected = [shown(i) if i in visible else cdn(i) for i in range(1, 100)]
    assert [img.link for img in result.images] == expected
    assert [img.name for img in result.images] == [str(i) for i in range(1, 100)]
    assert result.markdown.split("\n\n") == ["Structured"] + [
        f"![{i}]({link})" for i, link in enumerate(expected, 1)
    ]
    assert processor.fetch_img.await_count == 99


@pytest.mark.parametrize(
    "active,url,panel",
    [
        ("456", URL, [1]),
        ("123", "https://www.douyin.com/note/456", [1]),
        ("123", URL + "&modal_id=456", [1]),
        (None, "https://www.douyin.com/", [1]),
        ("123", URL, [2, 1]),
        ("123", URL, [1, 4]),
        ("123", URL, [3, 2, 1]),
    ],
)
async def test_keep_panel_when_not_safe_to_expand(processor, active, url, panel):
    links = [shown(i) for i in panel]
    html = page([[cdn(1)], [cdn(2)], [cdn(3)]], links, active=active)
    result = await processor.convert(html, url)
    assert [img.link for img in result.images] == links
    if active == "456":
        assert result.title is None
        assert result.markdown.startswith("On screen")


@pytest.mark.parametrize(
    "invalid",
    [
        [cdn(1)],
        [],
        None,
        "bad",
        ["https://p.douyinpic.com.example.org/a"],
        ["http://p.douyinpic.com/a"],
        ["https://[broken/image"],
    ],
)
async def test_no_expansion_on_invalid_or_ambiguous_images(processor, invalid):
    html = page([[cdn(1)], invalid, [cdn(3)]], [shown(1)])
    result = await processor.convert(html, URL)
    assert [img.link for img in result.images] == [shown(1)]


async def test_nested_images_and_alternate_cdn_after_panel_failure(processor):
    processor.fetch_img.side_effect = lambda src: (
        None if src == shown(2) else ("image/jpeg", "AA==")
    )
    html = page([[cdn(1)], [cdn(2), shown(2)], [cdn(3)]], [shown(2)], nested=True)
    result = await processor.convert(html, URL)
    assert [img.link for img in result.images] == [cdn(1), cdn(2), cdn(3)]
    assert processor.fetch_img.await_count == 4


async def test_no_panel_keeps_structured_gallery(processor):
    html = page([[cdn(1)], [cdn(2)]], [], active=None)
    result = await processor.convert(html, URL)
    assert [img.link for img in result.images] == [cdn(1), cdn(2)]
    assert result.title == "Title"


async def test_reject_unknown_panel_origin(processor):
    invalid = "https://p1.douyinpic.com.example.org/post/1~small"
    html = page([[cdn(1)], [cdn(2)], [cdn(3)]], [invalid, shown(2)])
    result = await processor.convert(html, URL)
    assert [img.link for img in result.images] == [shown(2)]


async def test_explicit_post_id_can_confirm_missing_active_slide(processor):
    html = page([[cdn(1)], [cdn(2)]], [shown(2)], active=None)
    result = await processor.convert(html, "https://www.douyin.com/note/123")
    assert [img.link for img in result.images] == [cdn(1), shown(2)]
