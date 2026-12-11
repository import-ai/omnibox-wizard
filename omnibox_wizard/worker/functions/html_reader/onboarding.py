import base64
import json
from pathlib import Path

from wizard_common.worker.entity import GeneratedContent, Image

SOURCE_URL = "https://xhslink.cn/o/3licORz8e5g"
FINAL_URL = "https://www.xiaohongshu.com/explore/691dc97a000000000d03e680"
ASSET_ID = "xhs-onboarding-3385-v1"
IMAGE_DIR = Path(__file__).with_name("onboarding_3385")


def load_onboarding_note() -> dict[str, str]:
    return json.loads((IMAGE_DIR / "note.json").read_text(encoding="utf-8"))


def build_onboarding_content() -> GeneratedContent:
    note = load_onboarding_note()
    title = note["title"].strip()
    text = note["body"].strip()
    if not text or not title:
        raise ValueError("Invalid fixed onboarding text")

    images = []
    for position in range(1, 7):
        name = f"image-{position:02}.webp"
        data = (IMAGE_DIR / name).read_bytes()
        images.append(
            Image(
                name=name,
                link=f"https://assets.invalid/{ASSET_ID}/{name}",
                data=base64.b64encode(data).decode("ascii"),
                mimetype="image/webp",
            )
        )
    markdown = "\n\n".join([text, *(f"![{img.name}]({img.link})" for img in images)])
    return GeneratedContent(title=title, markdown=markdown, images=images)
