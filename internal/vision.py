import base64
import io
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo
from openai import AsyncOpenAI
from PIL import Image
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import BinaryContent, ModelRequest, UserPromptPart
from telegram import Message
from pathlib import Path
from internal.config import Config, STARTUP_CONFIG, WORKSPACE

UPLOADS = WORKSPACE / "uploads"  # inside the sandbox, so the model can open what you send


async def build_prompt(messages: list[Message]) -> str | list:
    """Your message (or every message of an album) with its photos and files.
       Handles uploads, single pictures, and multiple ones. Adds timestamp in the message."""
    
    timezone = Config.load().tzinfo
    time = datetime.now(timezone).strftime(f"[ %Y-%m-%d %H:%M (%A) | timezone: {timezone.key} ]")

    text = f"{time}\n\n" # timestamp
    text += "\n".join(m.text or m.caption for m in messages if m.text or m.caption) # message(s)

    attachments = []  # what goes after the text: images, and notes about saved files
    for message in messages:
        if message.photo:
            biggest = max(message.photo, key=lambda size: size.width * size.height)
            file = await biggest.get_file()
            attachments.append(BinaryContent(bytes(await file.download_as_bytearray()), media_type="image/jpeg"))

        elif message.document:
            name = Path(message.document.file_name or "file").name  # .name drops any folders in it
            upload_path = UPLOADS / str(message.message_thread_id)
            upload_path.mkdir(parents=True, exist_ok=True)
            file = await message.document.get_file()
            await file.download_to_drive(upload_path / name)
            attachments.append(f"[The user sent a file, saved at {upload_path.resolve().__str__()}/{name}]")

    return [text, *attachments] if attachments else text


class HidePhotos(AbstractCapability):
    """When vision is off, the model gets prompts.vision_off from config.yaml instead of each photo.

    Only the copy sent to the model changes. The saved history keeps the photos,
    so they're back when vision is turned on again.
    """

    async def before_model_request(self, ctx, request_context):
        config = Config.load()
        if not config.vision:
            hidden_text = config.prompts.vision_off
            request_context.messages = [_hide(message, hidden_text) for message in request_context.messages]
        return request_context


def _hide(message, hidden_text: str):
    if isinstance(message, ModelRequest):
        return replace(message, parts=[_hide_part(part, hidden_text) for part in message.parts])
    return message


def _hide_part(part, hidden_text: str):
    if isinstance(part, UserPromptPart) and not isinstance(part.content, str):
        return replace(part, content=[hidden_text if isinstance(i, BinaryContent) else i for i in part.content])
    return part


async def test_vision(settings: dict[str, str]) -> str:
    """Send a red square and return the model's answer. Raises if the server rejects images."""
    client = AsyncOpenAI(base_url=settings["base_url"], api_key=settings["api_key"], timeout=STARTUP_CONFIG.timeouts.test_vision)
    # image created on the fly and stored in memory
    png = io.BytesIO()
    Image.new("RGB", (64, 64), "red").save(png, format="PNG")
    red_square = base64.b64encode(png.getvalue()).decode()

    response = await client.chat.completions.create(
        model=settings["model"],
        messages=[{"role": "user", "content": [
            {"type": "text", "text": "What colour is this image? Answer with one word."},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{red_square}"}},
        ]}],
    )
    return response.choices[0].message.content or ""
