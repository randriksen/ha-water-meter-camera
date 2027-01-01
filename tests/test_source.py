"""Video from an MJPEG camera and single pictures from others."""
from unittest.mock import patch

from aiohttp import web
from homeassistant.components.camera import Image
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.water_meter_camera.source import pictures

ONE, TWO = b"\xff\xd8one\xff\xd9", b"\xff\xd8two\xff\xd9"


async def test_video_with_password(hass, aiohttp_server, socket_enabled):
    seen = []

    async def video(request):
        seen.append(request.headers.get("Authorization"))
        answer = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=x"})
        await answer.prepare(request)
        for part in (b"--x\r\n\r\n" + ONE[:4], ONE[4:] + b"\r\n--x\r\n\r\n", TWO):
            await answer.write(part)
        return answer

    app = web.Application()
    app.router.add_get("/v", video)
    server = await aiohttp_server(app)
    entry = MockConfigEntry(domain="mjpeg", options={"mjpeg_url": str(server.make_url("/v")), "username": "a", "password": "b", "authentication": "basic", "verify_ssl": True})
    entry.add_to_hass(hass)
    entity = er.async_get(hass).async_get_or_create("camera", "mjpeg", "1", config_entry=entry)
    with patch("custom_components.water_meter_camera.source.MIN_INTERVAL", 0):
        assert [p async for p in pictures(hass, entity.entity_id)] == [ONE, TWO]
    assert seen == ["Basic YTpi"]


async def test_other_cameras_are_asked(hass):
    with patch("custom_components.water_meter_camera.source.async_get_image", return_value=Image("image/jpeg", ONE)), patch("custom_components.water_meter_camera.source.ASK_EVERY", 0):
        got = []
        async for p in pictures(hass, "camera.other"):
            got.append(p)
            if len(got) == 3:
                break
    assert got == [ONE] * 3
