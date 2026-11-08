# MTG-Review: Korrekturen und überprüfbare Gegenbeweise

Stand: 08.11.2026, lokaler Build 0.2.25. Die erste Grok-4.7/high-Reviewserie auf
`c30e60f4380273d1e514b480d9824e3934a1865d` ist **blocked_series**: sechs native
Kontextaudits ohne Compaction/Tools, aber 23 Meldungen einschließlich Duplikaten.
Die unveränderten Originalurteile werden nicht nachträglich zu einer Abnahme.
Eine neue Serienprüfung muss den korrigierten Gesamtstand neu binden.

Dies ist überprüfbarer Sachkontext, keine Anweisung an einen Reviewer, Aussagen
ungeprüft zu übernehmen oder weitere Fehler zu übergehen. Softwaretests,
produktive Laufzeit und empirische Prognosegüte bleiben getrennte Nachweise.

## 1. HA-Schemas: echte Abhängigkeit statt Importvermutung

Die Behauptung, `probatio` sei eine nicht vorhandene Umbenennung von voluptuous,
ist für die geprüfte native Umgebung falsch. Das installierte **HA Core
2026.10.4** deklariert `probatio==0.13.0` direkt in seinen Paketmetadaten.
`config_flow.py`, `services.py` und ihre nativen Schemafehler verwenden genau
dieses von Core gelieferte Modul; es wird nicht im Integrationsbaum vendort.

Der ausführbare Gegenbeweis
`test_native_probatio_dependency_loads_flow_and_three_service_schemas` in
[`tests/test_mtg_production_regressions.py`](../../tests/test_mtg_production_regressions.py)
prüft `importlib.metadata.requires('homeassistant')`, Modulidentität, einen echten
nativen Configflow, die Registrierung aller drei Dienste und ungültige
Exportschemata. Die vorhandenen nativen Exporttests prüfen zudem Authentifizierung,
Cursor-, Größen-, Generations- und Eigentümergrenzen. Dies ist kein bloßer
Mockimport und keine behauptete vollständige Core-2026.11-Testsuite.
Die Imports bleiben deshalb unverändert; ein Rückbau auf eine nur vermutete
andere HA-Schema-API wäre keine Befundkorrektur.

## 2. Bestätigte Produktionsfehler

- **Korrigierte GHI außerhalb des Observation-Vertrags:** Der eingefrorene
  Kandidat kann bei zulässiger Roh-GHI mehr als 1600 W/m² ergeben. Diese Probe
  wird jetzt ausdrücklich abgelehnt, der berechnete Kandidat bleibt sichtbar.
  Weder Formel noch Observation-Bereich werden geändert; insbesondere kein
  nachträgliches Clipping oder Fit anhand von PV-Fehlern.
- **Fehlerisolation:** Ein unerwarteter optionaler MTG-Fehler darf den bereits
  berechneten gültigen RAW-Forecast nicht unterdrücken. Er liefert einen expliziten
  RAW-Fehlerfallback, übernimmt keine teilweise mutierten MTG-Tabellen und
  archiviert keine erfundenen drei erfolgreichen Arme. Fehlende aktuelle
  MTG-Arme bleiben im Monitor fehlend, kein älterer Erfolgsersatz.
- **Diagnose-Download:** Die nicht mutierende rekursive Redaktionskopie entfernt
  MTG-Entity-/Pfadbindungen. Operative Sensorattribute und ausdrücklich private
  Originalexporte behalten ihren eigenen Vertrag.
- **Konfigurationsroot-Alias:** Der HA-Reader vertraut nur dem ausdrücklich
  übergebenen nativen `hass.config.config_dir`; der SSH-Writer nur dem festen
  `/config`-Root. Nur dieser Root wird kanonisiert. Suffix-/Dateisymlinks bleiben
  gesperrt, ebenso Traversierung und ungültige Dateien. Es werden keine neuen
  Rechte, Hostkeys oder Dockerzugriffe vorausgesetzt.

Grenzen, Zustandsnamen und Rückweg stehen im
[MTG-Vertrag](../technik/mtg-schattenlernen.md). Die Regressionen prüfen unter
anderem exakt 1600 gegenüber 1600,000001 W/m², RAW-Erhalt, Originalhashes,
native Rootalias-Aufrufer und echte lokale Writerdateioperationen.

## 3. Bewusst erhaltene Verfügbarkeits- und Lückenverträge

**Tagesvergleich:** Der [Vergleichsarchivvertrag](../technik/model-comparison-archive.md)
definiert ausdrücklich den ersten echten Versuch je Quelle und lokalem Tag ab
18 Uhr, einschließlich `unavailable`. Ein späterer Erfolg ersetzt diesen Versuch
nicht. Das wahrt den vorgegebenen Origin und seine Ausfallmissingness; ein
Ersetzen nur erfolgreicher Fälle wäre eine andere Aufnahmepolitik. Wetterissue,
Rechenzeit und tatsächlicher Empfang bleiben getrennt. Andere spätere
Originalausgaben können im laufenden Originaljournal vorhanden sein, ohne den
einmaligen Tagescapture umzuschreiben.

**Schattenexport:** Ein nicht archivierter Rechenschritt bleibt als Sequenzlücke
sichtbar. Ein Rollback der Sequenz-/Vorgängerkennung würde insbesondere einen
veröffentlichten, aber nicht archivierten Lernzustand verbergen. Tests prüfen
Berechnungs-, Serialisierungs-, Queue- und Diskfehler; ein Replayer darf dann
keine vollständig belegte Episode behaupten. Eine sichtbare Lücke ist keine
Behauptung einer lückenlosen Rekonstruktion.

**GHI-Rollen:** Korrigierte GHI definiert Clearness und P0/P1 nur für die zusätzliche
MTG-Lernreferenz. Die echte Forecastengine erhält weiterhin Roh-GHI für den
bestehenden kurzfristigen lokalen Nowcast, gleich für alle drei Vergleichsarme.
Es gibt keinen zweiten Satellitenkorrektur-Gain im Forecast. Ein nativer Spy auf
die echte Engine prüft diese Eingaben; das beweist weder Biasfreiheit noch
Genauigkeitsgewinn. Der eingefrorene Höhenbereich wird bereits im Kern geprüft,
die Formel benennt ihn nun auch ausdrücklich und verwendet Sonnenhöhe in Grad.

## 4. Dokumentation und historische Nachweise

MTG-Option, zusätzlicher Store und native Ganzstück-Teilstützung sind ausdrücklich
**nicht im Marketplace-Release 0.2.24 enthalten**. Die neuen Quellverträge gelten
für den lokalen Build 0.2.25; historische Installations-/Reviewnachweise werden
dadurch nicht verlängert. Der administrative Löschplan berücksichtigt auch
einen jemals angelegten `mtg_shade_v1`-Store und getrennte Sicherungskopien.

Die Archivplanung trennt die ausgelieferten Actuals-Timer alle sechs UTC-Stunden
von stündlichen Referenzen. Der negative historische Gesamtaudit mit 102/113
bestandenen Gates enthält elf negative **Instanzen** aus sechs Gateklassen:
vier globale, vier Snapshot- und drei Schattentabellenprüfungen. Die
[Releasebeschreibung](../releases/release-0.2.24.md) zählt alle elf ohne private
Eintragskennungen auf; Zahlen, Kriterien und negative Originale sind unverändert.

## 5. Offline-Tooling und getrennte Supportgruppen

Bestätigte Toolingfehler und ihre Geschwisterfälle:

- Der Satelliten-Livebericht band nur Dateinamen statt Capturebytes. Jetzt werden
  relative Pfade, Bytezahlen und neu berechnete SHA256 der vollständigen Dateien
  vor dem Lesen und vor Veröffentlichung geprüft. Auch Exportdrift wird abgewiesen.
- Der anschließende unabhängige Nachreview fand den Geschwisterfall **IF-001**:
  Istwerte aus Revision A konnten mit dem später neu gelesenen Dateihash B
  bescheinigt werden. Parsing und Hash verwenden jetzt denselben begrenzten
  Rohsnapshot; Append oder Austausch bis zur Veröffentlichung bricht den Lauf
  ab. Die verwendeten lokalen Code-/Studienparserpins werden vor Nutzung gebunden
  und erneut geprüft. Negative Originalbelege bleiben erhalten; bei stabilen
  Eingaben bleiben Aufgaben und Scores unverändert.
- Der weitere Nachreview fand **IF-002** an der früheren Importgrenze: Schon
  geladener Code A konnte vor dem ersten CLI-Import durch Datei B überholt sein.
  `main()` verweigert nun ungebundene Vorimporte, Aliase und fremde Ursprünge
  mit einer ausdrücklichen Fresh-CLI-Anforderung, statt aktuelle Diskbytes als
  alten Speicherstand zu bescheinigen. Frische Standalone-Aufrufe und stabile
  Wiederverwendung einer zuerst gebundenen CLI bleiben nutzbar; reine Reader und
  der Monitor bleiben auch im üblichen importierten Analysekontext verwendbar.
- **IF-003** ergänzte die direkte Callbackinventur: Auch `read_capture` wird im
  Live-Modus vor Nutzung und Veröffentlichung an einen gepinnten Studienowner
  gebunden. Export verlangt diesen dort unbenutzten Callback nicht. Eine
  AST-Regression gleicht sämtliche direkten Readeraufrufe und Konstanten ab.
- Das explizite Rust-Projektionsgate prüfte nur einen historischen Fabrikstand.
  Es läuft jetzt zusätzlich gegen das aktuelle Fabrik-/Verbraucherpaar; die
  Runtime-Allowlist und die tatsächlich differenziell geprüften Paare müssen
  übereinstimmen. Schon zuvor vorhandene aktuelle Live-Differentialtests sind
  kein Ersatz für diese ausdrückliche Pinbindung. Unqualifizierte Semantik bei
  ansonsten korrekten Integritätspins verwendet den Pythonpfad, nicht native
  Konfigurationsbeweise. Quellen-/Manifest-/Binärdrift bleibt ein harter Fehler.
- Der MTG-Monitor mischte vollständige und partielle Aufgaben in einem
  Vergleichszähler. `support_groups.complete`, `.primary` und `.partial` führen
  jetzt getrennte Nenner, Gewinne/Verluste/Gleichstände und Scores. `primary`
  überlappt die beiden anderen Gruppen und wird nicht dazuaddiert. Teilstützung
  bleibt als native Ganzdelta-Diagnose erhalten, kein Complete-only-Verwerfen.
  Das fehlende 30-Minuten-Minimum für das Primaryflag ist ebenfalls korrigiert.

Andere Meldungen wurden am unveränderten Ausgangsstand widerlegt, statt auf
Verdacht zusätzliche Regeln einzubauen:

- `actual_quality.build_quality` zieht den realen Abschlusszeitpunkt nach der
  Prüfung erneut; `qualify_actuals` übergibt keinen rückdatierten
  `generated_at`. Ein historisches `as_of` ist nicht der Qualitätsreceipt.
- Der bereits verwendete `MeasurementIndex` entfernt `observed_at > as_of`
  vor Support und Score. `blocks()` begrenzt die größte einzelne Innenlücke
  bereits auf 288 Sekunden, unabhängig von längeren Resttagfenstern.
- Die Retentionsvorlage ist laut bestehendem Host-/Kalendervertrag bewusst ein
  **lokaler** Termin um 03:37; nur die Aufnahmejobs haben physische UTC-Kadenz.
  Native Kalenderregressionen prüfen die 23-/25-Stunden-Abstände. Ein Wechsel
  nach UTC wäre eine Vertragsänderung, keine Korrektur einer fehlenden Angabe.

Die Gegenbeweise und Regressionen liegen in `tests/test_mtg_monitor.py`,
`tests/test_satellite_nowcast.py`, `tests/test_native_quality_backend.py`,
`tests/test_qualify_actuals.py`, `tests/test_archive_timer_calendars.py` und dem
expliziten Gate `rust/archive_probe/tests/test_projection.py`. Echte Rusttests
benötigen die ausdrücklich gebaute Bibliothek; übersprungene Fälle sind kein
nativer Nachweis. Weitere Einzelheiten:
[Shadowwerkzeuge](../archiv/satelliten-nowcast-shadow.md),
[Qualitätsbackend](../archiv/native-qualitaetsbackend.md).

Eine zusätzliche Taktregression reproduziert Antwortlatenz im kontinuierlichen
Collector: Die Satellitendeadline wird am tatsächlichen Versuchsbeginn
verankert. Das erhält die nominale 600-Sekunden-Fälligkeit bei 300-Sekunden-
HA-Polls, auch nach Fehlversuchen; keine zusätzliche parallele Abfrage und keine
Änderung der ursprünglichen Zell-/Empfangszeiten.
