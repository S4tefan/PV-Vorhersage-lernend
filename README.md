# PV Vorhersage lernend, Version 1.2.0

Vergleicht jede Stunde, was eine oder zwei Vorhersagen gesagt haben und was wirklich kam, und korrigiert damit die nächsten Vorhersagen. Schaltet nichts.

## Installieren über HACS
1. HACS → ⋮ → Benutzerdefinierte Repositories → `https://github.com/S4tefan/PV-Vorhersage-lernend` eintragen, Typ „Integration“.
2. „PV Vorhersage lernend“ herunterladen und Home Assistant neu starten.
3. Weiter wie unten ab Schritt 3.

## Installieren von Hand
1. Ordner `pv_vorhersage` nach `config/custom_components/` kopieren.
2. Home Assistant neu starten.
3. Einstellungen → Geräte und Dienste → Integration hinzufügen → „PV Vorhersage lernend“.
4. Den Sensor für die wirkliche PV-Leistung auswählen. Die Vorhersage-Sensoren von Open-Meteo sind meist schon eingetragen.

## Umstieg von einer älteren Version
Neue Version über HACS laden oder den Ordner tauschen, neu starten, dann beim Eintrag „PV Vorhersage“ im Menü ⋮ „Neu konfigurieren“ öffnen und absenden. Tageszähler und zweite Vorhersage (pvnode) sind dort meist schon vorgeschlagen. Nicht löschen, dann bleibt das Gelernte erhalten.

## Sensoren
- **Heute:** gelernte Vorhersage für den ganzen Tag. In den Attributen stehen der Vergleich der Vorhersagen, das bisher wirklich Erzeugte und die Werte je Stunde.
- **Rest heute:** was heute noch kommt.
- **Morgen:** gelernte Vorhersage für morgen.
- **Abweichung pro Tag:** wie weit die gelernte Vorhersage vom Morgen im Schnitt daneben lag, dazu im Vergleich ohne Lernen. Gibt es ab dem ersten ganz gemessenen Tag.

Mit zwei Vorhersagen gibt es „Heute“, „Morgen“ und „Abweichung pro Tag“ zusätzlich für jede einzeln.

## Tageszähler
Freiwillig. Ist ein Zähler in kWh eingetragen, kommt „wirklich erzeugt“ für den Vergleich pro Tag von ihm, ab dem ersten ganzen Tag. Er darf um Mitternacht auf 0 gehen oder immer weiterzählen. Gelernt wird je Stunde weiter mit der Leistung.

## Zwei Vorhersagen
Jede lernt für sich. Zusammengerechnet zählt je Stunde die mehr, die zuletzt besser getroffen hat. Am Anfang zählen beide gleich viel. Fällt eine aus, rechnet die andere allein weiter. Für die Abweichung zählen nur Tage, an denen beide da waren.

## Wie gelernt wird
Jede Stunde des Tages lernt für sich, so werden Schatten am Vormittag erkannt. Tage mit ähnlicher Vorhersage und jüngere Tage zählen mehr. Gerechnet wird mit den letzten 60 Tagen.
