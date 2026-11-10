# R5: Dauerabhängiges Lückenbudget für Endpunktfenster

Stand: 10.11.2026. Lokale Familienprüfung und minimale Korrektur zu
`selection-interfaces / AS-002`, Ausgangscommit
`81c1504fd78f4ed628eadce5f52591e11dfa6103`. Keine produktive Änderung,
Quellenqualifikation, externe Serienabnahme oder Aussage zur Prognosegüte.

## Befund und Gegenprobe

Der Befund ist bestätigt: `_endpoint_training` verwendete `can_follow` ohne
explizites Budget. Dessen Default von fünf Sekunden ist absolut; der bestehende
[Messvertrag](../technik/measurement-learning.md#kontinuität-und-begrenzte-zeitstempellücken)
fordert dagegen fünf Sekunden je Stunde ursprünglicher Zieldauer.
Endpunktfenster können bis 4500 Sekunden umfassen.

Die neuen Regressionen bilden ein 4200-Sekunden-Fenster aus ganzen nativen
Messstücken. Alle sechs Lücken liegen früh im Fenster, einzeln höchstens eine
Sekunde. Sowohl insgesamt 5,4 Sekunden als auch 5,8 Sekunden liegen unter dem
finalen Budget von `5 * 4200 / 3600 = 5,833…` Sekunden. Die alte Funktion
verliert diese Fenster; die Korrektur erhält sie einschließlich aller echten
Messendpunkte, Energiedeltas und Empfangszeiten.

Die Empfehlung, bereits beim Wachsen nach der momentanen Dauer zu skalieren,
wird ausdrücklich **nicht** übernommen. Sie würde die frühen Teilketten unter
einer Stunde strenger als bisher behandeln, obwohl das feste finale Fenster
zulässig ist. Eine separate lokale Mutationskontrolle reproduziert beide
falsch-negativen Entscheidungen dieser naiven Variante.

## Korrektur und erhaltene Grenzen

Nur die Endpunktfunktion in `custom_components/adaptive_solar/coordinator.py`
wurde geändert:

1. Beim Aufbau gilt höchstens das größtmögliche Endpunktbudget von
   `5 * 4500 / 3600 = 6,25` Sekunden. Die Einzellückengrenze von einer Sekunde
   sowie identische Kontinuitäts-/Quellenbindung bleiben unverändert.
2. Am **ersten** echten Endpunkt ab 3600 Sekunden wird der Kandidat verbraucht.
   Vor jeder Forecastprüfung muss seine gesamte Fehlzeit das Budget
   `5 * elapsed / 3600` erfüllen; über 4500 Sekunden bleibt er unzulässig.
3. Auch ein wegen Budget oder Forecast verworfenes finales Fenster wird nicht
   verlängert oder nach günstigen Forecastfehlern verschoben. Das nächste
   unabhängige Fenster beginnt erst mit dem nächsten Messstück.

Eine bereits beim Aufbau unmögliche Kette über 6,25 Sekunden darf weiterhin
rein zeitbasiert neu beginnen. Das ist keine nachträgliche Fehlerauswahl.
Ein expliziter Phasenwechsel, `boundary_reason`, widersprüchliches Original,
anderer Producer, andere Messquelle oder Generation bleibt eine Grenze.

Die Lücke bleibt **aus** Energie, Messdauer, Baselineintegration und Lerngewicht
ausgeschlossen. Zusätzliche zulässige Zeitstempeltoleranz erzeugt keine zusätzlichen
Messsekunden oder Energie. Originale werden nicht aufgeteilt, interpoliert,
gekappt oder verändert. Die native Restoreprüfung behält ihre eigenen
Herkunfts-/Plausibilitätsgates; Trackeranker werden nicht restauriert.

## Familienweite Triage

| Pfad | Prüfung und Ergebnis |
| --- | --- |
| `core/measurement.py::can_follow` | Default unverändert; Kontinuität und Einzellücke bleiben strikt. Kein allgemeiner Helper-Fix nötig. |
| `core/measurement.py::blocks` | Die ursprüngliche Zieldauer ist hier vorab bekannt; sein bereits skaliertes Budget bleibt unverändert. Der getrennte native Teil-Support ist keine Endpunktkontinuität. |
| `coordinator.py::_append_interval` / `expand_interval` | Koaleszierung bleibt exakt angrenzend, echte Teile und Quellenbindung bleiben erhalten. Keine Lückentoleranz in die Speicherung übernommen. |
| `MeasurementIndex` / Restore | Reale `observed_at`-Verfügbarkeit, spätere Widersprüche, Ganzstückausschluss und Phasen-/Quellenbindung bleiben wirksam. |
| Endpunkt-Forecastintegration | Gemeinsames Issue, Regime, Schattenphase, vollständige originale Forecastabdeckung und `source_partial_at_issue` bleiben unabhängig geprüft. |
| Nativer Coordinator / Learner | Restauriertes 4200-Sekunden-Fenster erreicht den echten `_async_update_data`-Aufrufer und Learner mit genau seinem gemessenen Support. Keine Wiederherstellung eines aktuellen Schattenfilters vor der chronologischen Aufteilung. |

## Ausgeführte Nachweise

Python 3.14.4, echtes HA Core 2026.10.4, Testplugin 0.13.375. Alle Providerzugriffe
der nativen Tests sind gemockt; keine produktiven HA-/Hostzustände wurden gelesen
oder geschrieben.

- **32 neue Verhaltenstests**, alle bestanden: 4200 Sekunden mit 5,4/5,8 Sekunden
  Fehlzeit; 5,84 Sekunden abgelehnt; exakt 4500 Sekunden mit 6,25 Sekunden
  angenommen; Budget-/Dauer-/Einzellückenüberschreitung abgelehnt; kürzere Fenster,
  volle Stunde, getrennte Phasen/Quellen/Generationen, verspätete Beobachtungen,
  Konflikte, inkompatible Forecasts, unveränderte Fensterpartitionierung, beide
  DST-Wechsel einschließlich beider Herbststunden, Ausgangskappen und Learnergates.
  Der native Store-/Restore-/Coordinator-Test prüft zusätzlich die unveränderte
  Energiebilanz und `accepted_unique_measured_hours`.
- **Source-81-Kontrolle:** Die exakte `_endpoint_training`-AST aus dem genannten
  Commit wird nur im Kontrollprozess eingesetzt, ohne Workspacequellen
  zurückzuschreiben. Dieselben finalen 32 Tests ergeben **11 Fehler, 21 bestanden,
  keine Errors/Skips**. Dies ist eine isolierte Funktionsgegenprobe, keine erneute
  Vollsuite des gesamten alten Commits.
- **Naive inkrementelle Budgetkontrolle:** Beide expliziten
  4200-Sekunden-Gegenfälle schlagen fehl; keine Errors/Skips.
- **504 Tests der betroffenen Familie**, alle bestanden, keine Errors/Skips:
  neue Regressionen sowie `test_measurement_lineage.py`,
  `test_measurement_windows.py`, `test_measurement_gap_tolerance.py`,
  `test_measurement_conflicts.py`, `test_meter_quality.py`,
  `test_endpoint_origin_retention.py`, `test_training_alignment.py`,
  `test_mtg_r4_source_regressions.py`, `test_learning.py`,
  `test_learning_persistence.py`, `test_learning_regimes.py` und
  `test_learning_support.py`. Darin bleiben auch die nativen R4-Caller-/Exporttests
  für unterschiedliche Trainings-/Kalibrierungsphasen und Regime erfolgreich.
- Ruff für Coordinator und neue Regressionen: bestanden.

Lokale Rohbelege liegen unter `artifacts/mtg-r5-endpoint-controls/` und
`artifacts/mtg-r5-endpoint-family.xml`; zum Verständnis dieser Prüfung sind sie
nicht erforderlich. Die Kontrollreceipts binden Eingabe-/Variantenhash,
ausgeführte Funktions-AST, Testbytes, JUnit-Ergebnis und Umfang.

| Gebundene Quelle | SHA256 |
| --- | --- |
| Coordinator in Source 81 | `ec1f37ffe9c424dee7bcf6081ef31c89fe02151356819b48a41169e7e43422ff` |
| Korrigierter Coordinator | `b653a78a0a340bf952d922ac61c377a32f974babbe5c40efd8eba2b0826aa183` |
| Neue Regressionen | `955a4d99f80008596684e113ad4a59b2ecc603622714c336ecfdbd6afc66f21f` |
| Unverändertes `core/measurement.py` | `2fecf4290f59ce04c74d73d0f2c5afb94639b23fdd67af51248fc0499c187818` |
| Unverändertes `core/learning.py` | `7432007aa29c1ecc98e05dc9dbf59d1b0e684b554b5359236ba6d8f6ce89b297` |

Die Prüfung betrifft diese Fehlerfamilie am lokalen Kandidaten. Die vollständige
integrierte Gesamtsuite und eine unabhängige Nachprüfung bleiben getrennte Schritte;
ältere blockierte Serienurteile werden dadurch nicht umgedeutet.
