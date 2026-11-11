# MTG-Review: Korrekturen und überprüfbare Gegenbeweise

Stand: 09.11.2026, lokaler Build 0.2.25. Die erste Grok-4.7/high-Reviewserie auf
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

## 6. R2: Befunde, Gegenbelege und erhaltene Grenzen

Auch die zweite Grok-4.7/high-Serie auf
`6395545ee1d1cd87f4358c82a29ce511b909e03f` bleibt **blocked_series**: 15 Meldungen,
sechs gültige native Kontextaudits ohne Tools/Compaction. Die folgenden
Korrekturen und Gegenbelege ändern dieses Originalurteil nicht. Eine nächste
Abnahme benötigt einen neuen gebundenen Stand und tatsächlichen Nachaudit.
IDs sind nur zusammen mit der Partition eindeutig.

| Partition / ID | Fachliche Einordnung und überprüfbarer Vertrag |
| --- | --- |
| production / AS-001 | Der Providerparser hat ausdrücklich die konservative Positivgrenze 1600 W/m². Größere interne `WeatherPoint`-Grenzen qualifizieren keine echten Providerstunden darüber. Die Dunkelstundenpolicy verlangt weiterhin alle drei Komponenten in `[-1,0]` und durchgehend höchstens −6°; keine Dämmerungsnullung oder erfundene Nachtabdeckung. [Vertrag](../technik/forecast-repairs.md#1-kleine-negative-nachtstrahlung). |
| production / AS-002 | Unmarkierte Legacyintervalle werden nicht nachträglich als kontrollqualifiziert bescheinigt. Gleichgebundene Bestandsnutzung verlangt die dokumentierte externe Betreiberqualifikation. Erstmaliges Binden/Ändern einer Kontrollquelle ändert dagegen den Historyfingerprint und übernimmt keine Altlabels. Native Restore-/Quellenwechseltests prüfen gerade diesen Unterschied; keine heimliche Zertifizierung oder pauschale Historienlöschung. |
| production / AS-003 | Schattenquartale, Freigabetage und täglicher Drift laufen vertraglich in UTC. Das sind nicht zugesagt unabhängige lokale Sonnentage. Ein Wechsel auf lokale Tage wäre eine Änderung des beauftragten Modells. |
| production / AS-004 | Korrigierte Lern-GHI und roher kurzfristiger GHI-Nowcast sind die beauftragten unterschiedlichen Rollen. Drei echte Enginearme erhalten dieselbe rohe Umwelt, keinen zweiten Satellitengain. Effektive Transmission und Nowcast können trotzdem Modellverzerrungen kombinieren; Biasfreiheit/Güte sind nicht bewiesen. Kein Refit oder stiller Rollenwechsel. |
| production / AS-005 | Cachewetter behält seinen alten realen Empfang und die 12-h-Grenze. Originalexport, Vergleichsarchiv und Diagnose erhalten Provenienz; dem kompakten Lernvektor fehlen eigene Alters-/Cachemerkmale. Dieses Diagnose-/Modellierungslimit bleibt ausdrücklich offen. Tatsächlich gelieferte degradierte Ausgaben aus Benchmarks zu entfernen würde Ausfälle der operativen Politik verbergen. [Abgrenzung](../technik/forecast-resilience.md#wettercache-und-abruffehler). |
| tests-2 / AS-001 | Der vorgelagerte Powerblend 0,5 ist unabhängig von der Zeitkonstante 0,75 h. Das korrekte Restzellintegral integriert genau dieses bereits geblendete Residuum; Qualitätskurven runden lediglich die Ausgabe. Die GHI-Korrektur hat einen anderen Vertrag. Eine Verdopplung wäre kein Integrationsfix. [Parameter](../technik/implementation-contract.md#lokale-eingaben-und-nowcast). |
| tests-2 / AS-002 | Zusätzliche Polls/Republikationen eines gehaltenen nativen HA-Integrals können wirklich Energie vor dem ausgewiesenen Anker bis in Join/Fit einschleusen. Das vorhandene native Gegenbeispiel ist absichtlich negativ und bleibt erhalten: dieser Pfad ist **nicht behoben oder sicher**. Der qualifizierte Quellenvertrag schließt ihn aus beziehungsweise verlangt echten externen Resync. Eine allgemeine Ausgangskappe oder Momentanleistung beweist den Rechencommit nicht. [Quellengrenze](../technik/measurement-validity.md). |
| tests-2 / AS-003 | Die tatsächlich veröffentlichte Statuspolicy enthält bereits die getrennten 1/5-s-Kontinuitätsgrenzen und `max_partial_support_gap_seconds=288` samt `partial_support_does_not_assert_continuity`. Join/Fit prüfen 92 %, Ränder und 288 s unabhängig. Weder 1/5 s auf 288 s erweitern noch gültige native Teilstützung pauschal entfernen. |
| tooling / AS-001 | Mehrteilige Stundenwerte belegen keine erst nach Summierung gemeinsam gekappte Ausgangskurve. Ein Stundenclip ist nicht gleichwertig: zwei Arrayfolgen `[400,400,0,0]` Wh ergeben bei gemeinsamer 2000-W-Kappe korrekt 1000 Wh, nicht 1600 Wh. Stundenaggregation benötigt explizite Topologie/Provenienz; andernfalls native synchrone Viertelstunden verwenden oder den Ausgangsvergleich unqualifiziert lassen. |
| tooling / AS-002 | `evaluate.main` muss sein geparstes `as_of` auch an die Vergleichsarchivvalidierung weiterreichen. Das native Score-Issuegate blockierte spätere Ausgaben bereits vorher; bestätigter Validierungsfehler ist nicht bestätigte Score-Leakage. Der bestehende Loader lehnt ein Gesamtarchiv mit nachzeitigen Receipts geschlossen ab, statt einzelne Snapshots heimlich auszuwählen. |
| tooling / AS-003 | Das konstruierte NON-OK-Relayhandoff wird vom echten Parser/Dateireader als `latest_attempt_failed` gelesen. Genannte Erfolgsfelder sind dort nicht erforderlich. Der Fehlerersatz ist beabsichtigt; einen alten Erfolg weiterzubenutzen oder einen neuen Satellitenrequest/-empfang zu erfinden wäre falsch. |
| tooling / AS-004 | Die vorgesehene getrennte Messinstallation liegt unter `helper/scripts` und `helper/bootstrap`, nicht im unveränderten Repoimportpfad. Die unveränderte native Prozessprobe erzeugt dort einen vollständigen Sidecar. Falsche Einrichtung lässt Zusatztelemetrie ausfallen; fehlende Marker sperren deren Messabnahme, nicht den eigentlichen Archivjob. |
| integration / AS-001 | Ein konstantes originales Zellmittel über exakt den gemessenen Support zu integrieren ergibt dieselbe Baseline wie der reguläre Join. Neue Vollfeatureproben prüfen diese Identität und ganze Energiedeltas. Teilmessmittel sind dennoch kein bewiesenes vollständiges Stundenmittel: Samplingbias bei nichtzufälligen Randlücken bleibt eine [ausgewiesene Näherungsgrenze](../technik/measurement-learning.md#nur-lokaler-build-0225-kleine-echte-unterbrechungen-lokal-behandeln). |
| integration / AS-002 | Bestätigt: RAW-Bias-Kandidaten wurden vor MTG-Ersetzung berechnet. Die ausgewählte aktive MTG-Stufe wird deshalb vom optionalen RAW-Early-Bias-Shadow ausgeschlossen und als `excluded_inverters` diagnostiziert, auch während eines einzelnen RAW-Fehlerfallbacks. Andere Stufen/MTG aus bleiben unverändert. Vergleichs-/Originalexporte erhalten Fehlendheit statt eines falschen Paars. Die drei eigenen MTG-Arme bleiben getrennt erhalten. |
| integration / AS-003 | `hacs.json` enthält bereits `homeassistant: 2026.10.2`. Der native Core-Manifestvertrag besitzt keinen solchen Schlüssel; ihn in `manifest.json` einzutragen wäre kein wirksames Mindestversionsgate. Manuelle Installation auf älterem Core ist damit nicht abgesichert und wird nicht behauptet. |

Die neuen nativen Regressionen in `tests/test_mtg_production_regressions.py`
prüfen die Shadow-Teilmenge einschließlich AC-Geschwisterstufe, ausgeschaltetem
MTG und explizitem MTG-Fehlerfallback über Coordinator, Originalexport und
Vergleichsaufrufer. Original-RAW-Archiv und operative Kurve bleiben eigenständig.
Die vier Gegenbelege zu Originalzellen und Metadaten sind keine umfassende
Versionsmatrix, keine Quellenzertifizierung und keine empirische Modellabnahme.

Die drei stündlichen Aufnahmewege (`entry_ids`, `reference_entry_ids`, mehrere
`wh_period_entities`-Arraygruppen) verlangen jetzt bei mehreren Beiträgen
`hourly_aggregation=independent_outputs|shared_output_prelimited`, kanonische
`measurement_boundary` und eine nichtleere `measurement_boundary_evidence`.
`shared_output_prelimited` erklärt eine **bereits gemeinsam begrenzte Summe**,
nicht bloß separat begrenzte Arrays. Das bleibt eine prüfpflichtige Deklaration,
keine automatische Zertifizierung. Unklare/noch gemeinsam zu begrenzende
Stundensummen werden vor Aufnahme abgewiesen, auch bei direkten Builderaufrufen;
keine Nullkurve, kein Append und kein erfundener Ausfallsreceipt. Singleaggregate,
Dayunion innerhalb einer Arraygruppe und native Viertelstundenkappen behalten
ihre bisherigen Verträge. Alte mehrteilige Stundenmappings benötigen eine
explizite belegte Migration, keine automatische produktive Umetikettierung.

Die echten CLI-Regressionen in `tests/test_capture_ha.py` und
`tests/test_comparison_archive.py` prüfen Konfigurationsabbruch vor Zugriff,
Original-/Reporterhalt und dasselbe `as_of` bei Archivmaterialisierung und
Evaluation. Derselbe gemischte Gesamtexport bleibt bei früherem Stichtag
unzulässig und wird erst mit zulässigem späterem Stichtag lesbar; der Fix
behauptet keine nachträgliche Einzel-Snapshotselektion.

## 7. R3: Originalurteil erhalten, Fehlerfamilien korrigiert

Auch die dritte Grok-4.7/high-Serie auf
`93e5815fa596d9042f0b5162e4d6533936ad2635` bleibt historisch
**blocked_series**: 16 Meldungen aus sieben gültigen nativen Kontextaudits,
keine Auditfehler oder Compaction. Die folgenden Korrekturen und Gegenbeweise
vom 10.11.2026 ändern dieses Originalurteil nicht. Ein neuer Gesamtstand
benötigt eigene Quellen-, Test-, Paket- und Reviewbindungen.

| Fehlerfamilie | Resultierender Vertrag und Regression |
| --- | --- |
| RAW-/MTG-Storeerhalt | Beschädigte aktuelle RAW-Schattentabellen sperren den Primary, statt ihn mit einer leeren Tabelle zu überschreiben. Abweichende MTG-Bindungen bleiben auch nach erfolgreichem Setup, verzögertem Save und Close unverändert nur lesend. Zurückschalten auf die ursprüngliche Bindung kann deren Profil wieder laden. |
| Schattenphasen im Holdout | Regimetrennung und chronologischer Schnitt erfolgen vor dem trainingsgebundenen Schattenfilter. Validierung und Kalibrierung dürfen den Trainingsfilter nicht rückwirkend bestimmen; historische Vorhersagen berücksichtigen die tatsächliche Issue-Verfügbarkeit. [Lernzeitprüfung](mtg-lernzeit-pruefung.md). |
| Nowcast-Gegenbeweise | Leistung und Teilenergie verwenden veröffentlichte Zellmittel, keine behauptete kontinuierliche Substundenkurve. Neue −300/0/+300-W-Residuen prüfen die GHI-adjustierte Momentanreferenz. Ein echtes Leistungsresiduum wird nicht pauschal unterdrückt; Blend 0,5 und Tau 0,75 h bleiben unverändert. |
| Dokumentation | First-sample-wins statt späterer Viertelstundenersetzung; gültige positive Wettertupel bleiben gültig; die zwei additiven Diagnosemethoden sind namentlich abgeglichen; 288-Sekunden-Teilstützung bleibt ausdrücklich dem lokalen Build 0.2.25 zugeordnet. Historische 0.2.24-Belege bleiben begrenzt. |
| Ensembleauswahl | Das deklarierte Quorum wird bereits mit `ceil(expected_members * quorum)` geprüft. Ein ausdrücklich reduziertes Quorum verlangt nicht nachträglich alle Mitglieder. Die Auswahlkennung beschreibt nun genau dieses Quorum statt irreführend vollständige Mitglieder zu behaupten. |
| Neuester Archivversuch | Sequenzen sind nur innerhalb einer Generation vergleichbar. Gleichzeitige neueste Receipts verschiedener Generationen werden in beiden Replaywegen, Monitor und Satellitenvergleich als mehrdeutig abgewiesen, statt einen stillen Gewinner zu wählen. |
| SSH-Quellenroute | Quelle und HA-Ziel sind verschiedene Verbindungen. Bestehende explizit eingerichtete Source-Aliase bleiben verwendbar; `--source-ssh-config` erlaubt eine ausdrücklich gewählte Konfiguration einschließlich `/dev/null`. Strikte Hostprüfung und fehlende Agentweiterleitung bleiben erhalten. [Transportgrenze](../archiv/satelliten-nowcast-shadow.md#10-r3-werkzeugnachtrag-empfangsordnung-quorum-und-getrennte-ssh-routen). |
| Tatsächliche Anwendung und Tageswerte | `mtg_profile` bezeichnet den vorgesehenen Profilpfad, nicht einen Residualfehler. RAW-Fit und tatsächlich angewandtes Modell sind getrennt. Tages-Snapshots und Administratorrestore können die ursprüngliche MTG-Modell-/Stufenbindung erhalten; Altwerte bleiben ausdrücklich unmarkiert, nicht rückwirkend mit heutigen Optionen etikettiert. [Provenienzvertrag](../technik/mtg-tagesprovenienz.md). |

Verhaltenstests stehen insbesondere in `tests/test_mtg_store_provenance_regressions.py`,
`tests/test_tooling_r3_regressions.py`, `tests/test_learning.py` und
`tests/test_irradiance.py`. `tests/test_mtg_gap_recovery.py` prüft native
60-/120-Sekunden-Unterbrechungen, unmittelbaren Wiederanlauf mit frischen gültigen
Paaren, erhaltene freigegebene Profile und unverfälschte Energiedifferenzen.
Die punktuelle MTG-Aufnahme benötigt keine lückenlosen Stunden oder Tage; der
allgemeine 92-%-/288-Sekunden-Energie-Teilsupport ist davon unabhängig.

Der auf alle Solarflächen erweiterte Auftrag verwendet je Eintrag eine gemessene
AC- oder DC-Ausgangsstufe. Getrennte Einträge behalten eigene Stores und Profile;
Strings an einem gemeinsamen Messausgang teilen weiterhin ein Profil. Kein
Import fremder Endtabellen, keine numerische Gate-Aufweichung und kein neuer Fit
der eingefrorenen Satellitenkorrektur. Native lokale Tests, produktive Aktivierung
und empirische Prognosegüte bleiben getrennte Nachweise.

## 8. R4: weitere Aufruferkorrektur und erhaltene Modellierungsgrenzen

Die R4-Serie auf `f8c9cd331c878a93b8b685f29e195e776885ace2` bleibt
**blocked_series**: zehn Findings aus sieben gültigen nativen Teilprüfungen und
zwei zusätzliche Auditfehler. Weder lokale Gegenbeweise noch die folgenden
Korrekturen schreiben dieses Originalurteil um.

| Partition / ID | Fachliche Einordnung und Konsequenz |
| --- | --- |
| production / AS-001 | Unsichere Wiederveröffentlichung gehaltener Integralwerte ist eine reale, schon dokumentierte Quellenvertragsgrenze. Kein universeller Integratorfix und kein Schutz durch bloße Kappen behauptet. Gültige native Nullberichte werden nicht durch ein neues Wertwechselgate ausgesperrt; unbekannte/gepufferte Quellen benötigen gesicherten externen Resync. Punktuelles MTG-Lernen bleibt vom Energie-Stundenlabel getrennt. |
| production / AS-002 | Höchstens 128 Originalberichte einschließlich Umweltwerten sind der bestehende Ressourcenvertrag, keine Zusage vollständiger 15-Minuten-Stützung. Fehlende Kürzungstransparenz wird durch Budget-/Leistungszeitspannen-Diagnosen ergänzt; Gewichte, Berichtslimit und Modell bleiben unverändert. |
| production / AS-003 | Der kompakte Lernvektor konditioniert nicht auf Wetterempfangsalter/Cachezustand. Das bleibt eine dokumentierte Modellierungsgrenze, keine bestätigte Zukunftsleakage oder behauptete Biasfreiheit. Ursprünglicher Wetterempfang und degradierte operative Ausgaben bleiben sichtbar; kein nachträgliches Entfernen ungünstiger Ausgaben aus Benchmarks oder stiller Featureumbau. |
| tests-2 / AS-001 | Der behauptete Indexfehler ist mit echtem pvlib für alle sechs parametrisierten Fälle widerlegt: der vollständige Helfer erzeugt drei Nachbartage, `[1]` ist jeweils vorhanden. Der Einfenster-Mock beschreibt einen anderen Fall. Keine vorsorgliche Änderung gültiger Dämpfungsphysik oder der bestehenden Tests. |
| tests-2 / AS-002 | Die frühere Tageslicht-Viertelstundengrenze belegte nicht den Frühjahrssprung. Echte 01:50-CET-/03:10-CEST-Zeitpunkte, UTC-Dauer/-Quartale, SPA-Nachtgeometrie und Aufnahmeablehnung ergänzen die erhaltene Tageslicht-/Herbstabdeckung. [Nachweise](mtg-r4-dst-pruefung.md). |
| documentation / AS-001/002/004 | Verbliebene DC-only-Verweise sind auf die tatsächlich gemessene AC-/DC-Stufe samt jeweiliger Effizienz/Verlusten/Kappe berichtigt. Die physische SQLite-Obergrenze ist insgesamt 136 MiB bei 64 MiB logischem Ereignislimit, nicht 64+136 MiB; das Datei-plus-Journal-Budget bleibt 272 MiB+64 KiB. |
| documentation / AS-003, zusätzlicher Pipelinebefund | Nicht bloß eine Textabweichung: Der Coordinator filterte den Joinbestand schon gegen seine heutige Schattentabelle vor dem kausalen Lerner. Dieser operative Vorfilter entfällt. Regime-/Blockgrenzen und Trainingsphase werden weiterhin im Lerner bestimmt; Endpointfenster behalten ihre archivierte Phasenkonsistenz. Direkter `shading=`-Join bleibt eine ausdrücklich aktuelle Diagnose, keine unabhängige Fitbewertung. |
| learning-interfaces / AS-001 | Aktivierte separate MTG-Ausgangsbindungen dürfen keine Leistungs-/Energiemessung anderer konfigurierter Stufen oder bekannte Umwelt-/Kontrollrollen verwenden. Eigene Ausgangsleistung und echte separate Outputbindung bleiben zulässig; RAW-Fingerprints unverändert. |

Die [Quellen- und Aufruferprüfung](mtg-r4-laufzeitpruefung.md) trennt diese
Entscheidungen und prüft Coordinator → Join → Fit → Originalexport → Replay auch
für verschobene Endpointfenster. Zehn Pipelinefälle reproduzieren den alten
Gegenwartsfilter; lokale erfolgreiche Tests sind weiterhin keine Produktiv- oder
Prognosegüteabnahme.

Die zwei fehlenden Reviews sind getrennte Transportprobleme: einmal HTTP500
„at capacity“ ohne erfolgreichen Abschluss, einmal ein natives `retry_state`
nach Benutzerbytes mit Responsebody-Dekodierfehler. Es gibt keinen belegten
Credential-/Quota-/Invalid-model-Fehler. Der Parser bleibt strikt; weder ein
späteres `end_turn` noch Modellidentität allein heilt den fehlerhaften Stream.
[Originaldiagnose und Ablehnungsregressionen](mtg-r4-reviewaudit.md).

Keine der Quellen-/Modellierungsgrenzen wird durch zusätzliche Messlücken-
Wartefristen, künstliche Frische oder erfundene Energie gelöst. Der technische
MTG-Start benötigt weiterhin keine lückenlosen Stunden/Tage oder statistische
30-Tage-Prognoseabnahme; tatsächliche Software-/Transport- und Betriebsnachweise
bleiben davon getrennt erforderlich.

## 9. R5: Gegenbeweise, RAW-Scope und erhaltene Ausschlüsse

Die R5-Serie auf `81c1504fd78f4ed628eadce5f52591e11dfa6103` wurde vollständig
und separat nativ auditiert: **neun gültige Teilprüfungen, null Auditfehler,
zehn Findings, `blocked_series`**. Die folgenden lokalen Gegenbeweise und
Korrekturen ändern dieses Originalurteil nicht und sind keine neue Gesamtabnahme.

| Partition / ID | Einordnung und resultierender Vertrag |
| --- | --- |
| tests-1 / AS-001, tests-2 / AS-001, documentation / AS-001 | Alle drei Physikbehauptungen mit echter manifestgebundener pvlib 0.16.1 widerlegt: ASHRAE clippt bereits negative Werte und abs(AOI)≥90°, `poa_components` begrenzt Direktstrahlung auf ≥0. Diffusstrahlung wird nicht durch negatives Direktlicht ausgelöscht. Faiman vor IAM kann bei IAM=0 thermisch P1<P0 ergeben; `low_beam` verhindert dann eine Tabellenänderung. Physikquelle unverändert, echte Clip-/Referenzregressionen ergänzt. [Gegenprüfung](mtg-r5-physikpruefung.md). |
| tooling / AS-001/002 | Keine bestätigten öffentlichen Codefehler: Die Relay-Unit ist ausdrücklich hostbezogen anzupassen, kein automatischer venv-Installer. Der Telemetrieaufsatz kopiert seine drei Helfer absichtlich in `helper/scripts/` und `helper/bootstrap/`; der Repositorypfad `tools/` ist die Kopierquelle, nicht der installierte Hookpfad. Beide Codepfade bleiben unverändert. [Explizites Kopierlayout](archiv-laufzeittelemetrie.md#gepinnte-bestehende-installation-einmal-beobachten). |
| tooling-interfaces / AS-001 | Bestätigt: Nur vollständig geprüfte Recorderstunden mit ausschließlich `curtailed`-Ausschluss werden zusätzlich als neutrale Records mit `power_w=null` gelesen. Abregelung bleibt aus dem Evaluationsnenner ausgeschlossen statt fälschlich als `missing_actual` zu zählen. Keine positive Energie, Rückdatierung oder Ersetzung von Reset-/Abdeckungs-/Revisionsnachweisen. Vollständige Tagesorigins bleiben getrennt erforderlich. [Istwertprüfung](mtg-r5-istwertpruefung.md). |
| selection-interfaces / AS-001 | Bestätigt: Die Zwischenhostuhr darf einen intern gültigen echten Versuch nicht zum Transportfehler umschreiben. Receipts bleiben erhalten; HA prüft Zukunft und Alter weiter strikt. Der Nachreview fand außerdem unbehandelte Struktur-/UTC-/Rekursionfehler, die den alten Erfolg stehenließen; sie werden innerhalb der Quellvalidierung als Fehlerhandoff weitergereicht. Pfadkollisionen bleiben davor gesperrt. [Relayprüfung](mtg-r5-relay-pruefung.md). |
| selection-interfaces / AS-002 | Bestätigt: Endpunktfenster erhalten das schon vertragliche finale Budget von fünf Sekunden je Stunde ihrer echten Zieldauer. Aufbau bis höchstens 6,25 Sekunden, abschließende zeitanteilige Prüfung vor Forecastauswahl. Keine strengere frühe Teilkettenprüfung, keine Fensterverlängerung nach schlechten Prognosen und keine Energie in Lücken. [Endpunktprüfung](mtg-r5-endpunktpruefung.md). |
| integration / AS-001/002 | Bestätigt: Schattenreplay prüft bei MTG weiterhin die ursprüngliche RAW-Kette, ausdrücklich gegen `raw_result`, nicht gegen die operative MTG-Kurve. Ergebniskennzeichnung unterscheidet RAW-Abnahme und `published_mtg_replay=not_evaluated`. Der Standard-Vollreplay lehnt MTG weiter ab. Supportimport und bekannte deklarierte Konflikte manueller Inputs werden vollständig vor jedem Fit abgewiesen, statt MTG-Baselines mit RAW-Fits zu paaren. [Replayprüfung](mtg-r5-replay-pruefung.md). |

Die Korrekturen verändern weder die eingefrorene Satellitenformel noch
Schattenlern-, Residual- oder Quellenqualitätsgates. Uhrversatz ist kein neuer
Quellenempfang; ein neutraler Abregelungsmarker ist kein Energielabel; eine
RAW-Replayabnahme bestätigt keine MTG-Prognose. Unmarkierte manuelle Altinputs
bleiben Herkunftsbehauptungen des Aufrufers, keine aus Zahlen bewiesene Quelle.
Die lokalen Nachreviews bestätigten zusätzlich einen Tupel-Bypass bekannter
Provenienzkonflikte sowie einen Rohrevisionsvergleich aus, der beim Wechsel
zwischen Abregelungsmarker und positivem Istwert übersprungen wurde.
Beide Geschwisterfehler sind korrigiert: Collectionformen werden nun vor jedem
Fit konsistent geprüft; verfügbare
Rohrevisionen werden vor jeder Statuspräferenz und unabhängig von der
Capture-Reihenfolge verglichen. Spätere Evidenz bleibt bis zu ihrer tatsächlichen
Verfügbarkeit wirkungslos. Die ursprünglichen negativen Belege bleiben erhalten.
Gezielte Tests und Nachreviews ersetzen keine abschließende integrierte
Quell-/Paketprüfung oder neue externe Annahme des resultierenden Standes.

## 10. R6: zwei Codekorrekturen, drei Gegenbeweise und eine Transportgrenze

Die R6-Serie auf `63051b91383895180b84c978858fceda0b5e88c3` bleibt
**blocked_series**: sechs Findings, neun gültige native Kontextaudits,
keine Auditfehler, Tools oder Compaction. Die folgenden lokalen Einordnungen
vom 11.11.2026 ändern das Originalurteil nicht. Die drei Korrekturpakete sind
nach separaten unabhängigen Nachprüfungen zusammengeführt; der neue integrierte
Quell-/Test-/Paketstand und eine nächste externe Serienannahme sind eigene,
noch nicht durch diese Familiennachweise erbrachte Prüfungen.

| Partition / ID | Einordnung und resultierender Vertrag |
| --- | --- |
| learning-interfaces / AS-001 | Als behauptete Zukunftsleakage widerlegt: Eine Messung um 10:04 kann bei tatsächlicher Lernentscheidung und Wetterempfang um 10:05 kalibriert werden. `available_at=10:05` hält die Probe vorher unsichtbar. Den Cutoff auf die Messzeit zu verschieben würde zusätzlich Wetteraltersgates verändern. [Zeitgegenproben](mtg-r6-endpunktpruefung.md#as-001-keine-probezeit-vintagepolitik-hinzufügen). |
| learning-interfaces / AS-002 | Bestätigt und korrigiert: Der gemeinsame Join prüft Minimum und Maximum aller positiv zum gemessenen Support beitragenden Schattenfaktoren. Nichttransitive Erstzellvergleiche lassen keine Spanne über 0,10 mehr durch; reine Gapzellen liefern weder Werte noch Sperrgründe. Ganze Messdeltas, Zeit-/Phasen-/Quellengates bleiben erhalten. [Endpunktnachweis](mtg-r6-endpunktpruefung.md). |
| learning-interfaces / AS-003 | Bestätigt und korrigiert: Der Radius verwendet das veröffentlichte Trainingsmodell, nicht frühere Teilfits. Die erste gewählte Kalibrierorigin muss alle Trainingslabels bereits kennen; Stunden-/Tagesstützung wird danach erneut geprüft. Sonst bleibt die aktive Punktprognose ohne Band. Aktivierungsreplay und Punktmodell sind unverändert. [Kalibriervertrag](mtg-r6-kalibrierpruefung.md). |
| tooling / AS-001 | Unter dem bestehenden Vertrag widerlegt: `task_mean_power_*` bewertet Fehler vollständiger, gemeinsam gestützter Aufgabenmittel, nicht native Stückfehler. Nur für solche vollständigen Tasks entspricht die nominelle UTC-Dauer dem gemessenen Support. Fehler zwischen Tasks bleiben in MAE/RMSE erhalten. Keine Änderung des Schätzgegenstands. [Gegenproben](mtg-r6-transferpruefung.md#aufgabenmittel-behaupteten-metrikfehler-widerlegen). |
| selection-interfaces / AS-001 | Begrenzte Lieferlücke bestätigt, auch beim Relay-Zieltransport. Ein Quellfehlerhandoff ersetzt HA-Bytes nur bei erreichbarem Ziel; ein weiterer SSH-Write kann einen Zielausfall nicht garantiert schließen. Fehlendes ACK kann auch nach Ersetzung auftreten. Ursprüngliche Zell-/Receiptaltersgrenzen bleiben wirksam, eine noch zulässige alte Zelle kann aber eine unveränderliche Viertelstundenprobe liefern. Tests/Dokumentation statt einer unmöglichen Zustellgarantie; kein neuer Retry oder Watchdog. [Transportgrenze](mtg-r6-transferpruefung.md#transport-bestätigte-grenze-keine-garantierte-ersetzung-bei-zielausfall). |
| integration / AS-001 | Als Verletzung des aktuellen operativen Vergleichsvertrags widerlegt: `adaptive` bezeichnet die ausgegebene Politik einschließlich Fallbacks, kein unveränderliches Einzelmodell. RAW-Early-Bias fehlt auf der MTG-Stufe ausdrücklich. Der Identitätsverlust im Kompaktarchiv bleibt real: `comparison_v1` allein erlaubt keinen isolierten MTG-Modellnachweis. Keine rückwirkende Phasenetikettierung oder automatische Änderung der bewerteten Kohorte. [Quellenvertrag](../technik/model-comparison-archive.md#quellen-und-bindung), [Shadow-Ausschluss](../technik/mtg-schattenlernen.md#3-drei-getrennte-tabellen-und-ehrlicher-prognosevergleich). |

Die unabhängigen Familiennachprüfungen führten 834 plus 127 Endpointfälle,
456 Kalibrierfälle sowie 445 unterschiedliche Transport-/Aufgabenmittelfälle
ohne Fehler oder Skips aus. Diese getrennten Läufe überlappen bestehende Tests;
ihre Summe ist kein neuer Gesamtsuitenenner. Die Umgebung war Core 2026.10.4
mit Testplugin 0.13.375, nicht eine vollständige Core-2026.11.1-Prüfung.
Weder physische Quellenqualität noch produktive Aktivierung, zukünftige
Banddeckung oder empirische Überlegenheit folgen daraus. Dienstevorlagen
und historische Readbacks sind keine aktuelle Installationsbestätigung.

## Begrenzter Codeabschluss am 11.11.2026: Monitoring

Der begrenzte Codecheck bestätigte zwei Fehler im eigenständigen
`monitor_mtg_shade.py`. Die Korrektur umfasst auch den gleichartigen früheren
Monitorbeleg in der R6-Transferprüfung; die getrennten Aufgabenmittelmetriken
von `compare_satellite_nowcast.py` ändern sich dadurch nicht.

- **Native Messmittel:** Die Prognoseenergie wird zunächst über jedes ganze
  ursprüngliche Messdelta integriert. Erst dessen Prognosemittel wird einmal
  gegen das gemessene Mittel verglichen und mit der echten Deltadauer gewichtet.
  Zusätzliche Forecastzellgrenzen erzeugen keine zusätzlichen Messwerte.
- **Messquellenbindung:** Eine feste Aufgabe bindet die physische Konfiguration
  mit `history_fingerprint`. Der zuletzt verfügbare Forecast muss dazu passen;
  ein älterer Treffer ersetzt keinen inzwischen widersprüchlichen Forecast.
  Ganze native Messdeltas benötigen passende ursprüngliche Konfigurations-,
  Erzeuger- und Messentitätspins. Fehlende Nachweise bleiben unbekannt,
  widersprüchliche Deltas werden ausgeschlossen und getrennt gezählt.
- **Vergleichsarchiv:** Die erneute Forderung nach einer isolierten
  MTG-Modellidentität in `comparison_v1` bleibt unter dem oben dokumentierten
  operativen Quellenvertrag widerlegt. Der reale Identitätsverlust bleibt eine
  ausdrückliche Analysegrenze; keine Archivmigration oder rückwirkende
  Phasenetikettierung wird daraus abgeleitet.

Die regressionsbezogenen Gegenproben stehen in `tests/test_mtg_monitor.py` und
`tests/test_mtg_r6_comparison_regressions.py`. Ein Monitoringbericht ist weiterhin
weder Quellenqualifikation noch statistische Modellannahme. Codeprüfung und
lokale Tests ersetzen keine tatsächliche HA-Inbetriebnahme.

Die anschließende Familienprüfung ergänzt diese Korrektur um entfernte oder
umbenannte Stufen: Erst wird der neueste verfügbare Versuch der gewählten
Archivquelle bestimmt, danach seine Stufenexistenz geprüft. Eine fehlende
Zielstufe erlaubt keinen Rückgriff auf einen älteren Forecast. Jedes verwendete
native Messdelta wird außerdem gegen die gebundene AC-/DC-Ausgangskappe mit
110 Prozent Toleranz geprüft. Überhöhte Energie wird ausgeschlossen, nicht
gekappt. Widersprüchliche Originalduplikate bleiben auch nach diesem Ausschluss
als Konflikt erhalten; eine ungültige Revision rettet keinen älteren Wert.

Ein weiterer bestätigter Befund betraf den gemeinsamen Recorderadapter von
Evaluation und Nowcastvergleich. Vollständige, tatsächlich empfangene
Recorder-Zielstunden werden nun unabhängig von ihrer positiven Qualitätsfreigabe
auf Rohwertrevisionen geprüft. Ein endlicher Widerspruch zu einem sonst
freigegebenen Label verlangt eine explizite Archivauswahl, auch bei fehlender
oder erst später verfügbarer Qualität. Rohdaten allein erzeugen weiterhin keine
Labels und verschieben keine positive Freigabezeit. Tatsächlich verfügbare
ungültige Rohaggregate einschließlich Overflow folgen der bestehenden
Invalidierungs-/Wiederherstellungssemantik; zukünftige Rohreceipts wirken nicht
auf frühere Cutoffs. Der getrennte Vorgängerstundenvertrag bleibt erhalten.
Die Familienregressionen stehen zusätzlich in
`tests/test_actual_raw_revisions.py`; ältere R5-Nachweise beschreiben noch die
damalige engere Menge bereits qualifizierter Revisionswerte.

Der abschließende Eingabeabgleich härtet außerdem die Stufenidentität der
Armkurven: Jede verwendete ForecastPoint-Zeile benötigt ihre echte
`inverter_id`; fremde Stufen dürfen keine Lücke der Zielstufe schließen. Der
HA-Schreiber filtert diese Zeilen bereits nach Zielstufe. Die zusätzliche
Prüfung sichert den eigenständigen Archivleser gegen widersprüchliche Eingaben,
sie beschreibt keinen normalen Mehrstufenfehler dieses Schreibers.

`make_snapshot` normalisiert bewusst übergebene lokale Tagesgrenzen vor
Rasterbildung und Reihenfolgeprüfung auf UTC. Beide DST-Tage erhalten damit
23 beziehungsweise 25 vollständige absolute Stunden und einen gültigen
Snapshot-Roundtrip. Der bestehende Coordinatorcaller übergab bereits UTC;
dies ist eine Absicherung des öffentlichen Helpers, keine rückwirkende
Behauptung eines produktiven Tagesarchivausfalls. Die älteren R5-Zeitachsencases
sind mit dem neuen Rohreceiptvertrag abgeglichen; positive Freigabe und
Vorgängerstunden-Recovery bleiben eigenständige Bedingungen.

Der Zahlen-/Supportabschluss vergleicht Revisionswerte intern als exakte
Rohaggregate der ursprünglichen Dezimaloperanden und ihrer Wh-/kWh-/MWh-Einheit.
Damit erzeugt reine Umrechnungsrundung keinen Revisionskonflikt; tatsächlich
verschiedene deklarierte Rohwerte bleiben verschieden. Archivierte
Floatnormalisierung und ihre Verifikation bleiben unverändert. Gleichwertige
qualifizierte Originalrepräsentationen werden über eine tatsächliche,
deterministische Rohreceipt-/Qualitätsrevision-Priorität gewählt; die beiden
Verfügbarkeitsmaxima bleiben davon getrennt.

Der Monitor bestimmt den gemeinsamen vollständigen Forecastsupport nun je
**ganzem nativen Messdelta** für alle drei Arme, bevor der tatsächlich nutzbare
Messblock gewählt wird. Forecastlücken entfernen nur betroffene ganze Deltas;
übrige gültige Inseln desselben ursprünglichen Messblocks bleiben deskriptiv
vergleichbar. Energie, Dauer, Deckung, Ränder und größte Lücke werden auf dem
gemeinsamen Rest neu berechnet. Ursprüngliche Quellen-/Konflikt-/Messblockgates
bleiben erhalten; die ursprüngliche Aufgabe bleibt im Plannenner. Vollständige
und fehlende Dauer sowie strukturelle Auswahl beruhen auf exakten Timedeltas,
nicht auf der Summe gerundeter Floatsekunden.

Vor dem Zusammenführen prüft der Recorderadapter nun außerdem alle am
Rohreceipt verfügbaren, ausdrücklich deklarierten `measurement_boundary`-Werte
je Scope. Widersprüchliche AC-, DC- oder Mischgrenzen verlangen eine explizite
Archivauswahl beziehungsweise getrennte Scopes, auch für disjunkte Stunden oder
noch ungeprüfte Rohcaptures. Fehlende Legacyangaben bleiben unbekannt und
überschreiben keine bekannte Deklaration. Statistikaliase, Aggregationsverfahren
oder andere Belegreferenzen allein beweisen dagegen keinen physischen
Grenzwechsel. Normalisierungs- und Recordformate bleiben unverändert;
Konsistenz ist weiterhin keine physische Messquellenzertifizierung.
