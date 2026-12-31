"""PV-Vorhersage, die lernt: vergleicht jede Stunde bis zu zwei Vorhersagen mit der wirklichen Erzeugung."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
import logging
import math
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .model import Model

DOMAIN = "pv_vorhersage"
PLATFORMS = ["sensor"]
BRANDS = {"open_meteo_solar_forecast": "Open-Meteo", "pvnode": "pvnode", "forecast_solar": "Forecast.Solar"}
_LOGGER = logging.getLogger(__name__)


def watts(state: Any) -> float | None:
    """Leistung in W, None ohne gültigen Wert."""
    try:
        v = float(state.state)
    except (AttributeError, TypeError, ValueError):
        return None
    return max(0.0, v) * {"kW": 1e3, "MW": 1e6}.get(state.attributes.get("unit_of_measurement"), 1) if math.isfinite(v) else None


def energy(state: Any) -> float | None:
    """Zählerstand in Wh, None ohne gültigen Wert."""
    try:
        v = float(state.state)
    except (AttributeError, TypeError, ValueError):
        return None
    return v * {"kWh": 1e3, "MWh": 1e6}.get(state.attributes.get("unit_of_measurement"), 1) if math.isfinite(v) and v >= 0 else None


def hourly(state: Any, day: Any) -> dict[int, float] | None:
    """Vorhersage je Stunde in Wh für den gefragten Tag.

    Versteht `wh_period` (Beginn: Wh, etwa Open-Meteo) und `forecast` (Liste mit `datetime` und `watts`, etwa pvnode).
    """
    if state is None or state.state in ("unavailable", "unknown"):
        return None
    rows: list[tuple[datetime, float]] = []
    if isinstance(raw := state.attributes.get("wh_period"), dict):
        rows = [(t, float(v)) for k, v in raw.items() if (t := _time(k)) and isinstance(v, (int, float))]
    elif is_curve(state):
        pts = sorted((t, float(x["watts"])) for x in state.attributes["forecast"] if (t := _time(x.get("datetime"))) and isinstance(x.get("watts"), (int, float)))
        for i, (t, w) in enumerate(pts):
            step = (pts[i + 1][0] - t).total_seconds() / 3600 if i + 1 < len(pts) else 0.25
            rows.append((t, w * min(1.0, step)))
    out: dict[int, float] = {}
    for t, wh in rows:
        if t.date() == day and math.isfinite(wh):
            out[t.hour] = out.get(t.hour, 0.0) + max(0.0, wh)
    return out or None


def is_curve(state: Any) -> bool:
    """Liefert der Sensor eine Liste mit Zeit und Leistung?"""
    f = state.attributes.get("forecast") if state is not None else None
    return isinstance(f, (list, tuple)) and bool(f) and isinstance(f[0], dict) and "watts" in f[0] and "datetime" in f[0]


def _time(raw: Any) -> datetime | None:
    t = raw if isinstance(raw, datetime) else dt_util.parse_datetime(str(raw))
    return dt_util.as_local(t) if t else None


class Runtime:
    """Liest einmal pro Minute und rechnet die Werte für die Sensoren."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.cfg = hass, entry.data
        # „a“ hat je einen Sensor für heute und morgen, „b“ einen für beides
        self.sources = {"a": (self.cfg["today"], self.cfg["tomorrow"], self.cfg.get("power"))}
        if second := self.cfg.get("second"):
            self.sources["b"] = (second, second, second)
        reg = er.async_get(hass)
        self.names: dict[str, str] = {}
        for i, (k, v) in enumerate(self.sources.items(), 1):
            e = reg.async_get(v[0])
            name = BRANDS.get(e.platform if e else "", f"Vorhersage {i}")
            self.names[k] = name if name not in self.names.values() else f"{name} {i}"
        self.store: Store[dict[str, Any]] = Store(hass, 1, DOMAIN)
        self.model = Model()
        self.listeners: set[Callable[[], None]] = set()
        self.values: dict[str, tuple[float | None, dict[str, Any]]] = {}
        self._saved = 0.0

    def _watt(self) -> float | None:
        w = watts(self.hass.states.get(self.cfg["pv"]))
        if w is None and (sun := self.hass.states.get("sun.sun")) is not None and sun.state == "below_horizon":
            return 0.0  # nachts melden sich manche Wechselrichter ab
        return w

    @callback
    def async_step(self, _: datetime | None = None) -> None:
        now, m, get, all_ = dt_util.now(), self.model, self.hass.states.get, list(self.sources)
        days = now.date(), now.date() + timedelta(days=1)
        plans, after = ({k: p for k, s in self.sources.items() if (p := hourly(get(s[i]), days[i]))} for i in (0, 1))
        m.step(now, self._watt(), plans, all_, energy(get(self.cfg["meter"])) if self.cfg.get("meter") else None)
        kwh = lambda wh: round(wh / 1000, 2)  # noqa: E731
        hours = lambda c: {f"{h:02d}:00": round(w) for h, w in sorted(c.items()) if w >= 1}  # noqa: E731
        v: dict[str, tuple[float | None, dict[str, Any]]] = {}

        def compare(day: Any, p: dict[str, dict[int, float]], c: dict[str, dict[int, float]]) -> dict[str, Any]:
            """Vergleich der Vorhersagen, dazu ihr Anteil an der gemeinsamen."""
            part, total = dict.fromkeys(p, 0.0), sum(c["mix"].values())
            for h, w in c["mix"].items():
                for k, x in m.shares(day, h, [k for k in p if h in c[k]]).items():
                    part[k] += x * w
            return {"vergleich": {self.names[k]: {"gelernt_kwh": kwh(sum(c[k].values())), "ohne_lernen_kwh": kwh(sum(p[k].values())), "anteil_prozent": round(100 * part[k] / total) if total else None, "gelernte_tage": m.count(k)} for k in p}}

        if plans:
            c = m.curves(days[0], plans, now)
            left = 1 - (now.minute * 60 + now.second) / 3600
            v["heute"] = kwh(sum(c["mix"].values())), {"wirklich_bisher_kwh": kwh(m.real(now)), **compare(days[0], plans, c), "stunden_wh": {"gemeinsam": hours(c["mix"]), **{self.names[k]: hours(c[k]) for k in plans}}}
            v["rest"] = kwh(sum(w * (left if h == now.hour else 1) for h, w in c["mix"].items() if h >= now.hour)), {}
            for k in plans:
                v["heute_" + k] = kwh(sum(c[k].values())), {"ohne_lernen_kwh": kwh(sum(plans[k].values())), "gelernte_tage": m.count(k)}
        if after:
            c = m.curves(days[1], after)
            v["morgen"] = kwh(sum(c["mix"].values())), {**compare(days[1], after, c), "stunden_wh": {"gemeinsam": hours(c["mix"]), **{self.names[k]: hours(c[k]) for k in after}}}
            for k in after:
                v["morgen_" + k] = kwh(sum(c[k].values())), {"ohne_lernen_kwh": kwh(sum(after[k].values()))}
        if e := m.error(all_):
            v["abweichung"] = kwh(e["mix"]), {"tage": e["days"], "verlauf": [
                {"tag": d, "wirklich_kwh": kwh(x["real"]), "gemeinsam_kwh": kwh(x["mix"]), **{self.names[k]: kwh(x[k][1]) for k in all_ if k in x}} for d, x in sorted(m.days.items())[-14:]]}
            for k in all_:
                v["abweichung_" + k] = kwh(e[k][1]), {"ohne_lernen_kwh": kwh(e[k][0]), "tage": e["days"]}
        self.values = v
        for update in list(self.listeners):
            update()
        if now.timestamp() - self._saved > 600:
            self._saved = now.timestamp()
            self.store.async_delay_save(m.save, 1)

    async def async_import(self, _: datetime | None = None) -> None:
        """Fehlende Stunden, etwa nach einem Neustart, aus den Statistiken von Home Assistant nachtragen."""
        pv, said = self.cfg["pv"], {k: s[2] for k, s in self.sources.items() if s[2]}
        if not said or "recorder" not in self.hass.config.components:
            return
        try:
            from homeassistant.components.recorder.statistics import statistics_during_period  # noqa: PLC0415
            from homeassistant.helpers.recorder import get_instance  # noqa: PLC0415

            now = dt_util.now()
            raw = await get_instance(self.hass).async_add_executor_job(
                statistics_during_period, self.hass, dt_util.start_of_local_day() - timedelta(days=60), None, {pv, *said.values()}, "hour", {"power": "W"}, {"mean"})
            mean = lambda e: {dt_util.as_local(dt_util.utc_from_timestamp(r["start"])): r["mean"] for r in raw.get(e, []) if r.get("mean") is not None}  # noqa: E731
            real, count = mean(pv), 0
            for k, entity in said.items():
                a = mean(entity)
                # Die erste Stunde einer Vorhersage war oft nicht ganz aufgezeichnet
                count += self.model.import_hours(k, {t: (a[t], max(0.0, real[t])) for t in sorted(a)[1:] if t in real}, now)
        except Exception:
            _LOGGER.warning("Verlauf nicht lesbar, das Lernen beginnt von vorne", exc_info=True)
            return
        if count:
            self.store.async_delay_save(self.model.save, 1)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    runtime = entry.runtime_data = Runtime(hass, entry)
    runtime.model = Model(await runtime.store.async_load())
    runtime.async_step()

    async def _started(_: HomeAssistant) -> None:
        await runtime.async_import()
        runtime.async_step()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(async_at_started(hass, _started))
    entry.async_on_unload(async_track_time_interval(hass, runtime.async_step, timedelta(minutes=1)))
    entry.async_on_unload(async_track_time_interval(hass, runtime.async_import, timedelta(hours=6)))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    if ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.store.async_save(entry.runtime_data.model.save())
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await Store(hass, 1, DOMAIN).async_remove()
