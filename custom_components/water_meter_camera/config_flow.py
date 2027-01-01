"""Choose the camera, run the tap, and let the pointer be found."""
from __future__ import annotations

import asyncio
from datetime import timedelta
import logging
import re
import time

from aiohttp import web
import voluptuous as vol

from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntryState, ConfigFlow, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector
from homeassistant.util import slugify

from .appliances import how, suggest_name
from .const import (
    CONF_APPLIANCES,
    CONF_CAMERA,
    CONF_FORGET,
    CONF_LITRES,
    CONF_LOG,
    CONF_MODEL,
    CONF_PLACES,
    CONF_READING,
    CONF_WHEELS,
    DOMAIN,
    LEARN_SECONDS,
)
from .reader import MAX_PICTURES, LearnError, learn, learn_light, picture
from .reading import last_place, number_typed
from .source import TROUBLE, pictures
from .uses import FIXED
from .wheels import find, outline

_LOGGER = logging.getLogger(__name__)
PREVIEWS = f"{DOMAIN}_previews"
SPACING = LEARN_SECONDS / MAX_PICTURES
MAX_BYTES = 150_000_000  # of pictures in memory while learning

LITRES = vol.All(selector.NumberSelector(selector.NumberSelectorConfig(min=0.01, max=1000, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="L")), vol.Coerce(float), vol.Range(min=0.01))


class Preview(HomeAssistantView):
    """Shows what was found, only while the setup is open and only with a signed address."""

    url = f"/api/{DOMAIN}/preview/{{flow_id}}"
    name = f"api:{DOMAIN}:preview"

    async def get(self, request: web.Request, flow_id: str) -> web.Response:
        jpeg = request.app["hass"].data.get(PREVIEWS, {}).get(flow_id)
        if jpeg is None:
            raise web.HTTPNotFound
        return web.Response(body=jpeg, content_type="image/jpeg", headers={"Cache-Control": "no-store"})


class _Learns:
    """The steps that both the setup and the settings use."""

    _task: asyncio.Task | None = None
    _error: str | None = None
    _model: dict | None = None
    _how: dict
    _light = False
    _jpegs: list[bytes]
    _typed: dict | None = None
    _wheels: dict | None = None

    async def _collect(self, jpegs: list[bytes]) -> None:
        raise NotImplementedError

    async def _work(self) -> None:
        """Watch for a while, then look for the pointer."""
        jpegs: list[bytes] = []

        async def count() -> None:
            for i in range(LEARN_SECONDS):
                self.async_update_progress(0.6 * i / LEARN_SECONDS)
                await asyncio.sleep(1)

        bar = self.hass.async_create_task(count())
        try:
            async with asyncio.timeout(LEARN_SECONDS):
                await self._collect(jpegs)
        except TimeoutError:
            pass
        except TROUBLE as err:
            _LOGGER.warning("The camera gave no video (%s)", type(err).__name__)
        finally:
            bar.cancel()
        loop = self.hass.loop

        def step(part: float) -> None:
            loop.call_soon_threadsafe(self.async_update_progress, 0.6 + 0.4 * part)

        if self._light:
            self._model, self._how = await self.hass.async_add_executor_job(learn_light, self._model, jpegs)
        else:
            self._model, self._how = await self.hass.async_add_executor_job(learn, jpegs, step)
        self._jpegs = jpegs[-30:]
        self._show(await self.hass.async_add_executor_job(picture, self._model, jpegs[-1]))

    def _show(self, shown: bytes) -> None:
        if PREVIEWS not in self.hass.data:
            self.hass.data[PREVIEWS] = {}
            self.hass.http.register_view(Preview)
        self.hass.data[PREVIEWS][self.flow_id] = shown

    async def async_step_learn(self, user_input=None):
        if self._task is None:
            self._task = self.hass.async_create_task(self._work())
        if not self._task.done():
            return self.async_show_progress(step_id="learn", progress_action="learn", progress_task=self._task)
        task, self._task = self._task, None
        try:
            task.result()
        except LearnError as err:
            self._error = str(err)
            return self.async_show_progress_done(next_step_id="water")
        return self.async_show_progress_done(next_step_id="confirm")

    async def async_step_water(self, user_input=None):
        """Ask for the tap to be opened."""
        if user_input is not None:
            return await self.async_step_learn()
        errors = {"base": self._error} if self._error else {}
        self._error = None
        return self.async_show_form(step_id="water", data_schema=vol.Schema({}), errors=errors, description_placeholders={"seconds": str(LEARN_SECONDS)})

    async def async_step_wheels(self, user_input=None):
        """Ask what the number wheels show."""
        errors = {"base": self._error} if self._error else {}
        self._error = None
        if user_input is not None:
            number, decimals = "".join(user_input.get("number", "").split()), int(user_input["decimals"])
            good = re.fullmatch(r"[0-9]{3,10}\?{0,5}", number) and decimals < len(number)
            if not number or good and user_input.get("skip"):
                return self._done(number_typed(number, decimals, 0)[0] if number else None, None)
            if good:
                self._typed = {"number": number, "decimals": decimals}
                return await self.async_step_find()
            errors = {"number": "not_a_number"}
        schema = vol.Schema({
            vol.Optional("number"): str,
            vol.Required("decimals", default=0): selector.NumberSelector(selector.NumberSelectorConfig(min=0, max=5, step=1, mode=selector.NumberSelectorMode.BOX)),
            vol.Optional("skip", default=False): bool,
        })
        return self.async_show_form(step_id="wheels", data_schema=self.add_suggested_values_to_schema(schema, user_input or self._typed or {}), errors=errors)

    async def _look_for_wheels(self) -> None:
        loop = self.hass.loop

        def step(part: float) -> None:
            loop.call_soon_threadsafe(self.async_update_progress, part)

        jpegs = await self._few_pictures()
        wheels, own = await self.hass.async_add_executor_job(find, jpegs, self._typed["number"], self._typed["decimals"], step)
        self._wheels = {**wheels, "found": time.time(), "own": {str(k): (v * 100).round().astype(int).ravel().tolist() for k, v in own.items()}}
        self._show(await self.hass.async_add_executor_job(outline, wheels, jpegs[-1]))

    async def _few_pictures(self) -> list[bytes]:
        return self._jpegs

    async def async_step_find(self, user_input=None):
        if self._task is None:
            self._task = self.hass.async_create_task(self._look_for_wheels())
        if not self._task.done():
            return self.async_show_progress(step_id="find", progress_action="find", progress_task=self._task)
        task, self._task = self._task, None
        try:
            task.result()
        except LearnError as err:
            self._error = str(err)
            return self.async_show_progress_done(next_step_id="wheels")
        return self.async_show_progress_done(next_step_id="wheels_found")

    async def async_step_wheels_found(self, user_input=None):
        if user_input is not None:
            if user_input.get("again"):
                return await self.async_step_wheels()
            return self._done(None, self._wheels)
        clear = self._wheels["clear"]
        return self.async_show_form(step_id="wheels_found", data_schema=vol.Schema({vol.Optional("again", default=False): bool}),
                                    description_placeholders={"picture": self._address(), "clear": str(sum(clear)), "all": str(len(clear))})

    def _done(self, reading: float | None, wheels: dict | None):
        raise NotImplementedError

    def _address(self) -> str:
        return async_sign_path(self.hass, f"/api/{DOMAIN}/preview/{self.flow_id}", timedelta(minutes=30))

    def _found(self) -> dict[str, str]:
        return {"picture": self._address(), "turns": f"{self._how['turns']:.1f}", "score": f"{self._how['score'] * 100:.0f}"}

    @callback
    def async_remove(self) -> None:
        if self._task:
            self._task.cancel()
        self.hass.data.get(PREVIEWS, {}).pop(self.flow_id, None)


class Flow(_Learns, ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        return Options()

    async def _collect(self, jpegs: list[bytes]) -> None:
        last = 0.0
        async for jpeg in pictures(self.hass, self._data[CONF_CAMERA]):
            if (now := time.monotonic()) - last >= SPACING and len(jpegs) * len(jpeg) < MAX_BYTES:
                last = now
                jpegs.append(jpeg)

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            self._data = user_input
            return await self.async_step_water()
        schema = vol.Schema({
            vol.Required(CONF_CAMERA): selector.EntitySelector(selector.EntitySelectorConfig(domain="camera")),
            vol.Required(CONF_LITRES, default=1): LITRES,
        })
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_confirm(self, user_input=None):
        if user_input is not None:
            if user_input.get("again"):
                return await self.async_step_water()
            return await self.async_step_wheels()
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({vol.Optional("again", default=False): bool}), description_placeholders=self._found())

    def _done(self, reading, wheels):
        data = {**self._data, CONF_MODEL: self._model}
        if reading is not None:
            data[CONF_READING] = reading
        if wheels:
            data[CONF_WHEELS] = wheels
        return self.async_create_entry(title="Water meter", data=data)


class Options(_Learns, OptionsFlow):
    async def _collect(self, jpegs: list[bytes]) -> None:
        """Take the pictures the counter is already getting."""
        last = 0.0

        @callback
        def take(jpeg: bytes) -> None:
            nonlocal last
            if (now := time.monotonic()) - last >= SPACING and len(jpegs) * len(jpeg) < MAX_BYTES:
                last = now
                jpegs.append(jpeg)

        stop = self.config_entry.runtime_data.record(take)
        try:
            await asyncio.sleep(LEARN_SECONDS + 1)
        finally:
            stop()

    async def async_step_init(self, user_input=None):
        return self.async_show_menu(step_id="init", menu_options=["settings", "wheels", "light", "again"])

    async def async_step_again(self, user_input=None):
        return await self._start(light=False)

    async def async_step_light(self, user_input=None):
        return await self._start(light=True)

    async def _few_pictures(self) -> list[bytes]:
        """From the camera as it is now."""
        jpegs: list[bytes] = []
        if self.config_entry.state is ConfigEntryState.LOADED:
            stop = self.config_entry.runtime_data.record(jpegs.append)
            try:
                for _ in range(20):
                    await asyncio.sleep(1)
                    if len(jpegs) >= 30:
                        break
            finally:
                stop()
        return jpegs

    async def async_step_wheels(self, user_input=None):
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_running")
        return await super().async_step_wheels(user_input)

    def _done(self, reading, wheels):
        """Wheels that were found again start from where the pointer was learned."""
        meter = self.config_entry.runtime_data
        if reading is not None:
            meter.reading_.typed(reading, meter.litres, last_place(reading))
        data = {k: v for k, v in self.config_entry.data.items() if k != CONF_WHEELS}
        if wheels:
            data[CONF_WHEELS] = {**wheels, "first": [round(c - m, 1) for c, m in zip(wheels["first"], meter.reader.moved)]}
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)
        return self.async_create_entry(data=dict(self.config_entry.options))

    def _here(self) -> dict:
        """The model, where the camera sees the pointer now."""
        model = self.config_entry.data[CONF_MODEL]
        return {**model, "center": [round(c + m, 1) for c, m in zip(model["center"], self.config_entry.runtime_data.reader.moved)]}

    async def _start(self, light: bool):
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_running")
        self._light, self._model = light, self._here()
        return await self.async_step_water()

    async def async_step_confirm(self, user_input=None):
        if user_input is not None:
            if user_input.get("again"):
                self._model = self._here()
                return await self.async_step_water()
            data = {**self.config_entry.data, CONF_MODEL: self._model}
            moved = self.config_entry.runtime_data.reader.moved
            if not self._light:
                data.pop(CONF_WHEELS, None)  # the camera has moved, so they must be found again
            elif wheels := data.get(CONF_WHEELS):
                data[CONF_WHEELS] = {**wheels, "first": [round(c + m, 1) for c, m in zip(wheels["first"], moved)]}
            self.hass.config_entries.async_update_entry(self.config_entry, data=data)
            return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({vol.Optional("again", default=False): bool}), description_placeholders=self._found())

    async def async_step_settings(self, user_input=None):
        errors = {}
        if user_input is not None:
            places = [*dict.fromkeys(p.strip() for p in user_input.get(CONF_PLACES, []) if p.strip())]
            if _clash([*places, *FIXED]):
                errors[CONF_PLACES] = "name_taken"
            else:
                self._new = {**user_input, CONF_PLACES: places}
                if user_input.get(CONF_APPLIANCES):
                    return await self.async_step_names()
                return self._finish([])
        old = user_input or {**self.config_entry.options, CONF_LITRES: self.config_entry.data[CONF_LITRES],
                             CONF_APPLIANCES: [a["entity"] for a in self.config_entry.options.get(CONF_APPLIANCES, [])]}
        schema = vol.Schema({
            vol.Required(CONF_LITRES): LITRES,
            vol.Required(CONF_LOG, default=False): bool,
            vol.Optional(CONF_PLACES, default=["Toilet"]): selector.TextSelector(selector.TextSelectorConfig(multiple=True)),
            vol.Optional(CONF_APPLIANCES, default=[]): selector.EntitySelector(selector.EntitySelectorConfig(domain=["binary_sensor", "sensor", "switch", "valve"], multiple=True)),
            vol.Required(CONF_FORGET, default=True): bool,
        })
        return self.async_show_form(step_id="settings", data_schema=self.add_suggested_values_to_schema(schema, old), errors=errors)

    async def async_step_names(self, user_input=None):
        """What to call each appliance. The fields are named after the entities."""
        entities = [*dict.fromkeys(self._new[CONF_APPLIANCES])]
        errors = {}
        if user_input is not None:
            names = {e: user_input[e].strip() for e in entities}
            if not _clash([*names.values(), *self._new[CONF_PLACES], *FIXED]):
                return self._finish([{"entity": e, "name": names[e], "how": how(self.hass.states.get(e), e)} for e in entities])
            errors["base"] = "name_taken"
        old = {a["entity"]: a["name"] for a in self.config_entry.options.get(CONF_APPLIANCES, [])}
        schema = vol.Schema({vol.Required(e): str for e in entities})
        suggested = user_input or {e: old.get(e) or suggest_name(self.hass, e) for e in entities}
        return self.async_show_form(step_id="names", data_schema=self.add_suggested_values_to_schema(schema, suggested), errors=errors)

    def _finish(self, appliances: list[dict]):
        litres = self._new.pop(CONF_LITRES)
        if litres != self.config_entry.data[CONF_LITRES]:
            self.hass.config_entries.async_update_entry(self.config_entry, data={**self.config_entry.data, CONF_LITRES: litres})
        return self.async_create_entry(data={**self._new, CONF_APPLIANCES: appliances})


def _clash(names: list[str]) -> bool:
    """True when a name is empty, or two would get the same total."""
    return not all(names) or len({slugify(n) for n in names}) < len(names)
