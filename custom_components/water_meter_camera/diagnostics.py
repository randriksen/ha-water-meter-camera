"""What to attach to a bug report. Holds no pictures, no addresses and nothing about when water was used."""
from .const import CONF_LITRES, CONF_LOG, CONF_MODEL, CONF_WHEELS


async def async_get_config_entry_diagnostics(hass, entry) -> dict:
    meter = entry.runtime_data
    return {
        "model": entry.data[CONF_MODEL],
        "litres_per_turn": entry.data[CONF_LITRES],
        "log_uses": entry.options.get(CONF_LOG, False),
        "pointer_seen": meter.watching,
        "camera_moved": meter.reader.moved,
        "wheels": {k: wheels[k] for k in ("first", "angle", "step", "tall", "sign", "kind", "decimals", "clear")} if (wheels := entry.data.get(CONF_WHEELS)) else None,
        "score": round(meter.score, 3),
    }
