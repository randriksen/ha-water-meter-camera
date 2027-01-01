"""The whole way through Home Assistant: setup, counting, settings and restart, with a made-up meter as the camera."""
import asyncio
from unittest.mock import patch

from fake_meter import FakeMeter
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.water_meter_camera import config_flow, meter as meter_module
from custom_components.water_meter_camera.const import DOMAIN

CAMERA = "camera.meter"


class Tap:
    """A camera on a made-up meter, where the water follows a fast clock."""

    def __init__(self) -> None:
        self.meter, self.turns, self.flow, self.now = FakeMeter(size=(320, 240), center=(200, 150), radius=25), 0.0, 7.0, 1000.0

    def tick(self, seconds: float) -> bytes:
        self.now += seconds
        self.turns += self.flow / 60 * seconds
        return self.meter.jpeg(self.turns, self.now)

    async def pictures(self, hass, camera):
        assert camera == CAMERA
        while True:
            yield self.tick(0.16)
            await asyncio.sleep(0)


@pytest.fixture
def tap():
    return Tap()


@pytest.fixture
async def learned(hass, tap, hass_client_no_auth):
    """Go through the setup as a person would."""
    assert await async_setup_component(hass, "http", {})

    async def collect(self, jpegs):
        jpegs += [tap.tick(0.16) for _ in range(230)]

    async def forever(self):
        await asyncio.Event().wait()

    with patch.object(config_flow.Flow, "_collect", collect), patch.object(config_flow.Options, "_collect", collect), \
            patch.object(meter_module.Meter, "watch", forever), patch.object(meter_module.Meter, "ticker", forever):
        flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"camera": CAMERA, "litres_per_turn": 1})
        assert flow["step_id"] == "water"
        # without water first
        tap.flow = 0
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
        assert flow["type"] is FlowResultType.SHOW_PROGRESS
        await hass.async_block_till_done()
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"])
        assert flow["step_id"] == "water" and flow["errors"]["base"] in ("nothing_moves", "too_slow", "no_pointer")
        tap.flow = 7
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
        await hass.async_block_till_done()
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"])
        assert flow["step_id"] == "confirm", flow
        client = await hass_client_no_auth()
        address = flow["description_placeholders"]["picture"]
        answer = await client.get(address)
        assert answer.status == 200 and (await answer.read()).startswith(b"\xff\xd8")
        assert (await client.get(address.split("?")[0])).status == 401
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {})
        assert flow["step_id"] == "wheels"
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"number": "12,5", "decimals": 1, "skip": True})
        assert flow["errors"] == {"number": "not_a_number"}
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], {"number": "0012345", "decimals": 1, "skip": True})
        assert flow["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert (await client.get(address)).status == 404
        yield flow["result"]
        await hass.config_entries.async_unload(flow["result"].entry_id)


async def run(hass, entry, tap, seconds, flow):
    """Let water run past the counter, on the made-up clock."""
    tap.flow = flow
    m = entry.runtime_data
    with patch.object(meter_module, "time") as clock:
        clock.monotonic = lambda: tap.now
        clock.time = lambda: 1_700_000_000 + tap.now
        for _ in range(int(seconds / 0.16)):
            angle, m.score = m._see(tap.tick(0.16))
            assert m.score > 0.8
            m._count(angle)
        m.tell()
        await hass.async_block_till_done()


def value(hass, entry, key, domain="sensor"):
    entity = er.async_get(hass).async_get_entity_id(domain, DOMAIN, f"{entry.entry_id}_{key}")
    assert entity, key
    return hass.states.get(entity)


async def settings(hass, entry, **new):
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "settings"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"litres_per_turn": 1, "log_uses": True, "places": ["Green toilet"], "forget_times": True, **new})
    await hass.async_block_till_done()
    return flow


async def test_counts_and_remembers(hass, learned, tap):
    await run(hass, learned, tap, 1, 0)
    assert float(value(hass, learned, "used").state) == 0
    await run(hass, learned, tap, 60, 10)
    assert float(value(hass, learned, "used").state) == pytest.approx(10, abs=0.1)
    assert float(value(hass, learned, "today").state) == pytest.approx(10, abs=0.1)
    assert float(value(hass, learned, "flow").state) == pytest.approx(10, abs=0.3)
    assert value(hass, learned, "running", "binary_sensor").state == "on"
    assert value(hass, learned, "leak", "binary_sensor").state == "off"
    assert float(value(hass, learned, "meter").state) == pytest.approx(1234.51, abs=0.001)
    await hass.config_entries.async_reload(learned.entry_id)
    await hass.async_block_till_done()
    assert float(value(hass, learned, "used").state) == pytest.approx(10, abs=0.1)
    await run(hass, learned, tap, 10, 6)
    assert float(value(hass, learned, "used").state) == pytest.approx(11, abs=0.1)
    await hass.services.async_call("number", "set_value", {"entity_id": value(hass, learned, "reading", "number").entity_id, "value": 2000}, blocking=True)
    assert float(value(hass, learned, "meter").state) == 2000


async def test_log_learns_a_toilet(hass, learned, tap):
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{learned.entry_id}_last_use") is None
    flow = await settings(hass, learned, places=["Shower"])
    assert flow["errors"] == {"places": "name_taken"}
    assert (await settings(hass, learned))["type"] is FlowResultType.CREATE_ENTRY
    await run(hass, learned, tap, 10, 0)
    for _ in range(2):
        await run(hass, learned, tap, 60, 6)
        await run(hass, learned, tap, 30, 0)
        if _ == 0:
            assert value(hass, learned, "last_use").state == "Unknown"
            entity = value(hass, learned, "recent_1", "select").entity_id
            await hass.services.async_call("select", "select_option", {"entity_id": entity, "option": "Green toilet"}, blocking=True)
    assert value(hass, learned, "last_use").state == "Green toilet"
    assert float(value(hass, learned, "use_green_toilet").state) == pytest.approx(12, abs=0.2)
    # a toilet that is taken away does not break what is in the log
    await settings(hass, learned, places=[])
    assert value(hass, learned, "recent_1", "select").state == "unknown"


async def test_another_light_and_litres(hass, learned, tap):
    await run(hass, learned, tap, 30, 10)
    bright, tap.meter = tap.meter, FakeMeter(size=(320, 240), center=(200, 150), radius=25, grey=True, dial=(70, 70, 70), pointer=(190, 190, 190))
    tap.flow = 7
    flow = await hass.config_entries.options.async_init(learned.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "light"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {})
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_configure(flow["flow_id"])
    assert flow["step_id"] == "confirm", flow
    await hass.config_entries.options.async_configure(flow["flow_id"], {})
    await hass.async_block_till_done()
    assert len(learned.data["model"]["looks"]) == 2
    before = learned.runtime_data.litres
    assert before == pytest.approx(5, abs=0.1)
    await settings(hass, learned, litres_per_turn=10, log_uses=False)
    assert learned.runtime_data.litres == before
    await run(hass, learned, tap, 1, 0)
    start = learned.runtime_data.litres
    await run(hass, learned, tap, 30, 10)
    assert learned.runtime_data.litres - start == pytest.approx(50, abs=1)
    tap.meter = bright
    await run(hass, learned, tap, 5, 0)


async def test_lost_camera_says_no_address(hass, caplog):
    async def broken(hass, camera):
        raise LookupError("http://user:secret@camera")
        yield

    model = {"size": [320, 240], "center": [200, 150], "radii": [8, 20, 1], "direction": 1, "looks": []}
    entry = MockConfigEntry(domain=DOMAIN, data={"camera": CAMERA, "litres_per_turn": 1, "model": model})
    with patch.object(meter_module, "pictures", broken):
        task = hass.async_create_background_task(meter_module.Meter(hass, entry).watch(), "watch")
        for _ in range(5):
            await asyncio.sleep(0)
        task.cancel()
    assert "Lost the water meter camera (LookupError)" in caplog.text and "secret" not in caplog.text


async def test_any_appliance(hass, learned, tap):
    """A plug, a valve and a thing with its own water meter."""
    hass.states.async_set("sensor.plug", "0.5", {"unit_of_measurement": "kW", "device_class": "power", "friendly_name": "Dishwasher"})
    hass.states.async_set("valve.garden", "closed", {"friendly_name": "Garden"})
    hass.states.async_set("sensor.softener", "1.5", {"unit_of_measurement": "m³", "device_class": "water", "friendly_name": "Shower"})
    entities = ["sensor.plug", "valve.garden", "sensor.softener"]
    flow = await settings(hass, learned, appliances=entities)
    assert flow["step_id"] == "names"
    names = {e: k.description["suggested_value"] for e in entities for k in flow["data_schema"].schema if k == e}
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], names)
    assert flow["errors"] == {"base": "name_taken"}
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {**names, "sensor.softener": "Softener"})
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert [a["how"] for a in learned.options["appliances"]] == ["power", "valve", "water"]

    await run(hass, learned, tap, 10, 0)
    await run(hass, learned, tap, 40, 6)
    await run(hass, learned, tap, 30, 0)
    assert value(hass, learned, "last_use").state == "Dishwasher"
    hass.states.async_set("sensor.plug", "0", {"unit_of_measurement": "kW", "device_class": "power"})
    for a in learned.runtime_data.appliances:
        a.poll(1_700_000_000 + tap.now + 700)
    hass.states.async_set("valve.garden", "open")
    await run(hass, learned, tap, 60, 10)
    hass.states.async_set("valve.garden", "closed")
    await run(hass, learned, tap, 30, 0)
    assert value(hass, learned, "last_use").state == "Garden"
    await run(hass, learned, tap, 40, 0)
    await run(hass, learned, tap, 60, 10)
    hass.states.async_set("sensor.softener", "1.5099", {"unit_of_measurement": "m³", "device_class": "water"})
    await run(hass, learned, tap, 30, 0)
    assert value(hass, learned, "last_use").state == "Softener"
    assert float(value(hass, learned, "use_softener").state) == pytest.approx(10, abs=0.2)
    assert value(hass, learned, "run_dishwasher").name.endswith("Dishwasher last run")


async def test_wheels_catch_up_after_a_restart(hass, learned, tap, hass_client_no_auth):
    tap.meter = FakeMeter(number="03851")
    entry_data = {**learned.data, "model": {**learned.data["model"], "size": [640, 480], "center": [400, 300], "radii": [v * 2 for v in learned.data["model"]["radii"]]}}
    tap.turns = 0.0
    hass.config_entries.async_update_entry(learned, data=entry_data)
    await hass.async_block_till_done()
    await run(hass, learned, tap, 20, 10)

    async def few(self):
        return [tap.tick(0) for _ in range(6)]

    with patch.object(config_flow.Options, "_few_pictures", few):
        flow = await hass.config_entries.options.async_init(learned.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "wheels"})
        for number, step in (("97264", "wheels"), ("03851???", "wheels_found")):
            flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"number": number, "decimals": number.count("?")})
            await hass.async_block_till_done()
            flow = await hass.config_entries.options.async_configure(flow["flow_id"])
            assert flow["step_id"] == step, flow
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {})
        assert flow["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert float(value(hass, learned, "meter").state) == pytest.approx(3851, abs=0.01)
    await run(hass, learned, tap, 20, 0)
    before = learned.runtime_data.litres
    assert await hass.config_entries.async_unload(learned.entry_id)
    tap.now += 48 * 3600
    tap.turns += 7300
    assert await hass.config_entries.async_setup(learned.entry_id)
    await hass.async_block_till_done()
    await run(hass, learned, tap, 20, 0)
    m = value(hass, learned, "meter")
    assert float(m.state) == pytest.approx(3858, abs=0.01) and m.attributes["wheels_show"] == 3858
    assert 6000 <= m.attributes["corrected_litres"] <= 7300
    assert learned.runtime_data.litres == pytest.approx(before + m.attributes["corrected_litres"], abs=0.5)


async def test_possible_leak(hass, learned, tap):
    await run(hass, learned, tap, 2, 5)
    m = learned.runtime_data
    for i in range(1600):
        m.leaks.add(1_700_000_000 + i * 5, m.litres + i * 0.4)
    await run(hass, learned, tap, 1, 5)
    leak = value(hass, learned, "leak", "binary_sensor")
    assert leak.state == "on" and leak.attributes["signs"] == ["runs_long"] and leak.attributes["litres_an_hour"] == pytest.approx(288, rel=0.02)
