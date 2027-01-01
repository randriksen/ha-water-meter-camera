"""What a broken or hostile camera could send."""
import io
import struct
import zlib

from aiohttp import web
from PIL import Image
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.helpers import entity_registry as er

from custom_components.water_meter_camera.reader import _stack, open_picture
from custom_components.water_meter_camera.source import MAX_BUFFER, TROUBLE, pictures


def _png(w, h):
    """A tiny file that says it is a huge picture."""
    chunk = lambda k, d: struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(b"")) + chunk(b"IEND", b"")


def _bmp():
    out = io.BytesIO()
    Image.new("RGB", (64, 64)).save(out, "BMP")
    return out.getvalue()


@pytest.mark.parametrize("data", [b"", b"\xff\xd8\xff\xd9", b"not a picture", _png(60000, 60000), _png(8000, 8000), _png(8, 8), _png(320, 4096), _bmp()])
def test_bad_pictures_are_left_out(data):
    assert open_picture(data) is None


@pytest.mark.parametrize("size", [(320, 1280), (1024, 4096), (4096, 1024), (1080, 1920), (640, 480)])
def test_many_pictures_stay_small_in_memory(size):
    out = io.BytesIO()
    Image.new("L", size, 90).save(out, "JPEG")
    pictures, was = _stack([out.getvalue()] * 3, 320)
    assert was == size
    assert pictures[0].nbytes <= 320 * 480  # 300 of them, as the learning keeps, are at most 46 MB
    assert pictures.shape[2] / pictures.shape[1] == pytest.approx(size[0] / size[1], rel=0.02)


async def _camera(hass, aiohttp_server, handler):
    app = web.Application()
    app.router.add_get("/v", handler)
    server = await aiohttp_server(app)
    entry = MockConfigEntry(domain="mjpeg", options={"mjpeg_url": str(server.make_url("/v")), "username": "a", "password": "b", "authentication": "basic", "verify_ssl": True})
    entry.add_to_hass(hass)
    return server, er.async_get(hass).async_get_or_create("camera", "mjpeg", "x", config_entry=entry).entity_id


async def test_does_not_follow_the_camera_elsewhere(hass, aiohttp_server, socket_enabled):
    asked = []

    async def other(request):
        asked.append(dict(request.headers))
        return web.Response(body=b"\xff\xd8x\xff\xd9")

    app = web.Application()
    app.router.add_get("/", other)
    elsewhere = await aiohttp_server(app)

    async def send_on(request):
        raise web.HTTPFound(str(elsewhere.make_url("/")))

    _, camera = await _camera(hass, aiohttp_server, send_on)
    with pytest.raises(TROUBLE):
        async for _ in pictures(hass, camera):
            pass
    assert asked == []


async def test_endless_data_does_not_fill_the_memory(hass, aiohttp_server, socket_enabled):
    """A picture that never ends is dropped, and the next good one is found."""
    good = b"\xff\xd8" + b"g" * 50 + b"\xff\xd9"

    async def flood(request):
        answer = web.StreamResponse()
        await answer.prepare(request)
        await answer.write(b"junk\xff\xd8")
        for _ in range(MAX_BUFFER // 500_000 + 2):
            await answer.write(b"z" * 500_000)
        await answer.write(b"\xff" + b"z" * 10 + good[:20])
        await answer.write(good[20:])
        return answer

    _, camera = await _camera(hass, aiohttp_server, flood)
    assert [p async for p in pictures(hass, camera)] == [good]
