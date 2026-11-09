"""Photos on a Work Event: defect tags suggested by the vision model, and the copy kept in the bronze volume."""

import base64
import json
import logging

logger = logging.getLogger(__name__)

# The fixed list the model picks from. The Crew Member removes any that are wrong before saving.
DEFECT_TAGS = (
    "oil_leak", "corrosion", "bushing_damage", "arrestor_damage", "burn_marks", "physical_damage", "vegetation_contact",
)

PROMPT = (
    "This photo was taken by a line worker at a pole-mounted distribution transformer. "
    "List the visible defects, using only these tags: " + ", ".join(DEFECT_TAGS) + ". "
    "Most transformers in service have no visible defect, so an empty list is a common, correct answer. "
    "Include a tag only if the defect is clearly visible on the transformer itself: weathered grey paint or "
    "galvanised metal is not corrosion; corrosion means orange-brown rust. "
    'Reply with JSON only, in the form {"tags": ["oil_leak"]}, or {"tags": []} if none are visible.'
)


def suggest_tags(vision, image: bytes, content_type: str) -> list[str] | None:
    """The defect tags the model sees, in list order, or None if it failed or replied with something unreadable."""
    url = f"data:{content_type};base64,{base64.b64encode(image).decode()}"
    messages = [{"role": "user", "content": [{"type": "text", "text": PROMPT},
                                             {"type": "image_url", "image_url": {"url": url}}]}]
    try:
        tags = json.loads(vision.chat(messages))["tags"]
        if not isinstance(tags, list):
            raise ValueError(f"tags is not a list: {tags!r}")
    except Exception:
        logger.exception("Photo tagging failed")
        return None
    return [tag for tag in DEFECT_TAGS if tag in tags]


EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/heic": "heic", "image/webp": "webp"}


def photo_key(event_id: str, photo_id: str, content_type: str) -> str:
    """Where a photo sits in the volume: under its event, named by its own ID."""
    return f"{event_id}/{photo_id}.{EXTENSIONS.get(content_type, 'bin')}"


class VisionEndpoint:
    """The vision_endpoint model, called with a hard timeout so a slow model can't hold up the Crew Member."""

    def __init__(self, workspace, name: str, timeout: float = 30):
        self._config = workspace.config
        self._name = name
        self._timeout = timeout

    def chat(self, messages: list[dict]) -> str:
        import requests

        response = requests.post(
            f"{self._config.host}/serving-endpoints/{self._name}/invocations",
            headers=self._config.authenticate(), timeout=self._timeout,
            json={"messages": messages, "max_tokens": 200, "temperature": 0},
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"]


class PhotoVolume:
    """The bronze photos volume, written through the Files API as the app's service principal."""

    def __init__(self, files, volume_name: str):
        self._files = files
        self._root = "/Volumes/" + volume_name.replace(".", "/")

    def upload(self, key: str, data: bytes) -> str:
        import io

        path = f"{self._root}/{key}"
        self._files.upload(path, io.BytesIO(data), overwrite=False)
        return path
