import re
from html import unescape
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from html2text import html2text
from opentelemetry import trace

from wizard_common.worker.entity import GeneratedContent
from omnibox_wizard.worker.functions.html_reader.processors.base import (
    HTMLReaderBaseProcessor,
)

tracer = trace.get_tracer("GreenNoteProcessor")

_GALLERY = re.compile(r"""(?:^|[,{])\s*["']?picture_page_info_list["']?\s*:\s*\[""")
# The inline data uses JS expressions (e.g. '1536' * 1), not JSON.
# Skip quoted text as a unit so brackets inside strings cannot end the list.
_TOKEN = re.compile(r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|[{}\[\],:]|[\w$]+|\S""")
_CDN = re.compile(r"https?://(?:[\w-]+\.)*qpic\.cn/[^\\\s'\"<>]+", re.ASCII)


def _extract_picture_urls(soup: BeautifulSoup) -> list[str]:
    for script in soup.find_all("script"):
        source = script.string
        if not source or "picture_page_info_list" not in source:
            continue
        if match := _GALLERY.search(source):
            return _gallery_items(source, match.end())
    return []


def _gallery_items(source: str, start: int) -> list[str]:
    """Accept only direct cdn_url fields of complete top-level slide objects."""
    urls = []
    stack = ["]"]
    tokens = (m[0] for m in _TOKEN.finditer(source, start))
    for token in tokens:
        if len(stack) == 1 and token not in ("{", ",", "]"):
            return []
        if token in ("{", "["):
            if len(stack) == 1:
                url = ""
            stack.append("}" if token == "{" else "]")
        elif token in ("}", "]"):
            if stack.pop() != token:
                return []
            if not stack:
                return urls
            if len(stack) == 1:
                if not url:
                    return []
                urls.append(url)
        elif len(stack) == 2 and token in ("cdn_url", "'cdn_url'", '"cdn_url"'):
            if next(tokens, None) != ":":
                return []
            value = next(tokens, "")
            if len(value) < 2 or value[0] not in ("'", '"') or value[-1] != value[0]:
                return []
            # JS escapes can wrap twice-encoded HTML query separators.
            raw = (
                value[1:-1]
                .replace(r"\/", "/")
                .replace(r"\u0026", "&")
                .replace(r"\x26", "&")
            )
            url = unescape(raw).replace("&amp;", "&")
            if not _CDN.fullmatch(url):
                return []
    return []


class GreenNoteProcessor(HTMLReaderBaseProcessor):
    def hit(self, html: str, url: str) -> bool:
        parsed = urlparse(url)
        if parsed.netloc == "mp.weixin.qq.com":
            if parsed.path.startswith("/s"):
                soup = BeautifulSoup(html, "html.parser")
                if soup.select("p#js_image_desc") or soup.select(
                    "div#js_image_content h1"
                ):
                    return True
        return False

    @tracer.start_as_current_span("GreenNoteProcessor.convert")
    async def convert(self, html: str, url: str) -> GeneratedContent:
        soup = BeautifulSoup(html, "html.parser")
        image_selection = soup.select(
            "div.swiper_item_img img:not(#img_item_placeholder)"
        )
        urls = _extract_picture_urls(soup)
        dom_count = sum(bool(img.get("src")) for img in image_selection)
        slides = soup.select("div.swiper_item_img:not(:has(#img_item_placeholder))")
        structured = bool(urls) and len(set(urls)) >= max(dom_count, len(slides))
        if structured:
            image_selection = [soup.new_tag("img", src=src) for src in urls]
        span = trace.get_current_span()
        span.set_attribute(
            "green_note.image_source", "structured" if structured else "dom"
        )
        span.set_attribute("green_note.structured_image_count", len(urls))
        span.set_attribute("green_note.dom_image_count", dom_count)
        content = soup.find("p", attrs={"id": "js_image_desc"})
        h1_selection = soup.select("div#js_image_content h1")
        images = await self.img_selection_to_image(image_selection)
        span.set_attribute("green_note.result_image_count", len(images))

        title: str = h1_selection[0].text.strip() if h1_selection else None
        markdown: str = "\n\n".join(
            [f"![{i + 1}]({image.link})" for i, image in enumerate(images)]
        )
        if content:
            markdown = markdown + "\n\n" + html2text(content.prettify())
        return GeneratedContent(title=title, markdown=markdown, images=images or None)
