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
)
from omnibox_wizard.worker.functions.web_analysis import WebAnalysisFunction
from wizard_common.worker.entity import TaskFunction

HTML = (
    '<div id="detail-desc"><span class="note-text">Fixed note &amp; text</span></div>'
)


class TaskStub:
    def __init__(self, input_data):
        self.input = input_data

    def create_next_task(self, function, input_data):
        return SimpleNamespace(
            model_dump=lambda: {"function": function, "input": input_data}
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url,has_asset", [(SOURCE_URL, True), ("https://example.com", False)]
)
async def test_fixed_asset_flows_only_from_allowlisted_link(url, has_asset):
    collector = CollectUrlFunction.__new__(CollectUrlFunction)
    collector._scrape_url = AsyncMock(
        return_value=ScrapeResponseDto(
            final_url=FINAL_URL,
            title="Fixed title",
            html=HTML,
            onboarding_asset_id=ASSET_ID,
        )
    )
    result = await collector.run(TaskStub({"url": url}), None)
    analysis_input = result["next_tasks"][0]["input"]
    assert ("onboarding_asset_id" in analysis_input) is has_asset

    analysis = WebAnalysisFunction.__new__(WebAnalysisFunction)
    next_task = (await analysis.run(TaskStub(analysis_input), None))["next_tasks"][0]
    assert next_task["function"] == TaskFunction.COLLECT
    assert ("onboarding_asset_id" in next_task["input"]) is has_asset
    if not has_asset:
        return

    reader = HTMLReaderV2.__new__(HTMLReaderV2)
    output = await reader.main(TaskStub(next_task["input"]), None)
    assert output["title"] == "Fixed title"
    assert "Fixed note & text" in output["markdown"]
    assert len(output["images"]) == 6
    for position, image in enumerate(output["images"], 1):
        assert image["name"] == f"image-{position:02}.webp"
        assert image["link"] in output["markdown"]
        assert image["mimetype"] == "image/webp"
        assert base64.b64decode(image["data"])[8:12] == b"WEBP"
