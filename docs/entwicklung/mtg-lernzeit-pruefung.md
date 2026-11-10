# Lernzeit- und Nowcast-Befunde fachlich prüfen

Stand: 10.11.2026, lokaler Entwicklungszweig auf Basis `93e5815` mit den
hier beschriebenen Korrekturen. Keine Release-, Produktions-, Quellen- oder
Prognosegütefreigabe. Die IDs gehören zur R3-Teilreviewserie vom 09.11.2026;
der öffentliche Bericht ist ohne deren private Rohartefakte verständlich.

## Ergebnis je Befund

| Teil / ID | Urteil | Beleg und Konsequenz |
| --- | --- | --- |
| `production / AS-002` | Bestätigt, korrigiert | Ein allein im Kalibrierblock geänderter Schattenfaktor entfernte zuvor Trainings- und Validierungszeilen und machte einen aktiven Lerner zu `insufficient_history`. Ein Wechsel in der späteren Validierung konnte schwierige Prüftage entfernen und die Aktivierung verbessern. Die globale Filterung ließ außerdem GHI-Phasen NWP-Trainingsdaten verdrängen. |
| `tests-2 / AS-001` | Als Implementierungsfehler widerlegt | Der veröffentlichte Vertrag definiert `power_at` als halboffenes **Zellmittel**, nicht als Momentanprognose. Eine Quellstunde, die den 90-Minuten-Support noch schneidet, trägt ihren integrierten mittleren Gain bis zum Zellende. Teilenergie integriert dasselbe veröffentlichte Zellmittel. Keine Raster-/Nowcaständerung. |
| `tests-2 / AS-002` | Testlücke bestätigt; vorgeschlagene Gleichheit bei nichtnulligem Rest widerlegt | Der bisherige Nullrestfall beweist allein keine korrekte Referenzsubtraktion bei anderem Leistungswert. Ein echter Rest gegenüber der **GHI-adjustierten Momentanreferenz** darf aber zusätzlich wirken. Neue Tests prüfen positive, negative und verschwindende Reste numerisch und schließen die erneute Addition des bereits durch GHI erklärten Anteils aus. |

## Korrigierter Lernvertrag

`core/learning.py` trennt NWP und GHI vor der Schattenphasenwahl. Innerhalb
jedes Regimes werden zuerst die bisherigen lokalen Zieltage für Training,
Validierung und Kalibrierung festgelegt. Ganze überlappende Ziele werden weiterhin
an beiden Blockgrenzen entfernt; Messenergie wird nicht geteilt.

Erst danach bestimmt der Trainingsblock seinen neuesten archivierten
Schattenfaktor je Sonnenstandsbin, geordnet nach ursprünglichem Issue und
Zielbeginn. Nur inkompatible **Trainingszeilen** werden daraus entfernt. Die
verbleibende Historie muss weiterhin die bisherigen Tages-/Stundengates sowie
mindestens drei Trainingstage erfüllen. Die Zieltagsgrenzen werden nach diesem
Filter nicht zu günstigeren Holdouts verschoben. Kalibrierungsfaktoren ändern
weder Trainingsphase noch Validierungsresiduen oder Aktivierung.

Jede Holdoutvorhersage verwendet ausschließlich Trainingslabels, deren
`observed_at <= issued_at` des jeweiligen Holdouts ist. **Nach** diesem
Verfügbarkeitsschnitt wird auch die damalige Trainingsphase bestimmt und der
kompatible Trainingssatz gewählt. Ein später verfügbarer Trainingsfaktor darf
ältere Trainingszeilen also nicht vorab für einen früheren Issue entfernen.
Validierungsfaktoren und spätere Validierungstage bestimmen diesen Schutz nicht.
Unvereinbare Holdoutbaselines bleiben als Physikfallback in der Bewertung, statt
die ungünstigen Aufgaben zu entfernen. Nicht verfügbare Modelle bleiben
nicht verfügbar.

Die abschließende Schattenfreigabe für veröffentlichte Residualvorhersagen
verlangt weiterhin passende Trainings- **und** Validierungsstützung im Lead- und
Sonnenstandsbin. Ihr Referenzfaktor stammt aus dem Training. Kalibrierung zählt
nur Aufgaben, die sowohl an ihrem eigenen Issue kausal als auch für diese
abschließend freigegebene Schattenbaseline unterstützt sind. Ein späterer
Phasenwechsel kann somit die Unsicherheit unverfügbar machen, aber nicht die
bereits bewerteten Validierungsvorhersagen verändern. Auch unverschattete
Vorhersagen werden gegen die Trainingsphase geprüft, nicht gegen die jüngste
Kalibrierungsphase.

**Spätere R6-Ergänzung:** Die obige kausale Stützung wird für die Kalibrierung
auf Issues mit vollständig verfügbarem Regime-Trainingsblock beschränkt. Ihr
Radius stammt dann vom tatsächlich veröffentlichten finalen Trainingsmodell,
nicht von früheren Teilfits; die erste Originwahl bleibt erhalten.
[Aktueller Kalibriervertrag und Befundnachweis](mtg-r6-kalibrierpruefung.md).

`incompatible_shade_baseline` und die vorhandenen Ablehnungsdetails bleiben
erhalten. Die gezählten Phasenausschlüsse beschreiben den endgültigen
Trainingsstand; eine dort inkompatible ältere Zeile kann zu einem früheren
Holdout-Issue noch zur damals gültigen Trainingsphase gehört haben. Bei noch
unzureichender Historie ohne Fit/Holdout bleibt die Phasenkonsistenzprüfung des
kalten Datenbestands diagnostisch erhalten. Ursprüngliche Sampledaten und
Forecastarchive werden nicht umgeschrieben.

## Unveränderter Nowcastvertrag und seine Grenze

Maßgeblich sind [Implementierungsvertrag](../technik/implementation-contract.md#lokale-eingaben-und-nowcast)
und `ForecastResult.power_at` / `energy_kwh` in `core/models.py`. Für das
synthetische Beispiel mit Issue 10:05 endet der GHI-Integrationssupport um 11:35.
Die veröffentlichte 11–12-Uhr-Zelle enthält trotzdem einen aus den ersten
35 Minuten gemittelten Gain. Eine Abfrage um 11:45 liefert diesen Zellmittelwert;
eine Teilenergie von 11:35 bis 12:00 verwendet denselben Wert. Das ist eine
begrenzte Rasterapproximation, **keine** Aussage über eine fortwirkende
Momentankorrektur nach 11:35 und kein gemessenes Substundenprofil. Die erste
nicht überlappende Quellzelle bleibt exakt unverändert. Eine Aufteilung am
Abklingende wäre ein eigener Modell-/Zellvertrag, keine erforderliche Reparatur
des bisherigen Vertrags.

Der zusätzliche Leistungsrest ist `P_messung - P_GHI_Momentanreferenz`, nicht
`P_messung - P_NWP_Momentanreferenz`. Bei frischem Bericht und ungeclipptem
Zellsupport `[a,b]` in Stunden nach Issue beträgt seine mittlere Zusatzleistung
`0.5 * Rest * 0.75 * (exp(-a/0.75) - exp(-b/0.75)) / (b-a)`.
Der Nullrestfall bleibt unverändert; ein positiver/negativer echter Rest erhöht/
senkt das GHI-Zellmittel entsprechend. Blend `0.5`, Zeitkonstante `0.75 h`,
Horizonte, Caps und übrige Zulassungsgates bleiben unverändert. Ebenso unverändert
bleiben RAW-/MTG-Formeln, Korrekturparameter und die fehlende Übertragung des
RAW-Residualmodells in den separaten MTG-Veröffentlichungspfad.

## Verhaltensnachweise und Grenzen

Die ersten vier neuen Lernregressionen scheiterten am unveränderten Ausgangscode
mit Kalibrierphasenabhängigkeit, entfernter später Validierungsphase und
regimeübergreifender Filterung. `tests/test_learning.py` prüft nun beide
Phasenrichtungen und beide Regime, die unveränderte frühe Validierungsstützung,
getrennte NWP-/GHI-Phasen und den früheren Trainingsstand eines Langvorlauf-Issues.
`tests/test_irradiance.py` prüft zusätzlich den nichtnulligen Rest gegen eine
unabhängig gebildete Momentanreferenz und die explizite Zellmittel-/Teilenergie-
Semantik am GHI-Abklingende. `core/engine.py` bleibt unverändert.

Der fokussierte Lauf mit dem Projektvenv umfasst `test_learning`,
`test_learning_regimes`, `test_learning_support`, `test_learning_persistence`,
`test_irradiance`, `test_nowcast_reference`, `test_nowcast_history`, `test_engine`,
`test_rejection_details`, `test_measurement_lineage`, `test_measurement_windows`,
`test_measurement_gap_tolerance` und `test_shading`: **503 bestanden, keine
übersprungenen Tests**. Ruff besteht für die drei geänderten Pythondateien.
Dies ist ein fokussierter lokaler Nachweis, keine vollständige Testsuite oder
neue externe Serienabnahme. Es wurden keine produktiven HA-/Hostzustände,
privaten Anlagenmessungen, SSH-Verbindungen oder externen Transfers verwendet.
