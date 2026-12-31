"""Einrichtung: drei Sensoren auswählen, der Rest ist freiwillig."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers import selector as sel

from . import DOMAIN, is_curve

_SENSOR = sel.EntitySelector(sel.EntitySelectorConfig(domain=["sensor"]))


class PvConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def _guess(self) -> dict[str, str]:
        """Passende Vorhersage-Sensoren vorschlagen."""
        out: dict[str, str] = {}
        for s in self.hass.states.async_all("sensor"):
            e = s.entity_id
            if isinstance(s.attributes.get("wh_period"), dict):
                if e.endswith("_today"):
                    out.setdefault("today", e)
                elif e.endswith("_tomorrow"):
                    out.setdefault("tomorrow", e)
        if "today" in out and self.hass.states.get(p := out["today"].replace("energy_production_today", "power_production_now")) is not None and p != out["today"]:
            out["power"] = p
        # Zweite Vorhersage, etwa pvnode: die gesamte Leistung, nicht Mindest-, Höchst- oder Teilwerte
        if e := next((s.entity_id for s in self.hass.states.async_all("sensor") if s.entity_id.endswith("_today_production") and s.attributes.get("unit_of_measurement") == "kWh"), None):
            out["meter"] = e
        curves = [s.entity_id for s in self.hass.states.async_all("sensor") if is_curve(s) and not s.entity_id.endswith(("_min", "_max")) and "clearsky" not in s.entity_id]
        if curves:
            out["second"] = min(curves, key=len)
        return out

    def _check(self, u: dict[str, Any]) -> dict[str, str]:
        err: dict[str, str] = {}
        get = self.hass.states.get
        for k in ("today", "tomorrow"):
            if (s := get(u[k])) is None or not isinstance(s.attributes.get("wh_period"), dict):
                err[k] = "no_hours"
        if u["today"] == u["tomorrow"]:
            err["tomorrow"] = "same"
        if u.get("second") and not is_curve(get(u["second"])):
            err["second"] = "no_curve"
        if u.get("meter") and ((s := get(u["meter"])) is None or s.attributes.get("unit_of_measurement") not in ("Wh", "kWh", "MWh")):
            err["meter"] = "no_energy"
        for k in ("pv", "power"):
            if u.get(k) and ((s := get(u[k])) is None or s.attributes.get("unit_of_measurement") not in ("W", "kW", "MW")):
                err[k] = "no_power"
        return err

    def _form(self, step: str, now: dict[str, Any], errors: dict[str, str]) -> ConfigFlowResult:
        req = lambda k: vol.Required(k, default=now[k]) if now.get(k) else vol.Required(k)  # noqa: E731
        opt = lambda k: vol.Optional(k, description={"suggested_value": now[k]}) if now.get(k) else vol.Optional(k)  # noqa: E731
        return self.async_show_form(step_id=step, errors=errors, data_schema=vol.Schema({req("pv"): _SENSOR, opt("meter"): _SENSOR, req("today"): _SENSOR, req("tomorrow"): _SENSOR, opt("power"): _SENSOR, opt("second"): _SENSOR}))

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = self._check(user_input) if user_input else {}
        if user_input and not errors:
            return self.async_create_entry(title="PV Vorhersage", data=user_input)
        return self._form("user", user_input or self._guess(), errors)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        errors = self._check(user_input) if user_input else {}
        if user_input and not errors:
            return self.async_update_reload_and_abort(entry, data=user_input)
        return self._form("reconfigure", user_input or {**{k: v for k, v in self._guess().items() if k in ("second", "meter")}, **entry.data}, errors)
