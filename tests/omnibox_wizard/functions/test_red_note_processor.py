import json

from bs4 import BeautifulSoup

from omnibox_wizard.worker.functions.html_reader.processors.red_note import (
    RedNoteProcessor,
)

EXPECTED = [
    "https://ci.xiaohongshu.com/first!large?signature=abc",
    "http://sns-webpic-qc.xhscdn.com/second",
    "https://CI.XIAOHONGSHU.COM:443/third",
]
SOURCES = [
    "https://ci.xiaohongshu.com.example.org/image",
    "https://sub.ci.xiaohongshu.com/image",
    "https://not-sns-webpic-qc.xhscdn.com/image",
    "https://sns-webpic-qc.xhscdn.com@example.org/image",
    "https://example.org/ci.xiaohongshu.com?src=sns-webpic-qc.xhscdn.com",
    "https://[broken/image",
    *EXPECTED,
    "https://ci.xiaohongshu.com/first!small",
    "https://sns-webpic-qc.xhscdn.com/second!large",
]


def test_structured_images_match_exact_hosts():
    article = json.dumps({"@type": "Article", "image": SOURCES})
    soup = BeautifulSoup(
        f'<script type="application/ld+json">{article}</script>', "html.parser"
    )
    assert RedNoteProcessor.extract_structured_image_links(soup) == EXPECTED


def test_slider_images_match_exact_hosts():
    images = "".join(f'<img src="{src}">' for src in SOURCES)
    soup = BeautifulSoup(
        '<div class="note-container"><div class="xhs-slider-container">'
        f'<div class="note-slider-img">{images}</div></div></div>',
        "html.parser",
    )
    assert RedNoteProcessor.extract_note_image_links(soup) == EXPECTED


def test_og_images_match_exact_hosts():
    tags = "".join(f'<meta property="og:image" content="{src}">' for src in SOURCES)
    soup = BeautifulSoup(tags, "html.parser")
    assert RedNoteProcessor.extract_og_image_links(soup) == EXPECTED


def test_note_data_images_match_exact_hosts():
    note = {"imageList": [{"url": src} for src in SOURCES]}
    assert RedNoteProcessor.extract_note_data_image_links(note) == EXPECTED
