import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from omnibox_wizard.worker.functions.collect_url import (
    CollectUrlFunction,
    ScrapeResponseDto,
)
from omnibox_wizard.worker.functions.html_reader.html_reader import HTMLReaderV2
from omnibox_wizard.worker.functions.html_reader.onboarding import (
    ASSET_ID,
    FINAL_URL,
    SOURCE_URL,
    load_onboarding_note,
)
from wizard_common.worker.entity import TaskFunction


class TaskStub:
    def __init__(self, input_data):
        self.input = input_data

    def create_next_task(self, function, input_data):
        return SimpleNamespace(
            model_dump=lambda: {"function": function, "input": input_data}
        )


@pytest.mark.asyncio
async def test_fixed_link_bypasses_scrape_and_collects_bundled_note():
    collector = CollectUrlFunction.__new__(CollectUrlFunction)
    collector._scrape_url = AsyncMock(side_effect=AssertionError("Unexpected scrape"))
    result = await collector.run(TaskStub({"url": SOURCE_URL}), None)
    collector._scrape_url.assert_not_called()
    next_task = result["next_tasks"][0]
    assert next_task["function"] == TaskFunction.COLLECT
    assert next_task["input"]["url"] == FINAL_URL
    assert next_task["input"]["onboarding_asset_id"] == ASSET_ID
    assert "html" not in next_task["input"]

    reader = HTMLReaderV2.__new__(HTMLReaderV2)
    output = await reader.main(TaskStub(next_task["input"]), None)
    note = load_onboarding_note()
    assert output["title"] == note["title"] == result["title"]
    assert note["body"] in output["markdown"]
    assert len(output["images"]) == 6
    for position, image in enumerate(output["images"], 1):
        assert image["name"] == f"image-{position:02}.webp"
        assert image["link"] in output["markdown"]
        assert image["mimetype"] == "image/webp"
        assert base64.b64decode(image["data"])[8:12] == b"WEBP"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://xhslink.cn/o/another", SOURCE_URL + "x"])
async def test_other_links_keep_normal_scrape_and_analysis(url):
    collector = CollectUrlFunction.__new__(CollectUrlFunction)
    collector._scrape_url = AsyncMock(
        return_value=ScrapeResponseDto(
            final_url=url, html="<p>Normal</p>", title="Normal"
        )
    )
    result = await collector.run(TaskStub({"url": url}), None)
    collector._scrape_url.assert_awaited_once_with(url)
    assert result["next_tasks"][0] == {
        "function": TaskFunction.WEB_ANALYSIS,
        "input": {"url": url, "html": "<p>Normal</p>", "title": "Normal"},
    }
