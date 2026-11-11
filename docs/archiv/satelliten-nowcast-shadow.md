# Satellitenzusatz als getrennten Nowcast-Shadow vergleichen

Stand: 11.11.2026, separater Versuchshelfer ursprünglich auf Quellbasis 0.2.24;
Abschnitt 6 beschreibt ausdrücklich den lokalen, nicht veröffentlichten
0.2.25-MTG-Monitornachtrag; Abschnitt 11 dokumentiert die zugehörige
Lern-/Recorder-/Journal-Familienkorrektur.
**Kein historischer Gütevorteil nachgewiesen; keine produktive Aktivierung.**
Der Helfer verändert weder ForecastEngine, HA-Optionen, Messquellen, Collector,
Timer, Lernarchive noch die getrennte MTG-Schattenkorrektur. Er wird nicht vom
Live-Forecast importiert. Die bestehende Anleitung zum produktiven Betrieb
benötigt daher keine neue Option; diese Seite beschreibt ausschließlich das
neue Offlinewerkzeug.

## 1. Gegenstand und belastbare Ausgangslage

Verglichen werden exakt zwei Arme auf denselben **zukünftigen** Zielen:

1. Die tatsächlich ausgegebene produktive Kurve `result.points[].power_w`,
   einschließlich ihres belegten lokalen GHI-Nowcasts, Schattenkorrekturen,
   gegebenenfalls Residualmodell und Leistungs-Nowcast. Nicht `baseline_w`,
   reine NWP-Physik oder ein nachträglich mit aktuellem Wetter rekonstruierter Arm.
2. Dieselbe Kurve plus eine kleine, zeitlich abklingende Satellitenzusatzkorrektur.

Die lesend geprüften lokalen Studienexporte reichen für einen historischen
Vergleich dieser Definition **nicht** aus:

| Vorhandener Beleg | Ergebnis / Grenze |
| --- | --- |
| Live-Export der Anschlussprüfung vom 08.11. | 73 vollständige originale Satellitenversuche, 07.11.20:18:50 bis 08.11.08:30:09 UTC; alle hier vorhanden ohne Fehlerstatus |
| Erneuter Original-/Parsercheck | Capture-/Bodyhashes und normalisierte native Zellen geprüft; Alter der jeweils neuesten vollständigen Zelle bei Empfang ungefähr 624–1210 s, Median 1113 s |
| Derselbe Live-Export | 1475 Capture-Receipts, aber keine archivierte produktive Forecastkurve; die enthaltenen Qualitätsrollen sind kein Ersatz für `result.points` |
| Getrennter Host-Projektionsexport | 1603 native Forecastframes mit Eingaben/Receipts, **0** vollständige `result`-Objekte; die vollständigen Forecastbatches wurden damals am Host geprüft, sind damit nicht hier lokal rekonstruiert |

Das ist eine begrenzte Bestandsaufnahme, **keine** Aussage, dass vollständige
Originale anderswo nicht existieren. Nachträglich beschaffte Satellitenarchive,
Providerläufe oder alte Schatten-Walk-forward-Ergebnisse ergänzen die fehlende
damalige operative Baseline nicht. Originale und Studiencheckout blieben erhalten;
es gab keinen neuen Netz-/HA-Abruf und keine Neusammlung.

Es wurden hier folglich keine realen Gewinn-/Verlustzahlen und keine
Verbesserungsprozente berechnet. Der Mechanismustest enthält ausdrücklich einen
Verlust bei bereits richtiger Baseline, einen Gewinn und neutrale Fälle. Das sind
synthetische Gegenbeispiele, keine empirische Rangfolge. Schon das hohe Alter
relativ zur Abklingzeit begrenzt den denkbaren Zusatz; es beweist keinen Nutzen.

## 2. Feste, nicht an PV-Fehler angepasste Politik

Kennung: `satellite-increment-shadow-v1`. Ausschließlich das explizite Produkt
`dwd_sis_europe_africa_v4`; keine Produkt-/Memberauswahl nach Ergebnis. Quellenpfad
und native Interpretation stammen aus dem vorhandenen Studiencollector
`scripts/collect_irradiance_live.py` und dessen
`collect_irradiance_sources.parse_satellite`.

Für eine vollständig empfangene native Zehnminutenzelle und die bereits in der
Originalausgabe belegte lokale GHI-Beobachtung gilt:

```text
k_sat   = Satelliten-GHI-Mittel / Haurwitz-Mittel derselben Originalzelle
k_local = lokale GHI-Beobachtung / Haurwitz am originalen Beobachtungszeitpunkt
d       = clip(k_sat / k_local - 1, -0.15, +0.15)
P_shadow = clip(P_original * (1 + d * mittlere_Zeitgewichtung), 0, Ausgangskappe)
```

Die Zeitgewichtung ist das analytische Intervallmittel von
`exp(-(t - satellite_cell.end)/1800s)`, nur bis **90 Minuten nach Zellenende**.
Bei Ausgabe höchstens 60 Minuten alte Satellitenzellen sind zulässig. Das Alter
beginnt **nicht** beim Empfang neu. Gleichheit beider Clear-Sky-Indizes bedeutet
Zusatz null: Der originale NWP-/GHI-Gain wird niemals nochmals multipliziert.

Weitere Grenzen:

- Nur Zellen mit allen vier ursprünglichen Komponenten GHI/DHI/direct/DNI;
  fehlende Werte bleiben fehlend, auch nachts. Lediglich GHI wird hier für den
  Zusatz verwendet; keine neue gemessene DNI-/DHI-Zerlegung wird behauptet.
- Lokale GHI höchstens fünf Minuten alt, bekannte Stufe, keine zukünftige
  Beobachtung. Angewandte `ghi_regime`, Beobachtungswert und ursprüngliches
  Beobachtungsalter müssen **in den Originalfeatures dieser Stufe** passen.
  Eine konfigurierte Sensorentität oder aktuelle Zustandsabfrage genügt nicht.
- Sonnenhöhe mindestens 15°, beide Clear-Sky-Referenzen mindestens 150 W/m²,
  lokale GHI mindestens 50 W/m². Nicht-GHI-Zellen erhalten keinen Zusatz.
- PV-Leistung, Energie, Batterie oder Abregelungsflags werden **nicht** als
  Wolken-/Strahlungsproxy verwendet. Die operative Baseline bleibt unverändert;
  ihre eigenen eventuellen Leistungskorrekturen werden nicht erneut abgeleitet.
- Neuester bis Cutoff bekannter Satellitenversuch nach Anfragezeit, einschließlich
  verspätet bekannter Fehler. Daraus die **letzte tatsächlich vollständige
  native Zelle derselben Antwort** innerhalb der unveränderten Altersgrenze.
  Noch nicht veröffentlichte Null-Tailzellen vor Receipt sind normale
  Produktlatenz, kein Grund, diese Antwort vollständig zu neutralisieren.
  `latest_interval_end`, `latest_complete_end`, `missing_cells` und
  `missing_tail_cells` erhalten diesen Unterschied transparent; das Alter
  bleibt auf das Ende der ausgewählten vollständigen Zelle bezogen.
- Der vorhandene Parsercheck bindet auch das deklarierte `latest_complete_end`
  an den Originalbody. Eine nur unvollständige neue Antwort oder ein neuer
  Fehlversuch rettet niemals eine ältere erfolgreiche **Antwort**.
  Empfang nach Cutoff ist erst später verfügbar. Gleichzeitige Widersprüche
  werden abgewiesen. Es gibt keine nominell zurückdatierte Produktlatenz.
- Sind GHI, DHI und direct-horizontal vorhanden, muss
  `abs(DHI + direct - GHI) <= max(2 W/m², 0.02 * GHI)` gelten. DNI ist dabei
  ausdrücklich nicht direct-horizontal. Widersprüchliche oder anderweitig
  ungültige Zellen werden vor Auswahl abgewiesen, auch bei fehlendem DNI;
  sie gelten nicht als harmloser Null-Tail und erlauben keine Rettung durch
  eine ältere gültige Zelle. Das prüft Eingabekonsistenz, keine Quellenqualität.

Diese Konstanten sind eine konservative **Versuchshypothese**, keine geschätzte
optimale Politik. Haurwitz ist eine geometrische Referenz, kein kalibriertes
Pyranometer. Der Zusatz arbeitet auf ausgegebenen Leistungsmitteln, nicht erneut
an Einstrahlung, Temperatur, Transposition und Clipping vor dem Ausgang. Insbesondere
nahe der Kappe ist das nur eine begrenzte Approximation. Keine kalibrierten
Unsicherheitsbänder und kein Cloud-motion-/Advektionsmodell werden ergänzt.

## 3. Ausführbarer prospektiver Pfad ohne neuen Collector

Voraussetzungen sind **bereits explizit freigegebene** bestehende Archivierungen:

- Vollständige Hashoriginale des normalen Forecastjournals einschließlich
  referenzierter `forecast_payload_chunk`-Ereignisse. Ein bewusst begrenzter
  eingefrorener Export genügt; maximal 10.000 Batches / 256 MiB expandierter JSON.
  Die CLI verwendet nur den vorhandenen reinen Originalvalidator, niemals den
  schreibenden `ArchiveStore`-Konstruktor, SQLite oder einen neuen Exportdienst.
- Bestehende native Live-Captures des Studiencollectors. Die CLI importiert nur
  dessen Parser/Reader aus dem ausdrücklich angegebenen Studiencheckout, ohne
  Netzaufruf oder Bytecode-Schreibzugriff dort. Alternativ liest sie einen
  vorhandenen Export mit `full_original_satellite_due_captures`; Capturehashes,
  Rohbodyhashes, Konfiguration und Normalisierung werden erneut geprüft.
- Unveränderte numerische `SiteConfig` dieser Quelle und Stufe; zugehörige
  physische Messgrenzen und Qualitätsbelege müssen extern geklärt sein.
- Validierte Recorder-Captures als JSONL mit ihren bestehenden Qualitätsrevisionen.
  Der vorhandene Adapter `actual_records_from_captures` bleibt maßgeblich.
  Späte Invalidierungen werden nicht von Inline-Positivlabels umgangen.

Vor neuer Messung Origins, Stufen, Zeitraum und Planhash einfrieren, beispielsweise
09/12/15 Uhr lokal an allen geplanten Tagen, nicht nur an Tagen mit Daten.
Beispiel für **einen** Demonstrationstag; für eine echte Studie sämtliche
geplanten Tage/Stufen vorab aufführen:

```json
{
  "schema": "satellite-nowcast-shadow-plan-v1",
  "as_of": "2026-11-11T12:00:00+01:00",
  "origins": [
    {"cutoff": "2026-11-10T09:00:00+01:00", "inverter_id": "example_stage"},
    {"cutoff": "2026-11-10T12:00:00+01:00", "inverter_id": "example_stage"},
    {"cutoff": "2026-11-10T15:00:00+01:00", "inverter_id": "example_stage"}
  ]
}
```

```bash
.venv/bin/python scripts/compare_satellite_nowcast.py data/shadow-plan.json \
    --site-json data/site.json \
    --forecast-originals data/frozen-host-export/originals \
    --source example_source \
    --study-checkout /path/to/offline-irradiance-study \
    --satellite-live-root /path/to/existing-live-archive \
    --actual-captures data/actual-captures.jsonl \
    --output artifacts/satellite-shadow/report.json
```

`--satellite-export data/existing-live-export.json.gz` ersetzt bei Bedarf
`--satellite-live-root`. Eingabearchive und Studiencheckout sind nur lesend;
Berichte müssen außerhalb liegen und neu sein. Eingabe-/Skript-/Parserhashes
und die lokale numerische Softwareprovenienz werden im Bericht gebunden.
Für den Live-Eingang enthält `satellite_input_files` je Capture den relativen
Pfad einschließlich Tagesordner, die Bytezahl und den frisch berechneten SHA256
der vollständigen komprimierten Datei. `input_sha256.satellite` bindet die
kanonische JSON-Liste dieser Einträge, nicht nur Dateinamen oder deklarierte
Bodyhashes. Beim Export bleibt es der SHA256 der vollständigen Exportdatei.
Beide Eingänge werden vor dem Lesen und erneut vor Veröffentlichung gehasht;
geänderte Dateien oder ein veränderter Live-Dateibestand brechen den Lauf ohne
Bericht ab. Das verlangt einen für die Auswertung eingefrorenen Eingang,
nicht eine Dateisystemsperre gegen beliebige gleichzeitige Manipulationen.

Auch `--actual-captures` wird als begrenzter Rohsnapshot gelesen (höchstens
256 MiB): JSONL-Parsing und `input_sha256.actual_captures` verwenden **dieselben
Bytes**, einschließlich UTF-8, Leerraum und Zeilenenden. Vor Veröffentlichung
müssen die aktuellen Dateibytes noch mit diesem Snapshot übereinstimmen.
Anhängen oder Austausch gegen eine andere Revision bricht den Lauf ab, statt
Scores der alten Revision mit dem Hash einer unbenutzten neuen zu versehen.
Es gibt keinen automatischen Rückgriff auf eine günstigere alte Revision.
Ein ausdrücklich neu gestarteter Lauf bewertet seine eigenen aktuellen
Eingangsbytes; widersprüchliche Revisionen benötigen weiterhin eine explizite
Archivauswahl. Qualitätsmasken, Prüf-/Empfangszeiten und Quellenreceipts werden
dabei weder geändert noch zurückdatiert.

Die CLI friert ihre Skript-, Komponenten- und Hilfsquellenpins **vor** dem
ersten von ihr kontrollierten Import der Vergleichs-/Normalisierungsimplementierung
ein. **Aktuelle Dateien belegen keine zuvor bereits geladenen Module.** Deshalb
verweigert `main()` bei solchen lokalen Vorimporten ausdrücklich mit
`requires a fresh CLI process` die Auswertung, auch ohne sichtbare Dateidrift.
Dies geschieht vor Nutzung des lokalen Ausgabeschutzes oder der Auswertung.
Betroffen sind Integrations-/Coremodule und die beiden lokalen CLI-Helfer;
auch anders benannte Modulaliase werden über Datei- und Spec-Ursprung erfasst.
Importursprünge, gebundene Modulinstanzen und die Eigentümer der unmittelbar
aufgerufenen Implementierungen werden vor Nutzung/Veröffentlichung geprüft.
Eine fremde Quelle oder Reexport-/Cacheumbindung wird nicht stillschweigend
als Code des gepinnten Baums bescheinigt. Es gibt weder ungeprüftes Reload noch
Ähnlichkeitsheuristiken über kompilierte Codeobjekte.

Die Sperre ist ein **`main()`-Vertrag**, kein allgemeines Importverbot:
`read_json`, `forecast_events` und der Monitor bleiben als reine Funktionen
importierbar und nutzbar. Ihre Verwendung ist keine CLI-Provenienzbescheinigung.
Ein tatsächlich frischer Standalone-CLI-Prozess verarbeitet weiterhin volle
Eingaben; zwei stabile `main()`-Aufrufe derselben zuerst vertrauenswürdig
importierten CLI bleiben ebenfalls erlaubt. Auch
`comparison_software` wird vor der Eingabeauswertung an diesen Stand gebunden;
`comparison_code_sha256` nennt die einzelnen Dateipins einschließlich Manifest.
Die drei Studienparserdateien werden vor ihrem Import gebunden und danach
erneut geprüft. Ein bereits über die CLI importierter Parser behält seine
ersten Pins; zuvor anderweitig ungepinnt importierte Studienmodule verlangen
einen frischen CLI-Prozess, einschließlich Datei-/Spec-Aliase und fremder
Helperursprünge. Quelländerungen während Import oder Berechnung
verhindern die Veröffentlichung, statt neue Dateibytes als ausgeführten alten
Code zu bescheinigen. Plan-/Sitehashes bleiben kanonische Hashes der geparsten
Werte, Forecasteventhashes binden die validierten eingelesenen Envelopes.

Die direkt aufgerufenen Readercallbacks sind nach Eingangsmodus gebunden:

| Eingang | Erforderliche Callbacks |
| --- | --- |
| `--satellite-export` | `digest`, `validate_config`, `normalize_satellite` |
| `--satellite-live-root` | dieselben drei sowie `read_capture` für gzip-/JSON-Originale |

Vor ihrem ersten Aufruf und erneut vor Veröffentlichung müssen diese Funktionen
einem der drei gepinnten Studienmodule gehören und mit dessen Funktionsattribut
identisch sein. Ein normaler Reexport aus einem ungepinnten Helper genügt nicht.
Export benötigt kein `read_capture` und bleibt auch ohne dieses Attribut nutzbar.
`SCHEMA`, `FIELDS` und `ENDPOINT` sind davon getrennte Konstanten, keine
Readercallbacks. Eine AST-Regression inventarisiert alle direkten
`reader`-Attributzugriffe und gleicht die Callbackmengen der beiden Zweige mit
den erforderlichen Mengen ab; `FIELDS.values()` ist ein Zugriff auf die
Konstante, kein zusätzlicher Readercallback.

Der Befehl startet keine Sammlung und verdrahtet
keinen Kandidaten mit der Integration.

## 4. Ziele, Fehlmengen, neutrale Ergebnisse und Empfehlung

Je Origin werden die festen Kurzleadklassen **0–60, 60–120, 120–180 Minuten** und
separat die Energie von Cutoff bis zur nächsten lokalen Mitternacht ausgewiesen.
Die Stundenklassen entsprechen der bestehenden Recorderauflösung; sie erfinden
keine feinere Messung. Nach 120 Minuten ist der Zusatz definitionsgemäß null.
Resttag und Kurzklassen sind überlappende **separate** Aufgaben und werden nicht
als zusätzliche einmalige Erzeugung oder unabhängige Stichproben gepoolt.
Beide DST-Wechsel behalten 23-/25-Stunden-Tage und echte UTC-Dauern.

Nur Prognosemittel dürfen am Cutoff beziehungsweise an Aufgabengrenzen geteilt
werden. Bereits vergangene Energie wird nie bewertet. Messmittel/Zählerdeltas
werden nicht zerschnitten: Bei Cutoff 09:00:01 kann ein Recorder-Stundenwert
09–10 Uhr weder die fehlende Sekunde noch ein neues Restintervall belegen.
Solche Aufgaben bleiben fehlend. Ein vorab festgelegtes Vollstundenraster und
rechtzeitig archivierte frische Forecast-/GHI-Eingaben sind deshalb praktisch
wichtig; die CLI erzeugt sie nicht durch Refreshs. Auch Nacht und Tagesende
brauchen explizite vollständige Forecast-/Istabdeckung, keine ergänzten Nullen.

Je Stufe/Klasse nennt der Bericht geplante/gepaarte Aufgaben, Statusgründe,
gewonnene/verlorene/neutrale Aufgaben, Energie-MAE/RMSE/Bias und dauergewichtete
Fehler der **Aufgaben-Mittelleistung**. Letztere sind keine feinaufgelösten
innerstündlichen Leistungsfehler. Der Resttag verwendet eine vollständig
abgedeckte Gesamtsumme, keine historischen Tagesanteile. Verluste verschwinden
nicht in der Gesamtsumme anderer Origins. Fehlende Original-Baseline, ungeeignete
GHI-Provenienz, Istlücken und Abregelung bleiben explizit ausgeschlossen.
Die Ausschlussgründe der validierten Ist-Capture-Revisionen bleiben zusätzlich
gezählt; diese Revisionszähler sind keine Anzahl unabhängiger Messstunden.

`task_mean_power_mae_w` und `task_mean_power_rmse_w` aggregieren absolute
beziehungsweise quadrierte Fehler **ganzer Aufgabenmittel**, gewichtet mit deren
UTC-Dauer, bei RMSE mit abschließender Quadratwurzel. Nur vollständig gemeinsam
gedeckte Aufgaben zählen; Teildeckung wird nicht mit voller Dauer gewichtet.
Fehler innerhalb eines Aufgabenmittels können
sich ausgleichen, zwischen Aufgaben dagegen nicht in MAE/RMSE. Die Energiefehler
bleiben gleich je Aufgabe gewichtet. Die [R6-Gegenproben](../entwicklung/mtg-r6-transferpruefung.md)
ändern weder dieses Maß noch die Messgrenzen.

Satellitenausfall/Alterssperre ergibt bei gültiger GHI-Baseline einen **neutralen
Fallback**, keinen Ausfall der produktiven Baseline. Die Statuszähler unterscheiden
diesen Fallback von echtem Quellengebrauch und neutraler Übereinstimmung. Neuere
leere Forecasts dürfen ältere Erfolge nicht freigeben. Nicht aufgezeichnete
Forecastversuche kann auch dieser Reader nicht rekonstruieren.

**Empfehlung:** Shadow-only belassen. Ohne vollständige echte Baselines und
qualifizierte Paare weder Vorteil behaupten noch den Zusatz aktivieren. Kein
Signifikanztest und keine Annahmeentscheidung werden durchgeführt;
`statistical_acceptance=not_evaluated` bleibt ausdrücklich im Bericht.
Für einen späteren Gütenachweis gelten weiterhin die vollständigen Origins,
stratumweisen Mindesttage und die getrennten Qualitäts-/Statistikgates der
[Validierungsregeln](../entwicklung/validierung.md), nicht ein erfolgreicher
CLI-Lauf oder eine grüne Testsuite.

## 5. Prüfungen und Quellen

`tests/test_satellite_nowcast.py` prüft unter anderem No-double-gain, negative und
positive begrenzte Zusätze, Abklingen/Integration, alte/unvollständige Zellen,
späte Fehler, fehlende GHI-Provenienz, PV-Unabhängigkeit, Originalerhalt,
fehlende neuere Forecasts, beide DST-Wechsel, fehlende Messrandanteile sowie
Gewinn-/Verlust-/Neutralberichte und den CLI-Pfad ohne brauchbare Baseline.
Der Tail-Nachtrag trennt zusätzlich letzte vollständige Zelle derselben Antwort
von unerlaubter Altantwortrettung, prüft Metadatenbindung, Null-Tail-Alterung und
horizontale Partitionswidersprüche einschließlich teilweise fehlender Komponenten.

Historischer Nachweis nach Tail-Nachtrag, vor der Werkzeugnachprüfung in Abschnitt 6:
**43 Verhaltenstests**, mit den bestehenden Engine-, Evaluations-
und Vergleichsarchivtests insgesamt **162 erfolgreich**, sowie Ruff auf den drei
neuen Pythondateien. Ein zusätzlicher echter CLI-Probelauf gegen den vorhandenen
Studienparser und alle 73 Satellitenversuche, aber mit ausdrücklich leerem
Forecast-/Ist-Eingang, endete erfolgreich mit vier geplanten Aufgaben und null
Paaren. Das prüft den ausführbaren Abgrenzungspfad, keinen Prognosegewinn.
Beim zusätzlichen rein lesenden Tail-/Partitionscheck desselben Originalexports
sind **73/73** Antworten an ihrer jeweiligen realen Receipt nutzbar, jeweils
mit Null-Tail: 66 Antworten mit einer, sieben mit zwei fehlenden Tailzellen.
Die letzte vollständige Zelle bleibt innerhalb der unveränderten Altersgrenze;
alle geprüften horizontalen Partitionen bestehen das Konsistenzgate.
Das korrigiert eine zu strenge Verfügbarkeitssperre, nicht Prognoseparameter und
nicht den fehlenden historischen Baseline-/Gütenachweis. Originalbytes blieben
unverändert.

- [Originalarchive und Replay](archivbetrieb.md)
- [Vergleichsarchiv: operative Ausgabe versus Baseline](../technik/model-comparison-archive.md)
- [Messfenster und Originaldeltas](../technik/measurement-learning.md)
- [Messgültigkeit](../technik/measurement-validity.md)
- [Recorderqualifikation](istwert-qualitaetsadapter.md)
- [Open-Meteo Satellite Radiation API](https://open-meteo.com/en/docs/satellite-radiation-api)
- [pvlib Haurwitz](https://pvlib-python.readthedocs.io/en/stable/reference/generated/pvlib.clearsky.haurwitz.html)

Die Quellen-/Produktinterpretation wurde am vorhandenen Studiencode und den
Originalantworten gegengeprüft, nicht durch einen neuen Verfügbarkeits- oder
Lizenztest. Aktuell keine zusätzliche Quelle oder Bibliothek nötig. Der fehlende
Beleg sind archivierte produktive GHI-Forecastkurven plus passende qualifizierte
Istintervalle, nicht noch ein paralleler Satelliten-/HA-Collector.

## 6. Getrennte MTG-Monitordiagnose und Qualitätsgates

**Nur lokaler Build 0.2.25:** Die folgende 288-Sekunden-Teilstützung gehört
zum neuen MTG-Monitor, nicht zur veröffentlichten 0.2.24-Lernkontinuität.
0.2.24 behält höchstens 1 Sekunde je Kontinuitätslücke und insgesamt 5 Sekunden
je ursprünglicher Zielstunde, bei mindestens 92 % Support und höchstens
180 Sekunden je Rand. 0.2.25-Endpunktfenster und Kontinuitätsbehauptungen behalten
ebenfalls diese strengeren Grenzen; die zusätzliche Teilstützung unabhängiger
nativer Ganzstücke behauptet keine lückenlose Phase. Ein 0.2.24-Archiv wird
durch das neue Primaryflag nicht nachträglich als lernäquivalent qualifiziert.

`scripts/monitor_mtg_shade.py` ist ein eigener lesender Dreiarmvergleich, kein
Aufruf der Satellitenzusatzpolitik aus Abschnitt 2. Seine eingefrorenen Aufgaben
vergleichen `no_profile`, `output_raw` und `output_mtg` auf demselben ausgewählten
Support ganzer nativer Messdeltas. Fehlende Sekunden liefern weder Messenergie
noch Messdauer; Messdeltas über einer Zielgrenze werden nicht zerschnitten.

Der Bericht trennt unter `support_groups`:

- `complete`: vollständige Aufgabenabdeckung;
- `primary`: nach den Supportregeln nutzbare Aufgaben, einschließlich geeigneter
  Teilstützung (ursprüngliches Ziel mindestens 30 Minuten, mindestens 92 %
  Abdeckung, je Rand höchstens 180 Sekunden, einzelne Innenlücke höchstens
  288 Sekunden durch die gemeinsame Supportbildung);
- `partial`: alle gepaarten Aufgaben mit Teilstützung, auch unterhalb der
  primären Supportgrenzen. Ihre Ergebnisse bleiben ausdrücklich erhalten.

`complete` und `partial` zerlegen die gepaarten Aufgaben. `primary` überlappt
beide Gruppen; die drei Zähler dürfen nicht addiert werden. Jede Gruppe nennt
ihren eigenen Nenner, Gewinne/Verluste/Gleichstände gegen **beide** Referenzen,
Energie-MAE/RMSE/Bias und dauergewichtete Fehler der nativen Stückmittel. Die
Energiekennzahlen sind gleich je Aufgabe gewichtet, keine fehlende Vollenergie
und keine statistische Annahmeprüfung. Es gibt keinen ungetrennten
`comparisons`-Gesamtzähler mehr. Wiederholte oder überlappende Origins sind
weiterhin keine unabhängigen Stichproben und keine zusätzliche physische
Erzeugung; `statistical_acceptance=not_evaluated` bleibt unverändert.

Der Capture muss bis `as_of` empfangen sein. Zusätzlich filtert der gemeinsame
`MeasurementIndex` jedes native Stück mit späterem `observed_at` aus, auch nach
Expansion koaleszierter Originale. Unabhängige rechtzeitig verfügbare Stücke
bleiben auswertbar; `observation_not_yet_available` erhält den Ausschlussgrund.
Der historische Evidenzschnitt von `qualify_actuals.py` datiert eine neue
Qualitätsrevision nicht zurück: Der unveränderte Kern setzt `generated_at` und
`validated_at` erst nach abgeschlossener Qualifikation auf die reale Prüfzeit.

Das optionale native Qualitätsbackend bindet nun qualifizierte Paare aus
`actual_quality.py` und `continuous_quality.py`. Die expliziten Projektionsgates
prüfen den eingefrorenen Altstand **und** die aktuellen freigegebenen Hashes;
der bestehende CI-Aufruf führt beide aus. Echte Backendtests vergleichen
zusätzlich die aktuelle vollständige Ableitung einschließlich periodenweiter
Konfigurationssperre mit Python. Nicht qualifizierte Fabrik-/Verbraucherpaare
verwenden den ursprünglichen Pythonreader, ohne die Erweiterung zu laden oder
opaque Proofs zu übernehmen (`unqualified_factory_contract`). Falsche Manifest-,
Datei-, Binär- oder Runtimepins bleiben dagegen harte Fehler. Das qualifiziert
keine neue Hostinstallation und verändert weder Rustkern noch Produktion.

Die Helferprüfung ändert den dokumentierten lokalen täglichen Retentionstermin
03:37 ausdrücklich nicht. Er ist von den periodischen UTC-Aufnahmen getrennt;
die nativen Kalenderprüfungen erhalten seine 23-/25-Stunden-Abstände über beide
DST-Wechsel ([Hostvertrag](archiv-host-installation.md#timer-und-erste-aufnahme)).
Die Verhaltenstests für diese Abgrenzungen stehen in
`tests/test_satellite_nowcast.py`, `tests/test_mtg_monitor.py`,
`tests/test_qualify_actuals.py`, `tests/test_native_quality_backend.py`,
`tests/test_archive_timer_calendars.py` und
`rust/archive_probe/tests/test_projection.py`. Sie belegen Implementierungsregeln,
keinen realen Prognosegewinn oder produktive Freigabe.

Historische Werkzeugnachprüfung am 08.11.2026, vor dem IF-001-Nachtrag:
**446 bestandene Tests** einschließlich der
zugehörigen kontinuierlichen Qualitäts-, Beobachtungs- und Hosttests sowie
**46 bestandene explizite native Differential-/Projektionsprüfungen**, jeweils
ohne Skips. Das echte optionale Nativebackend war gesetzt; Ruff und
Abhängigkeitsprüfung bestanden. Das ist eine fokussierte lokale Prüfung,
keine neue externe Gesamtserienabnahme und kein produktiver HA-Laufzeitnachweis.

## 7. Nachtrag IF-001: tatsächlich verwendete Ist- und Codebytes binden

Der unabhängige integrierte Nachreview fand einen weiteren Revisionsfall:
Das CLI konnte Istwerte A auswerten, nach einer Dateiersetzung aber den neu
gelesenen Hash von B veröffentlichen. Der jetzt gemeinsame Rohsnapshot für
Parsing und Hash sowie die abschließende Driftsperre beheben diesen Fehler.
Die reine Grenzprüfung vor dem ursprünglichen Lesen war dafür nicht ausreichend.
Die verwandten zuvor erst nach der Berechnung gebildeten Code-/Parserpins
werden ebenfalls an ihren Importstand gebunden, nicht nachträglich umetikettiert.

Die zusätzlichen Regressionen in `tests/test_satellite_nowcast.py` durchlaufen
das echte CLI, den Originalreader, die Recorder-Normalisierung und die
Scoreberechnung: stabile Bytes mit nichtkanonischem Leerraum/UTF-8/CRLF,
Anhängen, atomarer Austausch A→B und exaktes Bytebudget. Ein ausdrücklich neu
gestarteter Lauf mit B muss dessen andere Scores liefern; eine widersprüchliche
angehängte Revision darf A nicht retten. Frische isolierte CLI-Prozesse prüfen
zusätzlich unveränderte echte synthetische Studienimporte sowie Drift an
Skript, Core, Normalisierungshelfer, Komponentenprovenienz und allen drei
Parserdateien vor/nach Import und nach tatsächlicher Scorebildung.
Das verändert bei stabilen Eingaben weder die zulässige Datenmenge noch
Prognoseparameter oder Scores. Es ist ein Implementierungsnachweis, kein
empirischer Gütevorteil, keine neue externe Serienabnahme und keine
produktive Freigabe.

Historische lokale IF-001-Nachprüfung, vor der IF-002-Korrektur:
**243 Tests bestanden, null Skips**, einschließlich
der **63** Satelliten-Shadowtests und bestehender Recorder-, Engine-, Evaluations-
und Vergleichsarchivprüfungen. Der ursprüngliche integrierte IF-001-Gegentest
besteht ebenfalls mit dem korrigierten CLI; seine alten negativen Originale
bleiben erhalten. Ruff und Diffprüfung bestanden. Ein neuer unabhängiger
Parent-/Integrationsreview und die gesamte neue externe Serie stehen noch aus.

## 8. Nachtrag IF-002: ungebundene Vorimporte nicht neu bescheinigen

Der weitere unabhängige Nachreview schloss IF-001, fand jedoch den Fall
„Implementierung A importiert, Quelldatei wird B, erst dann CLI importiert“.
Die bisherigen Diskpins hätten B bescheinigt, obwohl Python weiterhin A aus
seinem Modulcache verwendete. Die neue explizite Fresh-CLI-Sperre schließt diese
frühere Zeitgrenze; die alten negativen Revieworiginale bleiben erhalten.

Die zusätzlichen Regressionen prüfen sämtliche Coremodule sowie
`capture_actuals`, `replay_paths` und `archive_export` mit/ohne Dateidrift vor
dem CLI-Erstimport. Hinzu kommen anders benannte Datei-/Spec-Aliase,
Fremdursprünge, neu erzeugte Modulinstanzen und fremde Reexporte der tatsächlich
aufgerufenen Abhängigkeiten. Die drei ursprünglichen Prozessgegenproben sind
unverändert in frischen Belegkopien vor/nach der Korrektur ausgeführt.
Positive Kontrollen verwenden vollständige Eingaben mit **drei tatsächlich
gepaarten Kurzlead-Kurven**, einen echten Standalone-Prozess sowie zwei stabile
Aufrufe derselben vertrauenswürdig zuerst importierten CLI. Der reine
Originalreader und der Monitor bleiben auch im Vorimportkontext nutzbar.

Die CLI-Tests werden nicht durch gelöschte Modulcaches, geänderte Produktflags,
Fakeattestierungen oder eine Testfreigabe im Produktcode passend gemacht:
Wo pytest bereits Coremodule geladen hat, wird derselbe Testquelltext in einem
frischen Prozess ausgeführt, der die CLI **vor** pytest/Collection bindet.
Der Kindlauf muss einen tatsächlich bestandenen, nicht übersprungenen Test
nachweisen. Messbudget, Werte, Quellenzeiten und Forecast-/Auswahlpolitik sind
unverändert. Das ist eine fokussierte Implementierungsprüfung, keine neue
statistische Annahme, produktive Freigabe oder externe Serienabnahme.

Historische lokale IF-002-Nachprüfung, vor der IF-003-Korrektur:
**334 Tests bestanden, null Skips** — davon
**141** Satelliten-/CLI-Tests und **193** Recorder-/Engine-/Evaluations-/Archiv-/
Monitorkompatibilitätstests. Die unveränderten drei ursprünglichen
Vorimport-Gegenproben und ihr stabiler Kontrollfall bestehen separat in frischen
Belegkopien (**4 bestanden, null Skips**). Ruff und Diffprüfung bestanden.
Der anschließende unabhängige Nachreview schloss IF-001 und den ursprünglichen
IF-002-Befund; er fand jedoch das ausgelassene Live-Callback IF-003.
Die spätere Gesamtserie bleibt ein eigener ausstehender Nachweis.

## 9. Nachtrag IF-003: Live-Reader in die Callbackbindung aufnehmen

Der bereits vorhandene Live-Zweig ruft `reader.read_capture` auf. Diese Funktion
fehlte im IF-002-Eigentümergate: Ein normaler Fremdreexport konnte deshalb
Reader A ausführen, obwohl dessen ungepinnte Helperdatei inzwischen B enthielt.
Zwei Aufrufe derselben CLI konnten so andere Implementierungen verwenden als
ein frischer B-Prozess. Die mode-spezifischen Callbackmengen schließen genau
diese Lücke vor Nutzung und vor Veröffentlichung, ohne Export einen dort
unbenutzten Callback vorzuschreiben. Es gibt keine Änderung an Datenbudget,
Messwerten, Quellzeiten, Auswahlpolitik oder Prognoseparametern.

Die Regressionen prüfen alle vier direkten Callbacks mit jedem der drei
erlaubten Studienowner sowie fehlende Funktionen, Fremdreexporte und ungleiche
Ownerattribute für beide Eingangsmodi. Zusätzlich wird eine erst beim Lesen
entstandene Fremdbindung vor Veröffentlichung abgewiesen. Echte frische Live-
und Exportprozesse sowie je zwei stabile `main()`-Aufrufe liefern weiterhin
**drei tatsächlich gepaarte Kurzlead-Kurven**; Export funktioniert dabei ohne
`read_capture`. Ein echter A→B-Quelldrift mit separatem frischen B-Prozess
ergänzt diese Kontrollen. Die bisherigen Actual-Snapshot-/Importguards bleiben
Teil derselben Suite.

Die unveränderte ursprüngliche E-Probe wird in getrennten frischen Belegkopien
vor/nach der Korrektur ausgeführt; ihre negativen Originale bleiben erhalten.
Dies ist eine lokale fokussierte Korrekturprüfung. E's anschließender Nachcheck
des konkreten Fixes und die spätere Gesamtserie sind eigene Nachweise, kein
hier behaupteter erneuter unabhängiger Vollreview oder CLEAR.

Lokale IF-003-Nachprüfung: **180 Satelliten-/CLI-Tests** und **193 bestehende
Recorder-/Engine-/Evaluations-/Archiv-/Monitortests** bestanden, jeweils null
Skips. Separat bestehen die zwei unveränderten E-Live-Proben sowie die vier
unveränderten ursprünglichen IF-002-Importproben in neuen Belegkopien. Ruff und
scoped Diffprüfung bestanden. Diese Resultate schließen den fokussierten
unabhängigen E-Nachcheck nicht vorweg.

## 10. R3-Werkzeugnachtrag: Empfangsordnung, Quorum und getrennte SSH-Routen

Die lokale Nachprüfung der R3-Toolingbefunde auf Quellstand `93e5815` bestätigt
die generationsübergreifenden Auswahlfehler in Replay, MTG-Monitor und
Satellitenvergleich. Maßgeblich ist der jüngste tatsächliche Empfang bis zum
Cutoff. Bei gleichem Empfang dürfen Sequenzen nur **innerhalb derselben
Generation** entscheiden. Verschiedene Generationen mit gleichem Empfang
werden als mehrdeutig abgewiesen, ebenso widersprüchliche Ereignisse derselben
Generation/Sequenz oder Gleichstände ohne belegte Generation. Unterschiedliche
ISO-Zeitzonendarstellungen desselben Zeitpunkts ändern daran nichts. Eine später
eindeutig empfangene Ausgabe darf
eine ältere Mehrdeutigkeit ablösen; eine neuere leere/fehlgeschlagene Ausgabe
erlaubt weiterhin keine Rettung durch einen früheren Erfolg. Der Replay prüft
dies sowohl bei Forecastauswahl als auch bei EPS-Auswahl vor dem Laden der
Abhängigkeiten und erneut im reinen Wahrscheinlichkeits-API.

Der behauptete EPS-Quorumbruch ist dagegen am echten Parser-/Physikpfad nicht
bestätigt: `window_distribution` verlangt bereits
`ceil(expected_members * quorum)` vollständige Mitgliedspfade. Bei 50 von 51
IFS-Europe-Mitgliedern wählen Quorum 1.0 und 0.99 deshalb IFS025. Das explizite,
bereits dokumentierte Quorum 0.98 lässt dagegen die 50er-Kohorte zu und behält
die Europe-Priorität; Familienmischung und Scores kennzeichnen sie weiterhin
als `incomplete_cohort`. Diese erlaubte Politik wird nicht stillschweigend
verschärft. Korrigiert ist die Diagnosekennung: Bei gesenktem Quorum lautet
`selection=first_quorum_satisfying_in_declared_priority`, bei Quorum 1.0 bleibt
`first_complete_in_declared_priority` erhalten.

Auch die beiden SSH-Ziele des Relays sind nicht derselbe Host: Die bestehende
Source-Alias-/Proxyroute und das direkte HA-Transferziel haben unterschiedliche
Operatorverträge. Ein pauschales `-F /dev/null` am Sourceabruf würde legitime
vorhandene Zugänge abschalten. Der Standard bleibt daher unverändert:
`--source-ssh` verwendet die vorhandene Benutzer-/System-SSH-Konfiguration;
`--target-ssh` bezeichnet weiterhin ein direktes Ziel mit `-F /dev/null`.
Neu kann der Betreiber mit `--source-ssh-config /absoluter/pfad` ausdrücklich
eine eigene vertrauenswürdige Sourcekonfiguration binden; mit
`--source-ssh-config /dev/null` werden dort Aliase/Proxykonfigurationen
abgeschaltet. Die Datei muss im ausführenden Dienstkonto erreichbar sein;
relative Pfade und `..` sind nicht erlaubt. Keine automatische Umstellung
einer installierten Route, kein neuer Zugang und keine Hostkeyannahme.
`BatchMode=yes`, `StrictHostKeyChecking=yes`, `UpdateHostKeys=no`,
`ForwardAgent=no` und die Transportzeitgrenzen gelten unabhängig davon.
Die Sourcekonfiguration ist bewusst vertraute Operator-Eingabe, keine
Sandbox für fremde `ProxyCommand`-/`Match exec`-Anweisungen. Die zusätzliche
CLI-Option erfordert keine Änderung der vorhandenen Dienstvorlage.

Die explizite Sourcekonfiguration beziehungsweise die normale Benutzerdatei
`~/.ssh/config` darf nicht als Relayausgabe gewählt werden. Site-JSON und
Sourcekonfiguration bleiben vor dem ersten Transport und bis zum atomaren
Veröffentlichen geschützte Eingaben, auch über Symlink-/Hardlinkaliase und bei
einer erst während des Sourceabrufs entstehenden Kollision. Der unabhängige
Nachreview fand die zuvor fehlende Einbindung der neuen Option in diesen
Schreibschutz; die zusätzlichen CLI- und Direktaufruftests reproduzieren genau
diesen Fehler ohne echte SSH-Verbindung.

`tests/test_tooling_r3_regressions.py` prüft diese Grenzen mit synthetischen
Archiv-/Mess-/Forecastdaten, einschließlich beider Eingabereihenfolgen,
Sequenzneustart, zulässiger eindeutig neuer Receipts, tatsächlicher
EPS-Kohorten-/Mischungswerte und gemockter vollständiger Relayübertragung.
Die Nachprüfung führt keine echte SSH-/HA-Verbindung und keinen Transfer
an einen Reviewer aus. Sie ist keine neue externe Serienabnahme, produktive
Quellenfreigabe oder empirische Prognosegüteprüfung.

## 11. R7-Familienprüfung: Lerninputs, Recordergrenzen und Journalreferenzen

Die R7-Serie zum Quellstand `3eaa566` endet mit acht Befunden und
`blocked_series`, bei elf erfolgreich nachgeprüften nativen Kontextaudits ohne
Auditfehler. Diese ursprünglichen Belege bleiben unverändert. Die Bearbeitung
fasst verwandte Einstiege zusammen; ein bestandener Teilreview ersetzt keinen
neuen Serienabschluss und keine produktive Laufzeitprüfung.

| Familie und R7-Befunde | Prüfung und resultierender Vertrag |
| --- | --- |
| Tooling AS-001/AS-002: EPS-Quorum und Teilaufnahme | Beide Behauptungen am tatsächlichen Parser-/Replaypfad widerlegt: das gewählte Quorum wird bereits vor Familienauswahl erzwungen. Eine neuere Teilantwort rettet keine älteren Mitglieder. `capture_complete` bleibt die ausdrücklich dokumentierte Transferaussage; `ensemble_cohort_complete` und das gewählte Replayquorum bleiben getrennt. |
| Tooling-interfaces AS-001: Ausgangskappe | Residual-Fit benötigt eine endliche positive Feature- oder konfigurierte Kappe. Vorhersagen prüfen deren Übereinstimmung mit der übergebenen Live-Kappe vor Residualkorrektur. Der gemeinsam genutzte Gatepfad gilt ebenso im Early-Bias-Schattenmodell. |
| Tooling-interfaces AS-003 und Selection-interfaces AS-002: Lead und Randbilanz | Ursprüngliche Zielmitte, Zieldauer, tatsächlicher Messsupport und deklarierter größter Randverlust müssen gemeinsam passen. Asymmetrische erlaubte Ränder behalten den ursprünglichen Forecastlead; eine pauschale Gleichsetzung mit der Messsupportmitte wäre falsch. Vollständige alte Intervalle bleiben mit ihrem echten Mittelpunkt nutzbar. |
| Tooling-interfaces AS-002: Recorder-Summen | Alle Recorder-Einstiege verlangen bei mehreren Statistiken die explizite Aggregation, Messgrenze und private Belegreferenz. Rohcapture und erneute Normalisierung bewahren diese Angaben. Der Qualitätsadapter bleibt auf eine Originalstatistik begrenzt und prüft optionale Grenzangaben gegen die gebundene Konfiguration. |
| Tooling-interfaces AS-004: maximaler DST-Bereich | Recorderaufnahme und nachgelagerter Qualitätsadapter akzeptieren 32 lokale Tage mit 767 beziehungsweise 769 UTC-Stunden. |
| Selection-interfaces AS-001: Zustandschunk-TTL | Jede Ausgabe speichert eigene Chunks mit ihrer Empfangszeit. Alte Zustandsreferenzen werden nicht auf jüngere Forecasts übertragen; komprimierte Vollpayloads und atomare Chargen behalten ihre eigenen Originalverweise. |

Die Journaländerung verhindert das vorzeitige Ablaufen wiederverwendeter
Altchunks. Ereignis-/Byteverdrängung kann am Rand des begrenzten Journals
weiterhin Abhängigkeiten entfernen. Ein vorhandenes Forecastmanifest ist
deshalb keine Replaygarantie; fehlende Originalchunks bleiben ein sichtbarer
Gap-/Replayfehler. Die Grenzen von 72 Stunden, 10.000 Ereignissen und 64 MiB
bleiben unverändert.

Die Lernregressionen liegen getrennt in
`tests/test_mtg_r7_learning_regressions.py`, Recorder-/Qualitäts-/DST-Fälle in
`tests/test_mtg_r7_capture_regressions.py`; native Journal-TTL-, Vollpayload-
und Transaktionstests bleiben in `tests/test_archive_export.py`. Bestehende
EPS-, Join-, Kalibrierungs-, Revisions- und Fehlerdiagnostikfamilien gehören
zur gemeinsamen Nachprüfung. Diese synthetischen Nachweise bestätigen weder
physische Quellenqualität noch einen Prognosevorsprung.
