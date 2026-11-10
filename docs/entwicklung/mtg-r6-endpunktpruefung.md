# R6: beitragende Schattenphasen in Endpunktfenstern prüfen

Stand: 11.11.2026, isolierte Entwicklung auf Basis
`63051b91383895180b84c978858fceda0b5e88c3`. Ausschließlich die bestätigte
Endpointfehlerfamilie aus `learning-interfaces / AS-002` ist korrigiert.
Keine Release-, Quellen-, Lern- oder Produktionsfreigabe, kein neuer externer
Serienreview und kein Nachweis besserer Prognosen. Die negativen R6-Originale
sowie die [R4-](mtg-r4-laufzeitpruefung.md) und
[R5-Nachweise](mtg-r5-endpunktpruefung.md) bleiben unveränderte historische Belege.

## Bestätigter Fehler und kleinste gemeinsame Korrektur

Der bisherige `_endpoint_training`-Aufrufer von `integrate_original` prüfte
jeden archivierten Schattenfaktor nur gegen den Faktor der ersten Quellzelle.
Diese Kompatibilität ist nicht transitiv: `0,5 / 0,4 / 0,6` passiert den
Erstwertvergleich, obwohl die volle Spanne 0,20 statt höchstens 0,10 beträgt.
Der integrierte Faktor 0,5 verliert diese Information. Eine synthetische
50-Tage-Historie mit zwölf solchen Fenstern täglich gelangte deshalb mit
600 Endpunktlabels bis in einen aktiven nativen Residualfit und dessen
Export-Fit-Snapshot. Das ist eine nachgewiesene Fitwirkung, keine behauptete
produktive Prognoseverschlechterung.

Der gemeinsame Join vergleicht nun Minimum und Maximum der **beitragenden**
Faktorwerte mit dem bestehenden `shade_factors_compatible`. Er erhält dadurch
die inklusive 0,10-Toleranz samt Rundungstoleranz und die getrennte Kategorie
neutraler Baselines. Er prüft die ganze Spanne unabhängig von der zeitlichen
Reihenfolge; weitere Referenzwerte oder ein neuer Lernerfilter sind nicht nötig.

Der bestätigte Geschwisterfall betraf eine Quellzelle, die vollständig in einer
zulässigen einsekündigen Zeitstempellücke lag. Ihre Werte werden nicht integriert,
konnten aber zuvor das ganze Fenster als inkompatibel sperren. Nun werden nur
Zellen mit **positiver Überlappung mit echtem Messsupport** vor Ausgabezeit-,
Feature-, Regime- und Phasenprüfung ausgewählt. Ein bloßer Randkontakt zählt
nicht; schon eine Mikrosekunde positiver Überlappung bleibt prüfpflichtig.
Fehlender Messzeit werden weiterhin weder Energie noch Dauer zugeschrieben.

Die Auswahl verwendet pro Kandidatenfenster sortierte Messendpunkte und binäre
Suche. Für `S` Supportstücke und `C` aktive Quellzellen benötigt dieser zusätzliche
Filter `O(S + C log S)`, keinen neuen `C × S`-Vollscan. Die bestehende Integration
selbst ist unverändert. Es wird keine empirische Laufzeitverbesserung behauptet.

## Unveränderte Grenzen

Der Fix liegt ausschließlich im gemeinsamen Join und wirkt damit vor dem
Informationsverlust für tatsächlichen Residualfit, Early-Bias-Shadow und neue
Fit-Exporte. `core/learning.py`, Schattenreferenz, RAW-/MTG-Korrektur, Collector
und Vergleichsarchive bleiben unverändert. Originalzellen und ganze Messdeltas
werden nicht umgeschrieben; historische Fit-Snapshots behalten ihren damaligen
Quellbezug und werden nicht nachqualifiziert.

Mindestens 92 Prozent Abdeckung, 30 Minuten ursprüngliche Zielmindestdauer,
höchstens 180 Sekunden Randverlust sowie die strengen 1-/5-Sekunden-
Kontinuitätsgrenzen des Endpointpfads bleiben bestehen. Gemeinsamer ursprünglicher
Issue, vollständige Forecaststützung, Regime, Teilzellenmarker und reale
Labelverfügbarkeit bleiben bindend. Der 288-Sekunden-Teilstützpfad gewöhnlicher
Zielzellen ist getrennt. Keine neuen Tagesgates und keine Lockerung von
RAW-GHI-, Messgültigkeits- oder Abregelungsguards; deren bekannte Nachweisgrenzen
sind durch diesen Fix nicht geschlossen.

## AS-001: keine Probezeit-Vintagepolitik hinzufügen

Der andere R6-Befund `learning-interfaces / AS-001` ist als behauptete
Zukunftsleakage widerlegt. Eine rückblickende Momentanreferenz am Leistungszeitpunkt
ist nicht mit einer damals verfügbaren Prognose gleichzusetzen. Maßgeblich ist
der tatsächliche Lerncutoff; die Tabelle bewahrt Messzeit und reale Verfügbarkeit
getrennt. Zwei unverändert berechnete Gegenproben sind öffentlich reproduzierbar:

- [`test_as001_later_weather_keeps_actual_shade_learning_availability`](../../tests/test_mtg_r6_endpoint_regressions.py):
  Messung 10:04 UTC, Wetterempfang und Aufnahme 10:05 UTC; reale pvlib-Referenz
  lernt Faktor 0,5, der selbst eine Mikrosekunde vor 10:05 noch nicht sichtbar ist.
- [`test_as001_probe_cutoff_would_change_the_actual_weather_age_gate`](../../tests/test_mtg_r6_endpoint_regressions.py):
  Wetter mit Empfang zwölf Stunden plus eine Sekunde vor der Aufnahme ist korrekt
  unzulässig. Den Referenzcutoff auf die ältere Probe zu verschieben würde diese
  Wetteraltersgrenze ändern und denselben Lauf wieder zulassen.

Es wurde deshalb kein AS-001-Codepfad verändert. Echte prospektive
Residualfeatures, historische RAW-Replays und physische Quellenqualität behalten
ihre eigenen [Zeitverträge](../technik/implementation-contract.md#lernen-und-archiv).

## Ausgeführte lokale Prüfungen

Die neue Datei `tests/test_mtg_r6_endpoint_regressions.py` enthält 83 ausgeführte
Fälle: drei und mehr Zellen, beide GHI-Regime, ungleiche Zeitgewichte, explizite
heutige Diagnosetabelle, gültige Toleranz-/Neutralgrenzen, ungültige beitragende
Faktoren, unbenutzte Gapzellen, positive Mikrosekundenüberlappung, Originalzeiten
und Lineagegrenzen. Acht Fälle verwenden den echten Coordinator und tatsächliche
Fits für AC/DC, beide Regime und inkompatible sowie zulässige Kontrollen.

Am unveränderten Ausgangscode scheitern 27 der 83 Fälle, 56 bestehen; am
korrigierten Stand bestehen alle 83, jeweils ohne übersprungene Tests. Die
Native-Fälle prüfen nicht nur einen Hilfsfilter: inkompatible 600er-Bestände
gelangen nicht mehr in den Fit-Snapshot; zulässige 600er-Bestände aktivieren den
unveränderten Learner weiterhin. Python 3.14.4, HA Core 2026.10.4 mit Plugin
0.13.375, pvlib 0.16.1 und scikit-learn 1.9.1 wurden tatsächlich verwendet.
Dies ist keine Core-2026.11-Matrix oder produktive Laufzeitprüfung.
