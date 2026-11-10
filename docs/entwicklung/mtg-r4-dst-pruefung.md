# R4: fokussierte Prüfung der DST-Testbefunde

Stand: 10.11.2026. Lokale Nachprüfung durch GPT-6.1 Sol, ausschließlich
`tests-2/AS-001` und `tests-2/AS-002` der R4-Serie. Ausgangscommit:
`f8c9cd331c878a93b8b685f29e195e776885ace2`.
Keine Produktionsänderung, kein externer Review, kein HA-/Hostzugriff und keine
Serienabnahme. Der öffentliche Bericht ist ohne private Reviewdateien verständlich.

## Konsolidiertes Ergebnis

| Befund | Ergebnis | Maßnahme |
| --- | --- | --- |
| AS-001: `_daylight_windows(...)[1]` verursache IndexError/falsches Segment | Widerlegt für sämtliche sechs parametrisierten Fälle mit echtem pvlib | `tests/test_damping.py` unverändert erhalten |
| AS-002: 09:14/09:16 CEST überquere die Frühjahrslücke | Bestätigte Nachweislücke, kein belegter Produktionsfehler | Tatsächlichen Sprung 01:50 CET → 03:10 CEST ergänzen; vorhandene Tageslicht- und Herbstabdeckung erhalten |

## AS-001: echte SPA-Fenster statt Schlussfolgerung aus Mocks

Der reale Helfer erstellt SPA-Ereignisse für **drei** benachbarte zivile
Mittage (`offset=-1,0,1`), nicht ausschließlich für einen Tag. Der analytische
Einfenster-Mock und die leere polare Rückgabe beschreiben andere Fälle.
Ein direkter Aufruf des unveränderten Helfers ergab in allen folgenden Fällen
genau drei gültige Paare; `[1]` ist jeweils das mittlere Paar. Zeiten hier UTC,
auf Sekunden gekürzt (die Berechnung erhält Mikrosekunden):

| Datum | Breite/Länge, Zone | Anzahl | Aufgang `[1]` | Untergang `[1]` |
| --- | --- | --- | --- | --- |
| 29.03.2026 | 52/13, Europe/Berlin | 3 | 29.03. 04:50:03 | 29.03. 17:36:29 |
| 29.03.2026 | 0/179, UTC | 3 | 28.03. 18:05:19 | 29.03. 06:12:08 |
| 29.03.2026 | 0/−179, UTC | 3 | 28.03. 17:57:19 | 29.03. 06:04:08 |
| 25.10.2026 | 52/13, Europe/Berlin | 3 | 25.10. 05:50:07 | 25.10. 15:53:14 |
| 25.10.2026 | 0/179, UTC | 3 | 25.10. 17:44:38 | 26.10. 05:51:30 |
| 25.10.2026 | 0/−179, UTC | 3 | 25.10. 17:36:38 | 26.10. 05:43:30 |

Die ±179°-Fälle verwenden absichtlich UTC statt einer zur Länge passenden
Zivilzone: Ein Sonnentag überquert dort UTC-Mitternacht. Ein erzwungenes
Aufgangsdatum gleich dem Abfragedatum wäre kein korrekter Ersatzvertrag.
Die sechs ursprünglichen Tests bestehen einschließlich Dauergrenzen sowie
Dämpfungsfaktoren 0,6/1/0,4 an Aufgang/Mitte/Untergang. Keine vorsorgliche
Indexänderung nötig. Das widerlegt die konkrete Behauptung; es ist kein Beweis
für sämtliche Orte/Jahreszeiten oder astronomische Messgenauigkeit.

## AS-002: tatsächliche Frühjahrslücke und Nachtgeometrie

Die bisherigen Zeiten 09:14/09:16 liegen beide in CEST. Diese gewöhnliche
Tageslicht-Viertelstundengrenze bleibt separat geprüft. Ergänzt wurden:

- 29.03.2026 01:50+01:00 = 00:50 UTC, Viertelstundenbeginn 00:45 UTC;
  03:10+02:00 = 01:10 UTC, Viertelstundenbeginn 01:00 UTC.
- Explizite UTC-Offsets und nur 20 Minuten tatsächliche Dauer über die Lücke.
- Reale, ungemockte `solar_position`-Ergebnisse (`SolarPosition`) identisch zur
  jeweiligen expliziten UTC-Darstellung. Die gemessenen Modellhöhen sind
  ungefähr −30,9835° und −29,3767°, die Azimute 28,6099° und 34,0790°.
  Breite Höhen-/Bewegungsgrenzen sichern Nacht und stetige Sonnenbewegung,
  ohne Mikropräzision als physische Wahrheit festzuschreiben.
- Negative Höhe ergibt keinen Schattenbin; Aufnahmen werden abgelehnt und
  kein Bin freigegeben. Eine Nachtprüfung erfindet keine Tageslicht-Lernprobe.
- Herbst `fold=0/1` weiterhin getrennt, zusätzlich mit exakten UTC-Beginnzeiten
  25.10.2026 00:00/01:00. Vorhandene Tageslicht-Freigabe an beiden
  Umstellungstagen und bestehende Viertelstunden-Deduplizierung bleiben erhalten.

## Ausgeführte Prüfungen und Bindung

Ausgeführt mit der eingerichteten Projektvenv, einer Python-Umgebung mit
pvlib 0.16.1, pandas 2.3.3 und Home Assistant 2026.10.4.
Äquivalente Aufrufe in einer gemäß Entwicklungsanleitung eingerichteten Venv:

```bash
.venv/bin/python -m pytest -q tests/test_damping.py tests/test_shading.py
.venv/bin/ruff check tests/test_damping.py tests/test_shading.py
```

Vor Änderung: **61 passed** (3,58 s). Nach Änderung: **61 passed** (3,17 s),
Ruff erfolgreich. Keine Skips; der native Setup-/Speichertest in
`test_damping.py` lief mit. Zusätzlich wurden alle sechs echten
`_daylight_windows`-Aufrufe und beide Nachtpositionen direkt ausgeführt.
Die vollständige Suite wurde in diesem fokussierten Auftrag nicht wiederholt;
eine berichtete frühere Gesamtsuite ersetzt diese konkrete Reproduktion nicht.

SHA256 des tatsächlich geprüften Umfangs:

| Datei | Ausgangsstand | Resultierender Stand |
| --- | --- | --- |
| `tests/test_damping.py` | `0cfce4a1c8de02dfc071616c1d178da02f2637aef3a8802f06432d4f9e878b34` | unverändert |
| `tests/test_shading.py` | `f21ac526436d2d25a61c1057e6bcdbf231923737d792dba7bed7825d6bf131d0` | `2e0fa1f65ea75a92a9aa545108950cea04ff23edea84f1c475c61fa223c729f4` |
| `custom_components/adaptive_solar/core/physics.py` | `f6f40b58b0e02eac60e4a2d2eeb531b0f5f05b70ab18ab36b1eabd0f003a9a61` | unverändert |
| `custom_components/adaptive_solar/core/shading.py` | `ce4279297148812f504913ecd843019082a13a496ee314bfdde580c4d8435cab` | unverändert |

Das lokal gelesene R4-Original `series-acceptance.json` hat SHA256
`730f1f035f9dbf08f23533a91dc6257e3c6e47f81c21dacd4b10a03781ccc931`;
das dort gebundene Serienmanifest
`67bc10e057d558f20b9750f10ba7858b77446accbb6b783ec70ad3e16e3e1298`.
Sein historisches `blocked_series` wird nicht umgeschrieben. Andere Befunde
sind außerhalb dieser Prüfung. Der neue Bericht dokumentiert ausschließlich
Testnachweise; bestehende Produkt-/Anwenderverträge benötigen dadurch keine
Änderung. Keine Aussage zur produktiven Stabilität, Lernfreigabe oder
Prognoseüberlegenheit gegenüber anderen Integrationen.
