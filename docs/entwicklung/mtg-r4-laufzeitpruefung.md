# R4: Quellen- und Lernzeitgrenzen im nativen Entwicklungsablauf

Stand: 10.11.2026, Entwicklungsbasis `f8c9cd331c878a93b8b685f29e195e776885ace2`.
Dies ist eine lokale Code-/Laufzeitprüfung mit echtem HA Core im Testvenv,
**keine produktive Aktivierung oder neue externe Serienabnahme**. Die negativen
R4-Originalurteile und deren Auditfehler bleiben unverändert. Eine spätere
Abnahme muss die resultierenden Quellbytes neu binden.

## Fachliche Triage der Quellenbefunde

| R4-Partition / ID | Einordnung und kleinste Konsequenz |
| --- | --- |
| `production / AS-001` | Das unsichere Wiederveröffentlichen eines gehaltenen HA-Integralstands ist real und bereits als Quellenvertragsgrenze dokumentiert. Kein behaupteter universeller Integratorfix. Der ausdrücklich geprüfte native Pfad ohne zusätzliche Zählerpolls bleibt nutzbar; unbekannte/gepufferte Quellen benötigen gesicherten externen Resync. |
| `production / AS-002` | Die 128 Berichte einschließlich Umweltwerte sind bereits der veröffentlichte Ressourcenvertrag, keine zugesagten 15 Minuten vollständiger Stützung. Bestätigt ist die fehlende sichtbare Kürzungsdiagnose. Budget, Zeitgewichte und Modell bleiben unverändert; neue Diagnosen legen die tatsächliche retained Stützung offen. |
| `production / AS-003` | Fehlende Wetteralter-/Cachekonditionierung im kompakten Lernvektor ist die ausdrücklich dokumentierte Modellierungsgrenze, nicht nachgewiesene Zukunftsleakage. Echte Ausgabe, ursprünglicher Wetterempfang, Fehler und Cachezustand bleiben erhalten. Keine neue Featureversion und kein nachträglicher Ausschluss degradierter Ausgaben. |
| `learning-interfaces / AS-001` | Bestätigter Konfigurationsfehler: separate MTG-Ausgangsleistung konnte die Leistung oder Energie einer anderen konfigurierten AC-/DC-Stufe verwenden. Aktivierte Bindungen lehnen diesen Kreuzbezug nun ab. Eigene Leistung oder ein separat deklarierter eigener Ausgang bleiben erlaubt. |
| `documentation / AS-003`, zusätzlicher Aufruferbefund | Nicht nur Dokumentation: Der reale Fit-Aufrufer filterte historische Zeilen gegen die aktuelle Schattentabelle, bevor der Lerner seine chronologischen Blöcke bilden konnte. Dieser vorgelagerte Gegenwartsfilter ist im produktiven Fitpfad entfernt; der bestehende trainingsgebundene Phasenfilter im Lerner bleibt maßgeblich. |

## Integralberichte: echte Nullwerte nicht aussperren

Der [Quellenvertrag](../technik/measurement-validity.md#vertrag-des-externen-qualitätsadapters)
unterscheidet einen originalen Rechenbericht von einer bloßen Veröffentlichung
eines gehaltenen Integralstands. `last_reported` allein beweist keinen physischen
Rechencommit. Der negative native Test
`test_explicit_native_update_entity_is_a_cached_report_not_a_safe_integral_commit`
bleibt absichtlich negativ bezüglich der physischen Quellenqualität: Ein
zusätzlicher `update_entity` kann nach Wiederfreigabe alte Energie in eine neue
Differenz tragen. Dieser Pfad wird nicht als repariert oder produktiv freigegeben
ausgegeben.

Die positiven nativen Gegenstücke prüfen den echten HA-Integrator mit
`left`/Fünf-Minuten-Maximalintervall, Qualitätsablauf, Wiederanlauf und
unveränderten originalen Nullberichten. Ein Wertwechselgate würde gültige
Null-Differenzen verwerfen und löste das allgemeine Herkunftsproblem nicht.
Deshalb keine zusätzlichen Polls, keine pauschale Wartezeit und kein künstliches
Wertwechselkriterium. Punktuelles MTG-Lernen aus Leistung/GHI benötigt keine
vollständige Energiestunde und bleibt von diesem Zählerpfad getrennt.

## Begrenzter Leistungsverlauf: Diagnose statt neues Modell

Der bestehende [Glättungsvertrag](../technik/physics-learning-options.md#optionale-leistungs-nowcast-glättung)
behält höchstens 128 ursprüngliche Observation-Objekte pro Stufe, einschließlich
Umweltberichten. Vier getrennte Messgrößen im Fünf-Sekunden-Takt hinterlassen
beispielsweise 32 Leistungspunkte über 155 Sekunden, nicht 15 Minuten.

Unter `resources.power_observation_history.<Stufe>` erscheinen nun:

- `configured_window_seconds` und das unveränderte gemeinsame Berichtslimit;
- `retained_reports`, `retained_power_reports`, `retained_power_span_seconds`;
- `report_limit_truncated` und gegebenenfalls
  `status=bounded:report_limit_truncated`.

Eine Kürzung bleibt sichtbar, solange ein wegen des Budgets verworfener Bericht
noch im konfigurierten Zeitfenster liegt. Phasenwechsel, ungültige Leistung und
entfernte Stufen verwerfen auch diese alte Diagnose. Die Zeitspanne beschreibt
nur retained Originalberichte, **nicht** die anschließend vom Prognosekern als
vergleichbar zugelassene Glättungsstützung. Auch ohne Budgetkürzung sind fehlende
oder inkompatible Wetter-/GHI-/Schattenreferenzen möglich. Es entstehen keine
neuen Zeitpunkte, Messwerte, Gewichte oder Abfragen. Standard 0 bleibt aus;
der ausgewählte MTG-Stufenpfad verwendet ohnehin keinen Leistungsnowcast.

## MTG-Bindung: bekannte Rollenkonflikte ablehnen

Der Validator prüft aktivierte Optionen gegen die gesamte übergebene
`SiteConfig`. Verboten sind fremde Leistungs-/Energiemessungen sowie bekannte
Umwelt-, Kontroll- und Gültigkeitsrollen; auch der eigene Energiezähler bleibt
unzulässig. Die eigene Leistung darf wiederverwendet werden. Ein deaktivierter
alter Bezug bleibt für Erhalt/bedachte spätere Korrektur lesbar, kann aber nicht
unverändert wieder aktiviert werden.

Native Erstellungs- und Optionsflows erreichen denselben Validator beim
Abschluss. Das Laden gespeicherter aktivierter Optionen scheitert vor Wetterabruf
und Storewrites. Die Änderung verändert weder die physische Standortkonfiguration
noch ihre RAW-/Historyfingerprints. Vier synthetische Stufen mit drei AC- und
einer DC-Stufe behalten vier eigene zulässige Leistungsbindungen. Das prüft
bekannte Konflikte innerhalb des übergebenen Standorts, nicht die physische
Herkunft beliebiger neuer Entitäten oder globale Eindeutigkeit über unabhängige
HA-Einträge.

## Kausaler Join/Fit: gesamte Aufruferkette

Der produktive Coordinator ruft `join_training` jetzt ohne aktuelle Schattentabelle
auf. Originale Mess-/Ausgabecuts, gültige Faktorwerte, Mindestdauer, 92-%-Support,
Rand- und Lückengrenzen bleiben bestehen. Im Lerner folgen Regimetrennung und
chronologischer Schnitt **vor** Auswahl der Trainingsphase, wie im
[Lernzeitvertrag](mtg-lernzeit-pruefung.md) beschrieben. Für eine aktuelle
Vorhersage bleibt der Schutz gegen eine nicht validierte neue Schattenbaseline
erhalten; ältere unverschattete Residuen werden nicht einfach auf eine neue
verschattete Physikbaseline addiert.

Der direkte `join_training(..., shading=...)` bleibt als ausdrücklich aktuelle
Kompatibilitäts-/Diagnoseansicht erhalten. Er ist kein zulässiger Vorfilter für
eine unabhängige chronologische Fitbewertung. Der Restorevalidator ruft den Join
ohne Tabelle auf und bleibt unverändert.

Endpointfenster integrieren weiterhin nur gemeinsamen ursprünglichen Issue,
dasselbe Regime und kompatible archivierte Faktoren auf genau ihrem tatsächlichen
Support. Unterschiedliche Faktoren innerhalb eines integrierten Fensters bleiben
unzulässig. Das Entfernen des **heutigen** Tabellenfilters öffnet keine gemischten
archivierten Phasen und rekonstruiert kein historisches Wetter.

Originalexporte speichern die tatsächlich an `ResidualLearner.fit` übergebenen
Samples und den Fit-Cutoff. `core/replay._inputs` rekonstruiert exakt diese
gebundenen Samples, ohne erneute Joinfilterung gegen die mitexportierte Tabelle.
Auch der optionale Early-Bias-Shadow erhält den kausalen Joinbestand; sein eigener
Trainings-/Validierungs- und Schattenkompatibilitätscheck bleibt bestehen. Er hat
weiterhin keinen Schreibpfad in den operativen Forecast und wird für aktive
MTG-Stufen weiterhin ausgeschlossen. Kein Featureumbau, keine neue Fitfamilie
und keine Lockerung der bestehenden Aktivierungsgates sind erforderlich.

## Ausgeführte Belege und Grenzen

`tests/test_mtg_r4_source_regressions.py` prüft echte native Flows, Setupfehler,
Diagnosepublikation und Coordinator → Join → Fit → Originalexport → Replay.
Kalibrierphasen wechseln in beiden Richtungen und beiden GHI-Regimen; dieselben
Fälle laufen für Originalzellen und verschobene Endpointfenster. Weitere Fälle
behalten schwierige spätere Validierungsaufgaben als Physikfallback und getrennte
NWP-/GHI-Kohorten.

Der unveränderte f8-Coordinator wurde zusätzlich mit genau seinem originalen
Updateverfahren im nativen Testprozess ausgeführt: Zehn neue Pipelinefälle
scheitern am Gegenwartsfilter, darunter 120 statt 600 Samples nach einem
Kalibrierphasenwechsel und 600 statt 1200 bei zwei GHI-Regimen. Dieser negative
Kontrolllauf ist kein neuer Review und wird nicht zum Erfolg umetikettiert.

Der abschließende gemeinsame Fokuslauf enthält **575 bestandene Tests, keine
übersprungenen Tests**, darunter 43 neue Regressionen in der genannten Datei.
Ruff für die drei geänderten Komponentenmodule und die neue Testdatei sowie
`git diff --check` bestehen. Die native Umgebung ist Core 2026.10.4 mit dem
passenden Testplugin 0.13.375, keine behauptete vollständige Core-2026.11-Matrix.

Diese Tests und die bestehende native Integrator-/Recovery-, Wettercache-, Lern-
und Replaymatrix sind lokale Entwicklungsbelege. Sie beweisen
keine produktive Stabilität, Quellenqualifikation oder Prognoseüberlegenheit.
Es wurden weder produktive HA-Zustände noch SSH-Verbindungen, produktive
Einstellungen, externe Modelltransfers oder Git-Commits verwendet.
