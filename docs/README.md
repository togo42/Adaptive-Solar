# Adaptive Solar: Dokumentation

Die [Projektübersicht](../README.md) beschreibt Zweck und Einstieg. Die aktuellen
Installationsanleitungen beschreiben den ab **0.2.23** gültigen HA-nativen
ML-Lieferweg und Marketplace. **Stand 06.11.2026: 0.2.24 ist veröffentlicht und
installiert; der aktuelle Vierquellen-/Exportnachlauf ist erfolgreich, eine
vollständige Gesamtabnahme nicht belegt.** Die
[Releasehinweise](releases/release-0.2.24.md) trennen Paket-/CI-Nachweise,
bestätigte Installation und aktuelle Teilnachweise vom negativen Originalgesamtaudit.
Die Fachverträge für Physik, Lernen und Speicherformate bleiben unverändert.
Ältere Versionen und Prüfungen bleiben historisch unter
[Releases](releases/README.md) und [Prüfnachweise](entwicklung/pruefnachweise.md).

Der damalige Installationsstand war **[0.2.24](releases/release-0.2.24.md)** mit ausschließlich der additiven
[Schattenfenster-Diagnose](technik/schattenfenster-diagnose.md).
Der native Readback bestätigt Core 2026.11.0, exakte Releasebytes, geladene Einträge,
erhaltene Bestandsdaten und vollständige tabellenkonsistente Fensterdiagnosen.
Am 6. November bestehen alle vier nativen Eingangsgates und Prüfungen der jeweils
neuesten Originalexporte unter unveränderten Gates, einschließlich 900 Sekunden
Leistungsfrische. Die zwei Frischefehler vom 5. November bleiben historisch negativ,
nicht durch spätere HA-Zustände geheilt. Der erneute Gesamtaudit mit der eingefrorenen
Vortagsbaseline ist negativ; normale Retention, Schattenfortschreibung und eine fremde
Dashboardergänzung sind separat abgeglichen. Eine neue fremde HA-Repair bleibt offen.
Das ist weder eine Quellen-/Lernfreigabe noch ein empirischer Prognosegütenachweis.
Die vier öffentlichen Releaseassets sind heruntergeladen und bytegleich geprüft;
Main-, Branch- und Tag-CI sind erfolgreich.
Die markierten Ergänzungen in Bedienung, Datenschutz und Vertrag beschreiben den
installierten Releasevertrag, keine vollständige Produktabnahme. Der historische
Vorbereitungsnachweis für `9c9a709` ersetzt keine aktuelle Prüfung. Karten und
Dashboardressourcen in HA-Config sind nicht Teil dieses Integrationsauftrags;
die separate Liste angenommener ML-Ziele ist nicht im Release enthalten.

## Lokaler Entwicklungsstand nach dem Fit-Fix

Die [HA-Optimierung](technik/ha-performance.md) beschreibt das neue
Store-Paar, die Wiederverwendung von Trainingsdaten und Teilmodellen,
die Verarbeitung des Exportjournals, die Speichergrenzen und den Rückweg. Der
[HA-Benchmark](entwicklung/benchmark-ha.md) prüft identische Eingaben lokal.

## Installation und Anwendung

| Dokument | Inhalt |
| --- | --- |
| [Installation](anwendung/installation.md) | Voraussetzungen, Marketplace, manuelle Installation, Upgrade und Rückweg |
| [HAOS-Binärabhängigkeiten](anwendung/haos-installation.md) | Qualifizierter amd64-/Musl-Bau und historische manuelle Lieferung |
| [Bedienung](anwendung/bedienung.md) | Einrichtung, Optionen, Sensoren, Energy und Fehlerbehebung |
| [Datenschutz](anwendung/datenschutz.md) | Datenflüsse, Speicherung, Diagnose und Löschgrenzen |

## Technik und Datenverträge

| Dokument | Inhalt |
| --- | --- |
| [Implementierungsvertrag](technik/implementation-contract.md) | Architektur, Zeit-/Messgrenzen, Physik, Lernen und Persistenz |
| [ML-Liefervertrag](technik/ml-runtime-bundle.md) | HA-nativer Bootstrap, Binärbundle, Plattformgrenzen und Lizenz-/Quellbeigaben |
| [Tagesbeginnkurve](technik/day-start-curve.md) | Eingefrorene Stundenkurve, Attribute und Alt-Snapshots ab 0.2.18 |
| [Messgültigkeit](technik/measurement-validity.md) | Externe Quellenprüfung und Wiederanlauf |
| [Messkontinuität und Lernfenster](technik/measurement-learning.md) | Aktuelle Endpunktfenster, Herkunft und Rundungsbursts |
| [Messintervalle ab 0.2.13](technik/messintervalle-92-prozent.md) | Historischer Ausgangsvertrag; spätere Ergänzungen sind gekennzeichnet |
| [Ablehnungsdiagnose](technik/ablehnungsdiagnose.md) | Ziel-/Zeilendetails und echter Fit-Cutoff |
| [Direktstrahl-Verschattung](technik/adaptive-solar-verschattung.md) | Ursprüngliche Spezifikation mit späteren Vertragsverweisen |
| [MTG-Schattenlern-MVP](technik/mtg-schattenlernen.md) | Separate opt-in-AC/DC-Aufnahme je Ausgangsstufe, kurze lokale Ausfälle, eingefrorene Korrektur, drei Kontrollarme und Rückweg |
| [MTG-Erhalt und Tagesprovenienz](technik/mtg-tagesprovenienz.md) | Schutz vorhandener Profile, eigener Anwendungsstatus und ursprüngliche Modellbindung eingefrorener Tageswerte |
| [Schattenfenster-Diagnose](technik/schattenfenster-diagnose.md) | Installierter 0.2.24-Vertrag: lesender Snapshot aller gespeicherten Sonnenfenster, höchstens 648 je Stufe; aktueller Quellen-/Exportnachlauf erfolgreich, Gesamtabnahme und getrennte Consumerprüfung nicht daraus ableitbar |
| [Physik-/Schatten-/Nowcastoptionen](technik/physics-learning-options.md) | Aktuelle Kandidatenparameter und zeitliche Freigaben |
| [Früher Bias im Shadow](technik/early-bias-shadow.md) | Beobachteter Kandidat mit eigenen Gates |
| [Trainingsabdeckung offline prüfen](technik/learning-support-guard.md) | Separater Support-Guard-Kandidat im Entwicklungsstand; keine HA-Aktivierung |
| [Prognosereparaturen](technik/forecast-repairs.md) | Nachtstrahlung, Tagesstartprovenienz und Originalimport |
| [Fehlerbehandlung und Ressourcen](technik/forecast-resilience.md) | Fit-/Wetterfallback und geschützte Historie |
| [Modellvergleichsarchiv](technik/model-comparison-archive.md) | Prospektiv ausgegebene Modellarme und Auswertung |

## Optionaler Archivbetrieb

Diese Anleitungen sind allgemein verwendbar. Sie setzen einen bewusst eingerichteten
privaten Archivhost voraus; die Prognoseintegration benötigt diesen Host nicht.

| Dokument | Inhalt |
| --- | --- |
| [Archivbetrieb](archiv/archivbetrieb.md) | Aufnahme, eingefrorene Daten, Replay und Energiequantile |
| [Istwerte offline qualifizieren](archiv/istwert-qualitaetsadapter.md) | Originalintervalle, begrenzte Quellenpolicy, optionale fortlaufende Aufnahme und lokaler Probelauf |
| [Hostinstallation](archiv/archiv-host-installation.md) | Eigene Laufzeit, Dienste, Timer, Zugangsdaten, Platz und Sicherung |
| [HA-freie Hostlaufzeit](archiv/archiv-runtime-ohne-ha.md) | Installer, Paketgrenzen und strenge Replayprovenienz |
| [Hashablage](archiv/archiv-hashablage.md) | Verzeichnislayout, Migration und Rückweg |
| [Speicher-/Cursorvertrag](archiv/archive-storage-contract.md) | Originale, Transaktionen, Lücken, Pins und Retention |
| [Speicherung und Transport](archiv/archiv-speicherung-und-transport.md) | Originaldateien/SQLite und spätere Datenbankoptionen |
| [Speichersparprofile](archiv/speichersparprofile.md) | Vorbereitete getrennte Aufnahmeintervalle, kompakte Qualitätsberichte und optionale Nachtdiagnostik |
| [Satelliten-Nowcast im Shadow](archiv/satelliten-nowcast-shadow.md) | Zusatznutzen gegen die echte operative GHI-Baseline, feste Kurzleads und Resttag; keine Liveaktivierung |

## Entwicklung und Validierung

- [Entwicklung](entwicklung/entwicklung.md): Umgebung, Tests, Beiträge und Veröffentlichung.
- [Performanceanalyse und Rust](entwicklung/performance-uebergabe.md): Codebefunde, offene Messfragen und Arbeitsauftrag für eine spätere Optimierung.
- [Lokale Performance-Bestandsaufnahme](entwicklung/performance-bestandsaufnahme.md): synthetischer Messhelfer, Laufzeitbaseline und Grenzen der Hostzuordnung.
- [Qualitätsableitung in Phasen messen](entwicklung/performance-qualitaetsphasen.md): eingefrorene lokale Archive, versionspassende Quellen und getrennte Referenz-/Phasenläufe.
- [Originalvalidierung optimieren](entwicklung/performance-originalvalidierung.md): redundante Schlüsselbaumdurchläufe vermeiden, ohne den Seiten- und Envelopevertrag zu lockern.
- [Gezielte Archivauswahl](entwicklung/performance-archivauswahl.md): vollständiger Planaufbau, gebundene Wiederverwendung und getrennte Messung der Aufbaukosten.
- [Rust für die Archivverarbeitung](entwicklung/performance-rust.md): sinnvoller Hostumfang und Anforderungen an identische Prüfsummen und Fehlerfälle.
- [Rust-Originalreader prüfen](entwicklung/performance-rust-probe.md): optionaler Rustkern, frameerhaltender Python-Fallback und getrennte Differential-/Hosttests.
- [Native Auswahl und Projektion](entwicklung/performance-rust-projektion.md): vollständige Originalprüfung mit weniger Pythonobjekten und gebundenen Konfigurationsbelegen.
- [Natives Qualitätsbackend aktivieren](archiv/native-qualitaetsbackend.md): explizite Manifestpins, kontrollierte Hostinstallation, Verwendungsnachweis und Rückfall.
- [Archiv-Laufzeittelemetrie](entwicklung/archiv-laufzeittelemetrie.md): begrenzte Phasenbelege und getrennte Timeout-/Betriebssystemfehler für Archivjobs.
- [Validierung](entwicklung/validierung.md): prospektiver Messplan und hashgebundener Reviewablauf.
- [Fehlerfamilien prüfen](entwicklung/review-fehlerfamilien.md): Korrekturen bündeln, Prüfschleifen begrenzen, Import-/Werkzeugverträge früh prüfen und Grenzen fokussierter Reviews erhalten; mit Erkenntnissen aus der MTG-Inbetriebnahme vom 11.11.2026.
- [MTG-Reviewkorrekturen](entwicklung/mtg-review-korrekturen.md): bestätigte Fehler, native Gegenbeweise und erhaltene Verfügbarkeitsverträge des lokalen Builds 0.2.25; keine neue Serienabnahme.
- [MTG-Lernzeitprüfung](entwicklung/mtg-lernzeit-pruefung.md): trainingsgebundene Schattenphasen, kausale Holdouts und abgegrenzte Zellmittel-/Nowcasttests.
- [R6-Kalibrierprüfung](entwicklung/mtg-r6-kalibrierpruefung.md): Radius des tatsächlich veröffentlichten Trainingsmodells mit unverändertem kausalem Aktivierungsreplay und konservativer Issue-Verfügbarkeit.
- [R6-Endpunktprüfung](entwicklung/mtg-r6-endpunktpruefung.md): gesamte Schattenfaktorspanne ausschließlich beitragender Messstützzellen, ohne neue Lücken- oder Tagesgates.
- [R6-Transport und Aufgabenmittel](entwicklung/mtg-r6-transferpruefung.md): bestätigte Zustellgrenzen, unbestätigte Rückmeldung und Gegenproben zum dokumentierten TaskMean-Maß.
- [R4-DST-Prüfung](entwicklung/mtg-r4-dst-pruefung.md): echte SPA-Nachbartage, widerlegter Indexbefund und verstärkte Frühjahrslückenprüfung.
- [R4-Reviewauditfehler](entwicklung/mtg-r4-reviewaudit.md): belegte Kapazitäts-/Transportfehler, unverändert strikte Ablehnung und keine automatische Wiederholung.
- [R4-Quellen- und Lernzeitprüfung](entwicklung/mtg-r4-laufzeitpruefung.md): getrennte Quellen-/Modellierungsgrenzen, tatsächliche Historienstützung, MTG-Rollenbindung und kausale Join-/Fit-Aufrufer.
- [R5-Physikgegenprüfung](entwicklung/mtg-r5-physikpruefung.md): echte pvlib-Clips, erhaltene Diffusstrahlung und thermisch-optische P0/P1-Grenzen ohne Modelländerung.
- [R5-Relayprüfung](entwicklung/mtg-r5-relay-pruefung.md): unveränderte Quellenreceipts bei Uhrversatz und explizite Fehlerweitergabe bei ungültigen Eingaben.
- [R5-Replaygrenzen](entwicklung/mtg-r5-replay-pruefung.md): ursprüngliche RAW-Schattenkette bei MTG-Exporten und Ablehnung gemischter Support-/Residualinputs.
- [R5-Endpunktfenster](entwicklung/mtg-r5-endpunktpruefung.md): zeitanteiliges finales Lückenbudget ohne strengere Zwischenbudgets oder erfundene Energie.
- [R5-Istwertabregelung](entwicklung/mtg-r5-istwertpruefung.md): neutrale vollständige Recorderstunden statt verlorener Abregelungskennzeichnung im Evaluationsnenner.
- [Grok-Befunde unabhängig geprüft](entwicklung/grok-befundpruefung-20261103.md): vollständige Zuordnung von 41 Meldungen zu 35 Themen mit Primärbelegen und Prüfgrenzen.
- [Korrekturen der offenen Grok-Themen](entwicklung/grok-befundkorrekturen-20261103.md): Umsetzung der bestätigten und eingeschränkt bestätigten Teilprobleme mit Regressionen und Nachweisgrenzen.
- [Vergleichsaufnahme](entwicklung/benchmark-aufnahme.md): Recorder-Istwerte und Referenzprognosen.
- [Prüfnachweise](entwicklung/pruefnachweise.md): historische Quell-/Releasebezüge und Aussagegrenzen.
- [Dokumentationspflege](entwicklung/dokumentationspflege.md): Ablageregeln und Konsistenzprüfung.
- [Historische Umsetzungsliste](historie/geplante-updates.md): abgeschlossene Import-/Anzeigeänderungen.
- [Logo und Gestaltung](branding.md).

## Recherche und Planung

- [Gesamtrecherche](recherche/solar-prognose-ml-recherche.md).
- [Werkzeuge und Dienste](recherche/solar-prognosemodelle-zusammenfassung.md).
- [Machine Learning](recherche/solar_ml_research.md).
- [Ensembles und hybride Ansätze](recherche/ensemble_hybrid_solar_forecasting.md).
- [Datenquellen und Feature Engineering](recherche/solarprognose_datenquellen_feature_engineering.md).
- [Strahlung und NWP](recherche/solarstrahlungsprognose_recherche.md).
- [Wettermodelle und Prognosehorizonte](recherche/wettermodelle-und-prognosehorizonte.md).
- [Historische Codeanalyse](recherche/adaptive-solar-analyse.md) und
  [Bewertung/Arbeitspakete](recherche/adaptive-solar-bewertung.md).
- [Physikvergleich und Archivplanung](recherche/physikvergleich-und-archivierung.md).

Recherchetexte tragen ihren jeweiligen Recherche-/Codestand. Literaturergebnisse
und Planungsvorschläge sind keine belegten Fähigkeiten der aktuellen Integration.

## Öffentliche und private Unterlagen

Öffentlich bleiben eigenständig verständliche Anleitungen, Datenverträge,
Releaseänderungen, Forschung und zusammengefasste Prüfstände. Konkrete Anlagen-,
Host-, Backup-, Installations- und Laufzeitprotokolle werden unter ignoriertem
`data/docs/betrieb/` geführt; Rohdaten, Tokens und private Reviewartefakte bleiben
ebenfalls außerhalb des öffentlichen Dateibaums.

Die am 29.10.2026 ausgelagerten Originaltexte sind lokal mit Quellcommit und
SHA256-Manifest erhalten. Das lokale Verzeichnis ist kein Bestandteil eines
frischen Klons. Bereits veröffentlichte Fassungen bleiben in der Git-Historie
und älteren Tags sichtbar. Die Neuordnung löscht oder überschreibt diese Historie nicht.
