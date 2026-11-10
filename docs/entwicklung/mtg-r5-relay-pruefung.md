# R5: Relay-Uhr von der Quellenverfügbarkeit trennen

Stand: 10.11.2026, Ausgangsstand `81c1504`. Lokale Korrektur von
`selection-interfaces / AS-001`; keine neue Serienabnahme oder produktive
Aktivierung. R5 bleibt als Originalserie mit zehn Findings und neun gültigen
nativen Kontextaudits historisch `blocked_series`.

## Bestätigter Fehler und kleinste Korrektur

Eine normalisierte, intern gültige Satellitendatei mit einem auch nur eine
Sekunde vor der Relayuhr liegenden `received_at` wurde zuvor durch
`handoff_transport_error` mit leerem Receipt ersetzt. Das betraf erfolgreiche
und fehlgeschlagene echte Quellversuche gleichermaßen. Die Eingabe selbst hätte
auf HA später ohne erneuten Satellitenabruf verfügbar werden können.

Das Relay verwendet den vorhandenen strikten Parser weiterhin für Standort,
Zellgrenzen, Einheit, Werte, horizontale Partition und identische Zellreceipts.
Nur dessen Referenzzeit zur **Transportvalidierung** wird mindestens auf das
deklarierte Receipt gesetzt. Dies bescheinigt keine physische Quellenqualität
oder aktuelle Nutzbarkeit. Originalstatus, Werte und Zeitstempel bleiben im
kanonischen Handoff erhalten; die Uhr des Zwischenhosts ändert sie nicht.

`parse_mtg_handoff` und der tatsächliche HA-Leser bleiben unverändert streng:
eine nach HA-Uhr zukünftige Receipt wird abgewiesen, alte Zellen erhalten keine
Frische. Weder eine pauschale Uhrtoleranz noch ein Fallback auf einen älteren
Erfolg wird eingeführt. Abruf-/JSON-/Strukturfehler bleiben sichtbare synthetische
Relayfehler; die bestehende Eingabe-/SSH-Konfigurations-Schreibsperre bleibt aktiv.

## Verhalten und Grenzen

`tests/test_mtg_r5_relay_regressions.py` durchläuft Direkt-API und CLI mit
gemocktem SSH, nicht nur den Parser. Die Relayuhr liegt 60 beziehungsweise eine
Sekunde zurück, gleichauf oder voraus. Für dieselben erhaltenen Ausgabebytes
wird separat geprüft, dass HA sie vorher ablehnt und ab dem tatsächlichen
Receipt unverändert interpretiert. Echte fehlgeschlagene Quellversuche behalten
ihren Fehlerstatus. Falscher Standort, inkonsistente Strahlungsanteile, abweichende
Zellreceipts und ein fehlender Erfolgsreceipt werden weiterhin abgelehnt.

Am ursprünglichen Relay reproduzieren fünf der 15 neuen Fälle den Fehler;
zehn übrige Fälle bestehen bereits dort. Nach Korrektur bestehen alle 15 Fälle.
Der gemeinsame fokussierte Lauf mit Publisher-, Handoff-, Relay- und bisherigen
Schreibschutztests umfasst 124 erfolgreiche Fälle, keine Skips. Keine echte
Provider-/SSH-/HA-Verbindung, kein zusätzlicher Messdatenabruf und kein Neustart.
Lokale Belege liegen unter `artifacts/`; sie ersetzen weder unabhängigen
Nachreview noch Gesamttests des späteren integrierten Quellstands.

## Geschwisterkorrektur: Parserfehler müssen den letzten Versuch ersetzen

Der unabhängige Nachreview bestätigte die Uhrkorrektur, fand aber einen schon
vorher vorhandenen Fehler im selben Eingabepfad: UTC-Überlauf sowie `null` statt
Request-/Capture-Konfiguration konnten als `OverflowError` beziehungsweise
`AttributeError` entweichen. Damit blieb der frühere Erfolg ohne sichtbaren
neuesten Fehlversuch stehen. Auch ein zwar bytebegrenzter, extrem tiefer
JSON-Baum konnte `RecursionError` auslösen.

Diese drei Exceptionklassen werden jetzt **im Quellabruf-/Validierungsblock**
als Fehlerhandoff normalisiert und weitergereicht. Ein bloßer Catch am CLI-Ende
hätte den alten Erfolg nicht ersetzt und genügt nicht. Pfad-/Eingabekollisionen
bleiben außerhalb dieses Blocks und verhindern nach wie vor jeden Transfer.
Vier zusätzliche echte CLI-Regressionen prüfen den Zieltransfer und die
Ersetzung eines vorherigen Erfolgs durch `received_at=null`, leere Intervalle
und tatsächliches `observed_failure_at`. Die drei Form-/Überlauffälle und der
tiefe JSON-Fall sind am vorherigen Code separat als unbehandelte Fehler belegt;
ein erster flacherer JSON-Gegenfall wurde schon korrekt abgewiesen und bleibt
als ursprünglicher Kontrolllauf erhalten. Kein Parserfehler wird als gültige
Satellitenmessung oder künstlich frischer Empfang ausgegeben.
