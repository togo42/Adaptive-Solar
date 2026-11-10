# R5-Prüfung der RAW-Replays bei MTG-Originalexporten

Stand: 10.11.2026. Fokussierte Korrektur der beiden Integrationsbefunde auf
`81c1504fd78f4ed628eadce5f52591e11dfa6103`, keine externe Gesamtabnahme,
kein Deployment und kein Prognosegütenachweis.

## Reproduktion und betroffene Aufrufer

`tests/test_mtg_r5_replay_regressions.py` erzeugt mit echtem lokalem HA Core,
Coordinator, Physik und Originalexport zwei aufeinanderfolgende Ausgaben mit
zwei Stufen. AC und DC werden getrennt geprüft. Nur Providerantwort und
normalisierte Satellitendatei sind synthetische Eingaben; die drei MTG-Arme
stammen tatsächlich vom Coordinator. Ein vorbestehendes synthetisches MTG-Profil
sorgt für eine numerisch von RAW abweichende veröffentlichte Kurve.

Am unveränderten Implementierungsstand reproduziert:

| Einstieg | Befund |
| --- | --- |
| `replay_shading` → `replay_shading_stream` | Abbruch vor dem ersten Schritt wegen der MTG-Sperre des Vollreplayers |
| echte `scripts/replay_shading.py` als Subprozess, gepinnter `ArchiveStore` | Exit 2 für AC und DC, Meldung `MTG forecast replay is not supported` |
| `frozen_from_events` | MTG-Punkte werden mit RAW-Fitdaten importiert |
| `scripts/analyze_learning_support.py --events-json` | Exit 0 und Bericht mit 12 falsch zugeordneten Aufgaben statt Zurückweisung |

Die vollständige Aufruferinventur umfasst außerdem `replay_forecast`, dessen
Standard-CLI `scripts/replay_archive.py`, den direkten Supportevaluator
`evaluate_support` sowie dessen `--input`-CLI. Die Sperre des normalen
Vollreplayers ist **kein Fehler**: Ein RAW-Checkpoint darf die operative MTG-Kurve
nicht bestätigen. Der Schattenreplayer muss dagegen seine echte RAW-Kette
weiter prüfen können. Die drei MTG-Monitoringarme ersetzen diese Kette nicht.

## Resultierender Vertrag

### Schattenkette und expliziter RAW-Forecastvergleich

`replay_forecast(..., curve_scope="raw_checkpoint")` ist eine ausdrückliche
RAW-Auswahl. In MTG-Exporten verlangt sie den vollständigen archivierten
`mtg_shade.raw_result`; fehlt dieser, wird weder `result` noch ein Monitoringarm
als Ersatz genommen. Die ursprünglichen Wetter-/Empfangs-/Fitcutoffs,
Zustandschecks, Softwarebindung und numerischen Vergleiche bleiben aktiv.
Der Eingabedigest bindet weiterhin **den gesamten Originalpayload samt Zustand**,
nicht einen um MTG bereinigten oder umgeschriebenen Ersatzpayload.

Der Standard `curve_scope="published"` und `scripts/replay_archive.py` lehnen
MTG weiterhin ab. Unbekannte Scopes werden zurückgewiesen. Es gibt keine neue
MTG-Forecastabnahme, keine zusätzlichen Forecastarme und keinen neuen Fit.

Beide Schatten-APIs und die Streaming-CLI verwenden für MTG genau diese
RAW-Auswahl. Alle Stufen, RAW-Quellen, abgelehnten Schritte, Sitzungs- und
Vorgängerkennungen sowie Vorher-/Nachhertabellen bleiben vollständig geprüft.
Ein fehlender RAW-Forecast, eine fehlende Abhängigkeit oder eine Lücke beendet
die Episode weiterhin geschlossen. Eine numerische Abweichung lässt die
Baselineabnahme scheitern. Auch der echte optionale MTG-Fehlerfallback mit
leerem `arms` kann seinen tatsächlich vorhandenen RAW-Checkpoint prüfen lassen;
es werden keine MTG-Kurven nachgebaut.

MTG-Schritte und die Zusammenfassung nennen ausdrücklich:

- `curve_scope="original_raw_checkpoint_only"`;
- `published_mtg_replay="not_evaluated"`;
- Kandidaten: `curve_scope="raw_shading_candidate_nwp_only"`.

Der letzte Punkt ist wichtig: Die bisherigen Schattenkandidaten sind reine
NWP-/Schattenpolicykurven ohne Residual und ohne Beobachtungen. Sie sind weder
die operative MTG-Kurve noch deren drei eingefrorene Umweltbeobachtungsarme.
`baseline.accepted=true` bezieht sich hier ausschließlich auf RAW.
Nicht-MTG-Ausgaben behalten ihre bisherigen Felder und Ergebnisse.

### Supportauswertung: ganze Konfliktscope ablehnen

Der native Supportimport lehnt **jedes ausgewählte Ereignis mit dem Schlüssel
`mtg_shade`** ab, einschließlich Fehlerfallback und unvollständiger Markierung.
Eine vorher zulässige RAW-Ausgabe oder eine nicht ausgewählte Stufe macht ein
späteres MTG-Ereignis nicht zulässig. Es gibt keine Teilanalyse, kein stilles
Herausfiltern der gewählten Stufe und keine automatische Kurvenumschaltung.
Nicht ausgewählte MTG-Ereignisse verhindern keine separat ausgewählte gültige
RAW-Analyse. Damit bleibt die Entscheidung für einen anderen Evaluationsumfang
beim Aufrufer statt sich aus verfügbaren Punkten zu ergeben.

Auch manuelle `adaptive-solar-support-evaluation-v1`-Eingaben werden vor **jedem
Fit**, vor Duplikatbereinigung und vor Aufgabenauswahl geprüft: oberster Record,
sämtliche Fits, sämtliche Tasks und sämtliche Provenienzrecords. Dort verbietet
`mtg_shade` dieselbe Paarung. Das optionale Metadatum `baseline_scope` darf nur
`"original_raw"` sein; OUTPUT-RAW ist ebenfalls nicht die ursprüngliche
RAW-Tabelle. Ein späterer oder ungenutzter Konfliktrecord wird nicht ignoriert.
Frei gewählte Stufenkennungen wie `mtg_shade` in `output_caps_w` sind dagegen
keine Kurvenmetadaten und bleiben gültig.

**Grenze:** Unmarkierte alte v1-Records behaupten weiterhin ursprüngliche
RAW-Eingaben. Numerische Features enthalten keine beweisbare Tabellenherkunft.
Ein Aufrufer, der Herkunftsangaben entfernt oder RAW falsch deklariert, wird
dadurch nicht nachträglich quellenzertifiziert. Die neue Prüfung verhindert
bekannte/deklarierte Scopekonflikte; sie behauptet keine Erkennung beliebig
falsch etikettierter Zahlen. Der native Import verwirft den bekannten
MTG-Kontext deshalb ausdrücklich, bevor er ihn verlieren könnte.

Beide Support-CLI-Wege geben bei Konflikt Exit 2 zurück. Eingaben und vorhandene
Berichte bleiben erhalten; es wird kein Hybridbericht veröffentlicht.

## Ausgeführte Prüfungen und Grenzen

Ausgeführt in der eingerichteten Projektvenv mit Python 3.14.4,
HA Core 2026.10.4, Testplugin 0.13.375, pvlib 0.16.1 und scikit-learn 1.9.1.
Dies ist kein Test gegen den produktiven Core 2026.11.1.
Äquivalente Aufrufe aus der Repositorywurzel mit gemäß Entwicklungsanleitung
eingerichteter `.venv`:

```bash
.venv/bin/python -m pytest -q \
  tests/test_mtg_r5_replay_regressions.py
.venv/bin/python -m pytest -q \
  tests/test_archive_replay.py tests/test_shade_replay.py \
  tests/test_replay_roundoff.py tests/test_support_evaluation.py \
  tests/test_mtg_replay_guard.py
```

Ergebnis: **42 neue und 162 vorhandene Kern-/Replaytests bestanden.** Zusammen
mit `test_archive_export.py`, `test_shade_capture.py` und
`test_mtg_shade_coordinator.py`: **314 Tests bestanden, keine übersprungenen
Tests**, JUnit unter `artifacts/mtg-r5-replay/tests.xml`. Ruff für die drei
geänderten Kernmodule und die neue Testdatei bestand.
Die neuen Tests prüfen echte AC-/DC-Exporte, zwei Stufen und Schritte,
Fehlerfallback, beide Schatten-APIs, gepinnte Subprozess-CLI, beide Support-CLI-
Eingänge, späte Konflikte, unveränderte Originale/Berichte, fehlende Abhängigkeiten,
fehlenden RAW-Forecast sowie die Ablehnung einer untergeschobenen MTG-Kurve.
Bestehende Tests erhalten beide DST-Wechsel und die Cutoff-/Rundungsverträge.

Zusätzlich wurden die drei betroffenen Funktionen vom alten Commit lokal
geladen und sechs identische Nicht-MTG-Eingaben mit den neuen Funktionen
verglichen: Forecast ohne/mit Beobachtungen, Schattenreplay `recorded`/`empty`
sowie Supportauswertung ohne/mit Trainingshistorie. Die kanonisch serialisierten
Ergebnisse waren jeweils **bytegleich**. Beide Seiten verwenden dabei dieselben
aktuellen übrigen Module und Softwaremetadaten: Das prüft die Änderung dieser
Replayfunktionen, nicht numerische Gleichheit aller parallelen R5-Korrekturen
mit dem gesamten alten Commit. Lokales Ergebnis unter
`artifacts/mtg-r5-replay/pre-mtg-equivalence.json`.

Es wurden keine bestehenden Dokumente, Coordinator-/Physik-/Capture-/Relay-/
Runtime-Trace-Dateien für diesen Teilauftrag geändert. Der Elternauftrag muss
die vorhandenen Anwender-/Vertragsbeschreibungen mit diesem Ergebnis abgleichen.
Keine produktiven Einstellungen, SSH- oder externen Reviewaufrufe und keine
Commits gehören zu dieser Prüfung. Tests belegen Mechanismen, nicht reale
Lernqualität oder Überlegenheit gegenüber Referenzprognosen.

## Nachprüfung R2: Collectionfamilie nach R5-IND-001

Die obigen 314 Tests und der damalige Receipt bleiben historische Nachweise
ihres ursprünglichen Scopes. Der unabhängige Familienreview war **nicht CLEAR**:
`R5-IND-001` bestätigte einen verbliebenen Tupel-Bypass im direkten
Supportevaluator. Sein unveränderter Originalreceipt liegt unter
`artifacts/review-r5-replay-independent/receipt.json`, SHA256
`e70a0c9028f9cdc837fdcfc5f7df1555fdf7b3a64660d55ba5cb59db1d1f4270`.

Die Gegenprobe wurde vor der Korrektur erneut ausgeführt: Sowohl
`provenance=({"baseline_scope": "output_mtg"},)` als auch
`provenance=({"mtg_shade": {}},)` wurden akzeptiert und lösten genau einen
Fit aus. Ihr jeweiliger JSON-Roundtrip hatte **dieselben kanonischen Bytes und
denselben Eingabehash**, wurde aber vor dem Fit abgewiesen. Auch verschachtelte
Listen-/Tupelcollections konnten bekannte Konfliktrecords vor der Prüfung
verbergen. Das betrifft bekannte Metadaten, nicht die Erkennbarkeit
unmarkierter numerischer Herkunft.

Die eng begrenzte Korrektur verändert nur `core/support_evaluation.py`:

- Der gemeinsame Collectionvalidator `_list` behandelt Listen und Tupel mit
  denselben Längengrenzen. Das gilt für Fits, Tasks, Fit-Samples, Istwerte,
  Versuche, Prüfplan, native Ereignisse und Provenienz. Es gibt keine
  Tupelausnahme vom jeweiligen Budget.
- Die Provenienzprüfung folgt auch verschachtelten Listen-/Tupelcollections
  iterativ. Sämtliche darin enthaltenen Metadatenrecords werden vor jedem Fit
  auf den bestehenden Scopevertrag geprüft. Für die gesamte verschachtelte
  Provenienz gilt zusammen `MAX_TASKS` als Elementbudget; jedes Collectionelement
  zählt, einschließlich Untercollections und opaker Notizen. Untergruppen
  erhalten kein jeweils neues Budget.
- Leere Collections, opake Einzelnotizen, Nichtrecordeinträge und gültige
  RAW-Provenienz bleiben zulässig. Beliebige Felder innerhalb eines
  Metadatenobjekts bleiben opak; sie werden nicht als neue Datenverträge oder
  als Beweis für unmarkierte Kurvenherkunft interpretiert. Es gibt keine neue
  Quellenfreigabe oder Forecastberechnung.

Die neue Testgruppe deckt beide Konfliktmarker in Listen, Tupeln und gemischten
verschachtelten Collections ab, jeweils zusätzlich nach kanonischem
JSON-Roundtrip und mit **null Fit-Aufrufen**. Gültige RAW-/Legacyprovenienz,
sämtliche unterstützten Evaluationscollections und native Ereignistupel werden
gegen ihre Listen-/JSON-Entsprechung byteweise verglichen. Grenzfälle prüfen
die gleichen `_list`-Budgets für beide Collectiontypen sowie vor dem Fit
abgewiesene überschrittene Fits-/Task-/Gesamtprovenienzbudgets.

Frischer Gesamtumfang: **358 Tests bestanden, 0 Fehler und 0 übersprungene
Tests**, davon 86 in `test_mtg_r5_replay_regressions.py`. Ruff für die drei
Replaykernmodule und die Testdatei sowie `git diff --check` bestanden. Die
sechs bisherigen Nicht-MTG-Äquivalenzfälle wurden am neuen Scope erneut
bytegleich geprüft. Verwendeter Interpreter und native Testversionen entsprechen
dem obigen lokalen Testsetup; es fand kein produktiver Zugriff statt.

Neue R2-Belege, JUnit und Quellhashbindung liegen ausschließlich unter
`artifacts/mtg-r5-replay/r2/`. Alte Belege und unabhängige Receipts bleiben
bytegleich erhalten. Diese Korrektur und lokale Nachprüfung erklären den
unabhängigen Finding-Receipt nicht nachträglich zu CLEAR; ein unabhängiger
Nachreview bleibt getrennt. Bestehende Dokumente und andere Autorenumfänge
wurden in R2 nicht geändert; keine Commits, SSH- oder externen Aufrufe.

Der anschließende unabhängige R2-Nachreview schloss `R5-IND-001` im konkreten
Scope: 358 Tests ohne Skips, 538 zusätzliche Preflight-Fälle in 1068 Eingabeformen,
16 bytegleiche vollständige Report-Roundtrips und 117 weitere native RAW-
Kontrollen bestanden. Das ist ein fokussiertes CLEAR der Replayfamilie, keine
neue externe Serien-, Published-MTG- oder Produktivabnahme. Die früheren
negativen Originalbelege bleiben unverändert erhalten.
