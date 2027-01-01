"""Gets pictures from a camera in Home Assistant, as fast as it gives them."""
from __future__ import annotations

import asyncio
from base64 import b64encode
from collections.abc import AsyncGenerator
import time

import aiohttp

from homeassistant.components.camera import async_get_image
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession

MIN_INTERVAL = 0.1  # seconds between pictures
ASK_EVERY = 0.25  # seconds between pictures from cameras that are asked for one at a time
MAX_BUFFER = 8_000_000
TROUBLE = (aiohttp.ClientError, TimeoutError, HomeAssistantError, LookupError)


def _mjpeg_options(hass: HomeAssistant, camera: str) -> dict | None:
    """A camera from the MJPEG IP Camera integration gives video, which is much faster than single pictures."""
    entity = er.async_get(hass).async_get(camera)
    if entity is None or entity.platform != "mjpeg" or not entity.config_entry_id:
        return None
    entry = hass.config_entries.async_get_entry(entity.config_entry_id)
    if entry is None or (entry.options.get("username") and entry.options.get("authentication") == "digest"):
        return None
    return dict(entry.options) if entry.options.get("mjpeg_url") else None


async def pictures(hass: HomeAssistant, camera: str) -> AsyncGenerator[bytes]:
    """JPEG pictures until the camera stops giving them. Raises one of TROUBLE."""
    if options := _mjpeg_options(hass, camera):
        async for jpeg in _video(hass, options):
            yield jpeg
        return
    while True:
        began = time.monotonic()
        yield (await async_get_image(hass, camera, timeout=10)).content
        await asyncio.sleep(max(0.02, ASK_EVERY - (time.monotonic() - began)))


async def _video(hass: HomeAssistant, options: dict) -> AsyncGenerator[bytes]:
    headers = {}
    if user := options.get("username"):
        headers["Authorization"] = "Basic " + b64encode(f"{user}:{options.get('password') or ''}".encode()).decode()
    session = async_get_clientsession(hass, verify_ssl=options.get("verify_ssl", True))
    timeout = aiohttp.ClientTimeout(total=None, connect=15, sock_read=20)
    last = 0.0
    async with session.get(options["mjpeg_url"], headers=headers, timeout=timeout) as answer:
        answer.raise_for_status()
        data = b""
        async for chunk in answer.content.iter_any():
            data += chunk
            while True:
                a = data.find(b"\xff\xd8")
                b = data.find(b"\xff\xd9", a + 2) if a >= 0 else -1
                if b < 0:
                    break
                jpeg, data = data[a : b + 2], data[b + 2 :]
                if (now := time.monotonic()) - last >= MIN_INTERVAL:
                    last = now
                    yield jpeg
            if len(data) > MAX_BUFFER:
                data = b""
