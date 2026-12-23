import json
import os
import re
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup
from opentelemetry import trace
from wizard_common.worker.entity import Task, TaskFunction

from common.trace_info import TraceInfo
from omnibox_wizard.worker.config import WorkerConfig
from omnibox_wizard.worker.functions.base_function import BaseFunction
from omnibox_wizard.worker.functions.html_reader.processors.douyin import (
    active_post_id,
    parse_video_detail,
    visible_post_kind,
)

tracer = trace.get_tracer(__name__)

_XHS_INITIAL_STATE_RE = re.compile(
    r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\});?\s*</script>",
    re.S,
)


def is_xhs(url: str) -> bool:
    domain: str = urlparse(url).netloc
    for pattern in ["xiaohongshu.com", "xhslink.com"]:
        if pattern in domain:
            return True
    return False


def _xhs_note_type_from_html(html: str) -> str | None:
    """Read noteData.type from mobile/desktop SSR state when present."""
    match = _XHS_INITIAL_STATE_RE.search(html or "")
    if not match:
        return None

    raw = match.group(1).replace("undefined", "null").replace("void 0", "null")
    try:
        state = json.loads(raw)
        note = state["noteData"]["data"]["noteData"]
        note_type = note.get("type")
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return None

    return note_type if isinstance(note_type, str) and note_type else None


def is_bilibili(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == "bilibili.com" or host.endswith(".bilibili.com")


def is_bilibili_video(url: str) -> bool:
    """Identify resolved desktop and mobile Bilibili video pages."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in (
        "bilibili.com",
        "www.bilibili.com",
        "m.bilibili.com",
    ):
        return False

    bvid = r"BV[0-9A-Za-z]{10}"
    if parsed.path in ("/list/watchlater", "/list/watchlater/"):
        video_id = parse_qs(parsed.query).get("bvid", [""])[0]
        return re.fullmatch(bvid, video_id) is not None
    return (
        re.fullmatch(rf"/(?:zh-Hans/)?video/({bvid}|av[0-9]+)/?", parsed.path)
        is not None
    )


def is_youtube(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return (
        host == "youtube.com"
        or host.endswith(".youtube.com")
        or host == "youtu.be"
        or host.endswith(".youtu.be")
    )


def is_youtube_video(url: str) -> bool:
    """Match the YouTube video URLs currently supported by the service."""
    parsed = urlparse(url)
    if not is_youtube(url):
        return False
    host = (parsed.hostname or "").lower()
    if host == "youtu.be" or host.endswith(".youtu.be"):
        return bool(parsed.path.strip("/"))
    if "/watch" in parsed.path and parse_qs(parsed.query).get("v", [""])[0]:
        return True
    return "/shorts/" in parsed.path


def is_unsupported_collect_url(url: str) -> bool:
    """Return whether a generic collect page is outside the service scope."""
    if is_bilibili(url) and not is_bilibili_video(url):
        return True
    if is_youtube(url) and not is_youtube_video(url):
        return True
    return False


def is_douyin(url: str) -> bool:
    domain: str = urlparse(url).netloc
    for pattern in ["douyin.com"]:
        if pattern in domain:
            return True
    return False


def _classify_douyin(video_detail: dict | None) -> str:
    if not video_detail:
        return "generic"

    video = video_detail.get("video")
    sources = (video_detail, video) if isinstance(video, dict) else (video_detail,)
    if any(isinstance(item.get("images"), list) and item["images"] for item in sources):
        return "image"

    for item in sources:
        bit_rates = item.get("bitRateList")
        duration = item.get("duration")
        if isinstance(bit_rates, list) and bit_rates:
            return "video"
        if type(duration) in (int, float) and duration > 0:
            return "video"
    return "generic"


def is_tiktok(url: str) -> bool:
    domain: str = urlparse(url).netloc
    for pattern in ["tiktok.com", "tiktokv.com"]:
        if pattern in domain:
            return True
    return False


def is_instagram(url: str) -> bool:
    domain: str = urlparse(url).netloc
    for pattern in ["instagram.com"]:
        if pattern in domain:
            return True
    return False


def is_wechat_channels(url: str) -> bool:
    """Match WeChat Channels share links and preview pages."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()

    if host == "weixin.qq.com":
        return parsed.path.startswith("/sph/")
    if host == "channels.weixin.qq.com":
        return parsed.path.startswith("/finder-preview/pages/sph")
    return False


def _instagram_target_article_has_video(
    soup: BeautifulSoup,
    shortcode: str,
) -> bool | None:
    target_article_found = False

    for article in soup.select("article"):
        for link in article.select("a[href]"):
            path = urlparse(str(link.get("href") or "")).path
            path_parts = [part for part in path.split("/") if part]

            matches_shortcode = any(
                path_parts[index] in {"p", "reel", "reels"}
                and path_parts[index + 1] == shortcode
                for index in range(len(path_parts) - 1)
            )
            if not matches_shortcode:
                continue

            target_article_found = True
            if article.select_one("video"):
                return True
            break

    if target_article_found:
        return False
    return None


def is_ximalaya(url: str) -> bool:
    host: str = urlparse(url).hostname or ""
    for domain in ["ximalaya.com", "xima.tv"]:
        if host == domain or host.endswith(f".{domain}"):
            return True
    return False


def is_xiaoyuzhou(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname or ""

    if host != "xiaoyuzhoufm.com" and not host.endswith(".xiaoyuzhoufm.com"):
        return False

    return parsed.path.startswith("/episode/")


def is_apple_podcasts(url: str) -> bool:
    return urlparse(url).hostname == "podcasts.apple.com"


def is_audio(url: str) -> bool:
    return is_ximalaya(url) or is_xiaoyuzhou(url) or is_apple_podcasts(url)


class WebAnalysisFunction(BaseFunction):
    def __init__(self, _: WorkerConfig):
        self.video_prefixes: list[str] = list(
            filter(bool, os.getenv("OB_VIDEO_PREFIXES", "").split(","))
        )

    def is_video(self, url: str, html: str) -> bool:
        soup = BeautifulSoup(html, "html.parser")
        if is_bilibili(url):
            return is_bilibili_video(url)
        if is_youtube_video(url):
            return True
        if is_xhs(url):
            # Desktop pages expose data-type; mobile pages often omit it and
            # only keep noteData.type inside __INITIAL_STATE__.
            element = soup.find(attrs={"data-type": True})
            if element is not None:
                return element.get("data-type") == "video"
            return _xhs_note_type_from_html(html) == "video"
        if is_douyin(url):
            # Identity first: RENDER_DATA is trustworthy only when its id
            # matches the post the page is showing.
            detail = parse_video_detail(soup)
            current = active_post_id(soup)
            aligned = current is not None and current == str(
                (detail or {}).get("awemeId") or ""
            )
            if aligned:
                kind = _classify_douyin(detail)
                if kind != "generic":
                    return kind == "video"

            visible_kind = visible_post_kind(soup)
            if visible_kind is not None:
                return visible_kind == "video"

            if current is not None:
                return True
            return _classify_douyin(detail) == "video"
        if is_tiktok(url):
            parsed = urlparse(url)
            if "/photo/" in parsed.path:
                return False
            if "/video/" in parsed.path:
                return True
            active_slide = soup.find(attrs={"class": "swiper-slide-active"})
            if active_slide:
                active_html = str(active_slide)
                if (
                    "photomode" in active_html
                    or "DivPhotoPlayerContainer" in active_html
                    or "ImgPhotoSlide" in active_html
                ):
                    return False
            return True
        if is_instagram(url):
            parsed = urlparse(url)
            if parsed.path.startswith(("/reel/", "/reels/")):
                return True
            if not parsed.path.startswith("/p/"):
                return False
            path_parts = [part for part in parsed.path.split("/") if part]
            if len(path_parts) < 2:
                return False
            shortcode = path_parts[1]
            target_article_has_video = _instagram_target_article_has_video(
                soup,
                shortcode,
            )
            if target_article_has_video is not None:
                return target_article_has_video
            return soup.select_one("main video") is not None
        if is_wechat_channels(url):
            return True
        for prefix in self.video_prefixes:
            if url.startswith(prefix):
                return True
        return False

    @tracer.start_as_current_span("WebAnalysisFunction.run")
    async def run(self, task: Task, trace_info: TraceInfo) -> dict:
        span = trace.get_current_span()
        url = task.input["url"]
        html = task.input["html"]
        title = task.input.get("title", "")

        span.set_attribute("url", url)

        is_audio_content = is_audio(url)
        is_video = False if is_audio_content else self.is_video(url, html)

        span.set_attribute("is_audio", is_audio_content)
        span.set_attribute("is_video", is_video)

        if is_audio_content:
            next_function = TaskFunction.GENERATE_AUDIO_NOTE
        elif is_video:
            next_function = TaskFunction.GENERATE_VIDEO_NOTE
        else:
            next_function = TaskFunction.COLLECT

        return {
            "is_audio": is_audio_content,
            "is_video": is_video,
            "next_tasks": [
                task.create_next_task(
                    next_function, {"url": url, "html": html, "title": title}
                ).model_dump()
            ],
        }
