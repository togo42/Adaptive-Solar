# R6: Transportgrenzen und Aufgabenmittel getrennt prüfen

Stand: 11.11.2026, Ausgangsstand `63051b9`. Dieser lokale Dokumentations- und
Testnachtrag behandelt ausschließlich `tooling / AS-001` und
`selection-interfaces / AS-001`. Die negative R6-Originalserie bleibt unverändert;
dies ist weder ihre nachträgliche Annahme noch ein neuer externer Review oder
produktiver Laufzeitnachweis. Die unabhängige Nachprüfung des Nachtrags ist ein
separater Schritt.

## Aufgabenmittel: behaupteten Metrikfehler widerlegen

Der Satelliten-Shadow-Vergleich bewertet pro Aufruf des gemeinsamen Evaluators
ein vollständiges Aufgabenfenster. Prognose und Ist werden dafür zu je einem
Intervallmittel integriert. `task_mean_power_mae_w` und
`task_mean_power_rmse_w` beschreiben deshalb ausdrücklich Fehler dieser
**Aufgabenmittel**, nicht Fehler der einzelnen nativen Stückmittel des getrennten
MTG-Monitors. Der bestehende [Shadowvertrag](../archiv/satelliten-nowcast-shadow.md#4-ziele-fehlmengen-neutrale-ergebnisse-und-empfehlung)
hat diese Unterscheidung bereits benannt.

Beispiel: 900 und 1100 W in zwei gleich langen Prognoseteilen ergeben gegenüber
einem gemessenen Stundenmittel von 1000 W einen richtigen Aufgabenmittelwert und
keinen Energiefehler. Die Aufgabenmittel-MAE/RMSE sind 0 W. Auch der korrigierte
MTG-Monitor vergleicht bei **einem ganzen nativen Stundendelta** dessen Mittel
mit dem über die gesamte Stunde integrierten Prognosemittel und erhält 0 W.
Die frühere hier genannte Monitor-MAE von 100 W unterstellte unbekannte
Teilwerte und wurde im begrenzten Abschlussreview als eigener Fehler korrigiert.
Nur wenn **zwei tatsächlich gemessene Halbstundendeltas** jeweils 1000 W
belegen, liefert dieselbe Prognose im Monitor 100 W native Stück-MAE/RMSE.
Fehler von -100 und +300 W in zwei
verschiedenen gleich langen Aufgaben ergeben dagegen 200 W MAE und rund
223,61 W RMSE, nicht null. Die Energiefehler behalten ihre absoluten und
quadrierten Einzelbeiträge ebenfalls.

Nur vollständige Paare **beider** Arme werden bewertet. Istlücken, fehlende
Randanteile, unzulässige oder verspätete Messungen, Abregelung und fehlende
Prognoseabdeckung ergeben keine Teilaufgabe mit vollem Gewicht. Für eine
bewertete Aufgabe entspricht die UTC-Dauer damit ihrer vollständig belegten
Messstützung. Unterschiedlich lange vollständige Resttagaufgaben gewichten die
Leistungsfehler nach Dauer; Energiefehler erhalten weiter gleiches Gewicht je
Aufgabe. Beide DST-Wechsel behalten 23 beziehungsweise 25 Stunden.

Der R6-Befund ist für diesen benannten Vertrag daher widerlegt. Weder eine neue
Kennzahl noch eine Änderung des Evaluators, des Schätzgegenstands oder der
Messunterstützung wird eingeführt. Die Gegenproben stehen in
`tests/test_mtg_r6_comparison_regressions.py`.

## Transport: bestätigte Grenze, keine garantierte Ersetzung bei Zielausfall

Der Collector persistiert einen fälligen Versuch vor der lokalen
Handoff-Veröffentlichung. Ein fehlgeschlagener Satellitenversuch wird dabei als
Fehlversuch erhalten, nicht durch einen alten Erfolg ersetzt. Der optionale
direkte SSH-Push überträgt anschließend diese Datei. Scheitert die Zustellung
vor der Ersetzung am Ziel, bleibt dort die vorherige Datei stehen. Ein späterer
regulärer, auch nicht satellitenfälliger Poll kann dieselben Bytes übertragen;
das ist der bereits vorhandene Ablauf, kein neuer sofortiger Zusatzretry.

Beim Relay sind zwei Transportstrecken zu unterscheiden:

| Grenze | Beobachtbares Verhalten |
| --- | --- |
| Quellabruf, JSON oder Quellenvalidierung fehlerhaft | Lokale Fehlerdatei mit `handoff_transport_error`, `received_at=null`, leeren Intervallen und wirklichem `observed_failure_at` |
| Lokale Relayveröffentlichung fehlerhaft | Kein anschließender Zieltransfer; eine alte Zieldatei kann bleiben |
| Zieltransport vor Ersetzung ausgefallen | Sowohl direkt als auch per Relay kann die alte HA-Datei bleiben, auch wenn lokal schon ein Fehler veröffentlicht ist |
| Ziel ersetzt, Rückbestätigung verloren oder ungültig | Aufrufer meldet Fehler, obwohl die neuen Bytes bereits auf dem Ziel liegen können; Ausgang unbestätigt |
| Zieltransfer samt Hash-/Größen-Readback erfolgreich | Bestätigt die dort gerade zurückgelesenen Bytes, nicht Collector-Gesundheit oder physische Quellenqualität |

Der Relayfehler vom Quellabruf ersetzt den Erfolg **auf HA nur bei erfolgreicher
lokaler Veröffentlichung und Zielzustellung**. Ein erneuter Schreibversuch über
dieselbe unerreichbare Zielverbindung kann eine sofortige Ersetzung nicht
garantieren. Der bestätigte R6-Transportzustand ist somit kein nur beim direkten
Push auftretender Auswahlfehler. Die Dokumentation grenzt ihn jetzt ausdrücklich
ab; der Transportcode bleibt unverändert. Eine strengere Ausfallpolitik ist
nicht Gegenstand dieses Nachtrags.

Ein laufender Dienst oder ein erfolgreicher Relayabruf belegt auch nicht die
Gesundheit der Quellenaufnahme. Stoppt der Collector bei Datenerfassung, Archivgrenze,
Persistenz oder Veröffentlichung, kann seine alte normalisierte Datei noch
lesbar sein. Ein erfolgreicher Dateitransfer erfindet weder einen späteren
Satellitenversuch noch einen neuen Quellenreceipt.

## Unveränderte Frische und mögliche Viertelstundenaufnahme

Wiederholte Übertragung lässt den ursprünglichen Satellitenreceipt und die
Zellzeiten unverändert. HA prüft weiterhin seine eigene Uhr: Zukünftige Receipts
bleiben unzulässig; ursprünglicher Receipt und vollständiges Zellenende dürfen
höchstens 30 Minuten alt sein. Zusätzlich bleibt der Altersbezug der ausgewerteten
GHI-Probe zum Zellenende erhalten. Eine alte Datei erhält also nicht weitere
30 Minuten ab einem fehlgeschlagenen Transfer. Ein zugestellter neuer Fehlversuch
gibt keinen früheren Erfolg frei.

Ist der zurückgebliebene Erfolg nach diesen Regeln noch zulässig und bestehen
alle übrigen Mess-/Lerngates, kann er die erste qualifizierte Probe einer
UTC-Viertelstunde liefern. Die bestehende Tabelle hält diese Probe unveränderlich;
später zugestellte Fehler überschreiben ihre Vergangenheit nicht. Die Regression
friert nur Geometrie und Referenzleistung synthetisch ein, nicht Alters-,
Messgültigkeits-, Aufnahme- oder Unveränderlichkeitsregeln. Es gibt keinen neuen
Lernfilter, keinen Watchdog und keine gelockerten Mess- oder Frischegrenzen.

## Lokale Prüfungen und Nachweisgrenzen

`tests/test_mtg_r6_transport_regressions.py` verwendet die vorhandenen synthetischen
Capture-/Persistenz-, Session- und Writerfixtures. Der tatsächlich emittierte
Remote-Writer wird mit lokalem `/config`-Testroot ausgeführt, **ohne SSH-Prozess**.
Die Quell-/Zielantworten sind simuliert; ein ungemockter Subprozess ist in diesen
Transporttests gesperrt. Die Tests unterscheiden Vor-Commit-Ausfall, tatsächlich
ersetzte Bytes bei Timeout beziehungsweise falschem ACK, Sourcefehler bei
erreichbarem/unerreichbarem Ziel, lokale Schreibfehler und sämtliche genannten
Collectorgrenzen. Wiederholte Übertragung, `not_due`, unveränderte Receipts,
Altersablauf und Viertelstundenaufnahme sind gesondert geprüft.

Die Aufgabenmitteltests verwenden den echten Vergleich und Evaluator. Nur für
die isolierte Prüfung eines fehlenden Arms wird dessen Kurve entfernt; gemeinsame
Paarung und Scorebildung bleiben unverändert. Keine Tests importieren private
Daten oder Artefaktimplementierungen.

Die 39 neuen Verhaltenstests bestehen lokal ohne Skips. Der ergänzende Lauf mit
den bestehenden Satelliten-, Evaluations-, Collector-, Publisher-, Relay-,
MTG-Leser-, Monitor- und R3-Grenztests umfasst **421 bestandene Fälle einschließlich
der neuen Tests**, ohne Fehler oder Skips. Ruff, Abhängigkeitsprüfung und 15 lokale
Markdown-Linkprüfungen bestehen ebenfalls. Tatsächliche Importpfade und Quellhashes
aus diesem Checkout sind unter `artifacts/r6-transport-author/` gebunden; dies ist
ein Autorenbeleg, keine unabhängige Nachprüfung. Anfängliche eigene
Fixturefehler bleiben als negative Testartefakte erhalten und sind keine
Produktfehler.

Die [Operatoranleitung](../technik/mtg-schattenlernen.md#5-bestehenden-collector-anschließen-statt-doppelt-abzufragen)
beschreibt die tatsächlichen Zustellgrenzen. Dienstvorlagen belegen keine aktuell
installierte Route. In diesem Auftrag wurden weder produktive Zustände abgefragt
noch historische Readbacks als frisch ausgegeben; es gab keine HA-, SSH- oder
Providerverbindung, keine Quellenqualifikation, Aktivierung, Änderung von
Produktionscode, Prognoseparametern oder bestehenden Gates. Die übrigen
R6-Befundfamilien und die spätere integrierte Annahme bleiben getrennt.
