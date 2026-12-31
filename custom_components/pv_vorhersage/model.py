"""Lernen: Was wurde je Stunde vorhergesagt, was kam wirklich? Ohne Home Assistant, Energie in Wh.

Jede Vorhersage („a“ und „b“) lernt für sich. Zusammen zählt je Stunde die mehr, die zuletzt besser getroffen hat.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Any

KEEP_DAYS = 90
LEARN_DAYS = 60
HALF_LIFE = 30  # Tage; ältere Tage zählen weniger, weil sich Sonnenstand und Schatten ändern
WIDTH = 0.6  # wie ähnlich die Vorhersage sein muss, damit ein Tag viel zählt
TRUST = 1.0  # Gewicht der ursprünglichen Vorhersage, entspricht einem Tag
FAIR = 4.0  # so viele Vergleiche lang zählen beide Vorhersagen noch fast gleich viel
Plans = dict[str, dict[int, float]]  # je Vorhersage: Stunde -> Wh


class Model:
    """`hours`: je Vorhersage, Tag und Stunde [vorhergesagt, wirklich, gelernt]. `days`: der Vergleich pro Tag."""

    def __init__(self, saved: dict[str, Any] | None = None) -> None:
        saved = saved or {}
        if saved and saved.get("v") != 2:  # Version 1.0 kannte nur eine Vorhersage; die Lernstunden bleiben erhalten
            saved = {"hours": {"a": saved.get("hours") or {}}}
        self.hours: dict[str, dict[str, dict[str, list[float]]]] = saved.get("hours") or {}
        self.days: dict[str, dict[str, Any]] = saved.get("days") or {}
        self.open: dict[str, Any] = saved.get("open") or {}  # laufende Stunde
        self.today: dict[str, Any] = saved.get("today") or {}  # laufender Tag
        self.meter: dict[str, Any] = saved.get("meter") or {}  # Zählerstand: zuletzt, wann, heute gezählt
        self._memo: dict[Any, Any] = {}  # Zwischenergebnisse, gültig bis zur nächsten gelernten Stunde

    def save(self) -> dict[str, Any]:
        return {"v": 2, "hours": self.hours, "days": self.days, "open": self.open, "today": self.today, "meter": self.meter}

    def count(self, key: str) -> int:
        return len(self.hours.get(key, {}))

    # --- Vorhersagen ---------------------------------------------------------------

    def learned(self, key: str, day: date, hour: int, wh: float) -> float:
        """Vorhersage einer Stunde, korrigiert mit den Erfahrungen aus derselben Stunde. Ähnliche und jüngere Tage zählen mehr."""
        if wh <= 0:
            return 0.0
        if (at := (key, day, hour, wh)) not in self._memo:
            self._memo[at] = self._learn(key, day, hour, wh)
        return self._memo[at]

    def _learn(self, key: str, day: date, hour: int, wh: float) -> float:
        n = said = real = 0.0
        for d, hours in self.hours.get(key, {}).items():
            age = (day - date.fromisoformat(d)).days
            if (x := hours.get(str(hour))) is None or not 0 <= age <= LEARN_DAYS:
                continue
            near = (math.log(x[0] + 100) - math.log(wh + 100)) / WIDTH
            w = math.exp(-near * near / 2) * 0.5 ** (age / HALF_LIFE)
            n += w
            said += w * x[0]
            real += w * x[1]
        if n < 1e-6:
            return wh
        return (TRUST * wh + n * wh * (real + 50 * n) / (said + 50 * n)) / (TRUST + n)

    def shares(self, day: date, hour: int, keys: list[str]) -> dict[str, float]:
        """Anteile der Vorhersagen in dieser Stunde, aus den Fehlern in Stunden, zu denen alle etwas gesagt haben."""
        if len(keys) < 2:
            return dict.fromkeys(keys, 1.0)
        if (at := (day, hour, *keys)) not in self._memo:
            self._memo[at] = self._weigh(day, hour, keys)
        return self._memo[at]

    def _weigh(self, day: date, hour: int, keys: list[str]) -> dict[str, float]:
        n, bad = 0.0, dict.fromkeys(keys, 0.0)
        for d, hours in self.hours.get(keys[0], {}).items():
            age = (day - date.fromisoformat(d)).days
            if not 0 <= age <= LEARN_DAYS:
                continue
            for h in (hour - 1, hour, hour + 1):
                rows = [self.hours.get(k, {}).get(d, {}).get(str(h)) for k in keys]
                if h not in range(24) or str(h) not in hours or any(r is None or len(r) < 3 for r in rows):
                    continue
                w = (1.0 if h == hour else 0.3) * 0.5 ** (age / (HALF_LIFE / 2))
                n += w
                for k, r in zip(keys, rows, strict=True):
                    bad[k] += w * (r[2] - r[1]) ** 2  # type: ignore[index]
        start = FAIR * (sum(bad.values()) / len(keys) / n if n else 1.0) + 1.0
        rate = {k: 1 / (bad[k] + start) for k in keys}
        return {k: r / sum(rate.values()) for k, r in rate.items()}

    def mix(self, day: date, hour: int, values: dict[str, float]) -> float:
        return sum(s * values[k] for k, s in self.shares(day, hour, list(values)).items())

    def curves(self, day: date, plans: Plans, now: datetime | None = None) -> dict[str, dict[int, float]]:
        """Gelernte Werte je Stunde für jede Vorhersage und „mix“. Heute bleiben begonnene Stunden, wie sie vorhergesagt waren."""
        fixed = self.today.get("fixed", {}) if now and self.today.get("day") == day.isoformat() else {}
        out: dict[str, dict[int, float]] = {k: {} for k in (*plans, "mix")}
        for h in range(24):
            f = fixed.get(str(h), {}) if now and h <= now.hour else {}
            got = {k: f[k][1] if k in f else self.learned(k, day, h, p[h]) for k, p in plans.items() if h in p}
            for k, v in got.items():
                out[k][h] = v
            if got:
                out["mix"][h] = self.mix(day, h, got)
        return out

    # --- Messen --------------------------------------------------------------------

    def add(self, key: str, day: str, hour: int, said: float, real: float, learned: float | None = None) -> None:
        """Eine abgeschlossene Stunde merken. Nachtstunden bringen nichts."""
        self._memo.clear()
        mine = self.hours.setdefault(key, {})
        if said >= 20 or real >= 20:
            mine.setdefault(day, {})[str(hour)] = [round(x, 1) for x in (said, max(0.0, real), learned) if x is not None]
        for old in sorted(mine)[:-KEEP_DAYS]:
            del mine[old]

    def count_meter(self, now: datetime, wh: float | None) -> None:
        """Zähler mitlesen, egal ob er um Mitternacht auf 0 geht oder immer weiterzählt."""
        if wh is None:
            return
        day, stamp, m = now.date().isoformat(), now.timestamp(), self.meter
        if not m:
            self.meter = {"last": wh, "at": stamp, "day": day, "sum": 0.0, "whole": now.hour == 0}
            return
        fresh = m["day"] != day
        gap = (stamp - m["at"]) / 3600
        if fresh:
            m.update(day=day, sum=0.0, whole=True)
        if wh >= m["last"]:
            more = wh - m["last"]
            if fresh and gap > 1:  # stand über Mitternacht still: unklar, zu welchem Tag es gehört
                m["whole"], more = more < 100, 0.0
            elif more > 1000 + 60000 * gap:
                return  # unmöglicher Sprung
        elif fresh or now.hour < 2:
            more = wh  # neuer Tag, der Zähler hat bei 0 begonnen
        else:
            return  # untertags kurz auf 0: ein Aussetzer
        m.update(last=wh, at=stamp, sum=m["sum"] + more)

    def _metered(self, day: str) -> float | None:
        """Vom Zähler für diesen Tag, None wenn er nicht den ganzen Tag dabei war."""
        m = self.meter
        return m["sum"] if m and m["day"] == day and m["whole"] else None

    def step(self, now: datetime, watt: float | None, plans: Plans, names: list[str], meter: float | None = None) -> None:
        """Einmal pro Minute. `watt`: PV-Leistung jetzt, `meter`: Zählerstand in Wh, `plans`: Vorhersagen für heute, `names`: alle eingerichteten."""
        day, hour, stamp = now.date().isoformat(), now.hour, now.timestamp()
        o, t = self.open, self.today
        dt = stamp - o["at"] if o and 0 < stamp - o["at"] <= 180 else 0.0
        same = bool(o) and o["day"] == day and o["hour"] == hour
        into = 0.0 if same else min(dt, now.minute * 60 + now.second)  # die Minute über die volle Stunde hinweg aufteilen
        if dt and watt is not None:
            o["wh"] += watt * (dt - into) / 3600
            o["sec"] += dt - into
        if not same:
            if o:
                self._close_hour()
            if t and t["day"] != day:
                self._close_day()
            on = watt is not None
            self.open = o = {"day": day, "hour": hour, "at": stamp, "wh": watt * into / 3600 if on else 0.0, "sec": into if on else 0.0, "said": {}}  # type: ignore[operator]
        if not self.today or self.today["day"] != day:
            self.today = {"day": day, "wh": 0.0, "sec": 0.0, "fixed": {}, "morning": None}
        t = self.today
        o["at"] = stamp
        self.count_meter(now, meter)
        if len(self._memo) > 2000:
            self._memo.clear()
        for k, p in plans.items():
            if k not in o["said"]:  # zählt so, wie es am Beginn der Stunde vorhergesagt war
                said = p.get(hour, 0.0)
                o["said"][k] = [round(said, 1), round(self.learned(k, now.date(), hour, said), 1)]
                t["fixed"].setdefault(str(hour), {})[k] = o["said"][k]
        # Vorhersage vom Morgen für den Vergleich am Abend; bis 7 Uhr wird auf alle gewartet
        if t["morning"] is None and plans and 5 <= hour < 9 and (hour >= 7 or all(n in plans for n in names)):
            c = self.curves(now.date(), plans, now)
            t["morning"] = {"mix": round(sum(c["mix"].values()), 1), **{k: [round(sum(p.values()), 1), round(sum(c[k].values()), 1)] for k, p in plans.items()}}

    def _close_hour(self) -> None:
        o, t = self.open, self.today
        full = o["sec"] >= 3300  # fast vollständig gemessen; kurze Lücken werden ausgeglichen
        real = o["wh"] * 3600 / o["sec"] if full else o["wh"]
        if t and t["day"] == o["day"]:
            t["wh"] += real
            t["sec"] += o["sec"]
        if full:
            for k, (said, learned) in o["said"].items():
                self.add(k, o["day"], o["hour"], said, real, learned)

    def _close_day(self) -> None:
        t = self.today
        real = self._metered(t["day"])
        if t["morning"] and (real is not None or t["sec"] >= 22 * 3600):
            self.days[t["day"]] = {**t["morning"], "real": round(t["wh"] if real is None else real, 1)}
            for old in sorted(self.days)[:-KEEP_DAYS]:
                del self.days[old]

    # --- Auswertung ----------------------------------------------------------------

    def real(self, now: datetime) -> float:
        """Heute wirklich erzeugt, bis jetzt."""
        day = now.date().isoformat()
        if (counted := self._metered(day)) is not None:
            return counted
        return (self.today["wh"] if self.today.get("day") == day else 0.0) + (self.open["wh"] if self.open.get("day") == day else 0.0)

    def error(self, names: list[str], n: int = 14) -> dict[str, Any] | None:
        """Mittlere Abweichung pro Tag. Verglichen werden nur Tage, an denen alle Vorhersagen da waren."""
        last = [self.days[d] for d in sorted(self.days) if all(k in self.days[d] for k in names)][-n:]
        if not last:
            return None
        mean = lambda f: sum(abs(f(x) - x["real"]) for x in last) / len(last)  # noqa: E731
        return {"days": len(last), "mix": mean(lambda x: x["mix"]), **{k: (mean(lambda x, k=k: x[k][0]), mean(lambda x, k=k: x[k][1])) for k in names}}

    def import_hours(self, key: str, rows: dict[datetime, tuple[float, float]], now: datetime) -> int:
        """Fehlende Stunden aus dem Verlauf nachtragen: {Beginn: (vorhergesagt, wirklich)}."""
        n = 0
        for t, (said, real) in rows.items():
            day = t.date().isoformat()
            if t + timedelta(hours=1) <= now and str(t.hour) not in self.hours.get(key, {}).get(day, {}) and (said >= 20 or real >= 20):
                self.add(key, day, t.hour, said, real)
                n += 1
        return n
