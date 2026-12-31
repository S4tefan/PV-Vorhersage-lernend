"""Die Sensoren."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo

from . import DOMAIN, Runtime

SENSORS = {"heute": ("Heute", "mdi:solar-power"), "rest": ("Rest heute", "mdi:weather-sunset-down"), "morgen": ("Morgen", "mdi:solar-power-variant"), "abweichung": ("Abweichung pro Tag", "mdi:target")}


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: Any) -> None:
    new = [PvSensor(entry, k, *v) for k, v in SENSORS.items()]
    names = entry.runtime_data.names
    if len(names) > 1:  # zum Vergleich jede Vorhersage für sich
        new += [PvSensor(entry, f"{k}_{s}", f"{SENSORS[k][0]} {n}", SENSORS[k][1]) for s, n in names.items() for k in ("heute", "morgen", "abweichung")]
    async_add_entities(new)


class PvSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 1
    _unrecorded_attributes = frozenset({"stunden_wh", "verlauf"})

    def __init__(self, entry: ConfigEntry, key: str, name: str, icon: str) -> None:
        self.runtime: Runtime = entry.runtime_data
        self.key = key
        self._attr_name, self._attr_icon = name, icon
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        if not key.startswith("abweichung"):
            self._attr_device_class = SensorDeviceClass.ENERGY
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="PV Vorhersage", entry_type=DeviceEntryType.SERVICE)

    async def async_added_to_hass(self) -> None:
        self.runtime.listeners.add(self.async_write_ha_state)
        self.async_on_remove(lambda: self.runtime.listeners.discard(self.async_write_ha_state))

    @property
    def available(self) -> bool:
        return self.key.startswith("abweichung") or self.native_value is not None

    @property
    def native_value(self) -> float | None:
        return self.runtime.values.get(self.key, (None, {}))[0]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.runtime.values.get(self.key, (None, {}))[1]
