import asyncio
import base64
import logging
import os
from abc import abstractmethod, ABC
from urllib.parse import urlparse

import httpx
from opentelemetry import trace

from omnibox_wizard.worker.config import WorkerConfig
from wizard_common.worker.entity import GeneratedContent, Image

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("HTMLReaderBaseProcessor")


class HTMLReaderBaseProcessor(ABC):
    IMAGE_PROXY_ORIGIN: str | None = None

    def __init__(self, config: WorkerConfig):
        self.config = config

    @classmethod
    def get_name_from_url(cls, url: str) -> str:
        parsed = urlparse(url)
        filename = os.path.basename(parsed.path)
        return filename

    @classmethod
    async def img_selection_to_image(cls, image_selection) -> list[Image]:
        tuple_images: list[tuple[str, str]] = []

        for img in image_selection:
            if src := img.get("src"):
                if not any(x[0] == src for x in tuple_images):
                    tuple_images.append(
                        (src, img.get("alt", cls.get_name_from_url(src)))
                    )

        images = await cls.get_images(tuple_images)
        return images

    @staticmethod
    def _origin(url: str | None) -> str | None:
        if not url:
            return None
        try:
            parsed = httpx.URL(url)
            if parsed.scheme not in ("http", "https") or not parsed.host:
                return None
            return f"{parsed.scheme}://{parsed.netloc.decode()}/"
        except (httpx.InvalidURL, ValueError):
            # Accessing host can raise a UnicodeError for malformed IDNA.
            return None

    @classmethod
    @tracer.start_as_current_span("fetch_img")
    async def fetch_img(
        cls, src: str, page_url: str | None = None
    ) -> tuple[str, str] | None:
        origin = cls._origin(page_url)
        target = cls._origin(src)
        if not target:
            logger.warning("Skipping invalid image URL: page=%s", origin)
            return None
        retried = False
        status = None
        try:
            proxy = None
            if target == cls.IMAGE_PROXY_ORIGIN:
                proxy = os.getenv("OB_SCRAPE_PROXY") or None
            async with httpx.AsyncClient(
                timeout=3, transport=httpx.AsyncHTTPTransport(retries=3, proxy=proxy)
            ) as client:
                headers = {}
                if origin and not (
                    origin.startswith("https:") and target.startswith("http:")
                ):
                    headers["Referer"] = origin
                response = await client.get(src, headers=headers)
                if response.status_code == 403 and headers:
                    retried = True
                    response = await client.get(src)
                status = response.status_code
                if response.is_success:
                    if retried:
                        logger.info(
                            "Image retry succeeded: image=%s page=%s status=%s",
                            target,
                            origin,
                            status,
                        )
                    mimetype = response.headers.get("Content-Type", "image/jpeg")
                    return mimetype, base64.b64encode(response.content).decode()
        except Exception as exc:
            status = type(exc).__name__
        logger.warning(
            "Image download failed: image=%s page=%s status=%s retried=%s",
            target,
            origin,
            status,
            retried,
        )
        return None

    @classmethod
    async def get_images(
        cls, tuple_images: list[tuple[str, str]], page_url: str | None = None
    ) -> list[Image]:
        # Site processors may override fetch_img with a single-argument signature.
        fetched_imgs = await asyncio.gather(
            *(
                cls.fetch_img(src, page_url=page_url)
                if page_url
                else cls.fetch_img(src)
                for src, _ in tuple_images
            )
        )
        images: list[Image] = []

        for (src, alt), pair in zip(tuple_images, fetched_imgs):
            if pair:
                mimetype, base64_data = pair
                images.append(
                    Image.model_validate(
                        {
                            "name": alt
                            or HTMLReaderBaseProcessor.get_name_from_url(src),
                            "link": src,
                            "data": base64_data,
                            "mimetype": mimetype,
                        }
                    )
                )
        return images

    @classmethod
    def get_domain(cls, url: str) -> str:
        return urlparse(url).netloc

    @abstractmethod
    def hit(self, html: str, url: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def convert(self, html: str, url: str) -> GeneratedContent:
        raise NotImplementedError
