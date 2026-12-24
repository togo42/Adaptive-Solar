# Datenschutz und Datenflüsse von Adaptive Solar

Stand: 08.11.2026; beschrieben ist der veröffentlichte Funktionsstand 0.2.24 mit
ausdrücklich getrennten MTG-Ergänzungen des **lokalen Builds 0.2.25**, keine
Datenschutzbewertung aller anderen Integrationen der jeweiligen HA-Installation.
Die ausdrücklich markierte Schattenfenster-Ergänzung beschreibt den veröffentlichten
Vertrag für den veröffentlichten und installierten Stand
[0.2.24](../releases/release-0.2.24.md). **Die Installation ist bestätigt;
der aktuelle Vierquellen-/Exportnachlauf vom 6. November ist erfolgreich.**
Die Frischefehler vom Vortag bleiben historische negative Originale. Der
erneute Gesamtaudit mit der Vortagsbaseline ist negativ; eine fremde HA-Repair ist gesondert offen.
Der begrenzte Nachlauf ist keine vollständige Gesamtabnahme, neue Datenfreigabe
oder Änderung der Datenflüsse.

## 1. Externe Verbindungen

**Optionaler MTG-MVP nur im lokalen Build 0.2.25, nicht Release 0.2.24:** Noch
kein produktiver Aktivierungsnachweis. Die HA-Integration liest eine private lokale
Eingabedatei, ohne selbst eine zusätzliche Satellitenverbindung aufzubauen. Ein
ausdrücklich eingerichteter vorhandener externer Collector fragt dafür die
Open-Meteo Satellite Radiation API mit Standortkoordinaten, Produktkennung,
Zeitraum und Strahlungsvariablen ab. Die normalisierte Handoffdatei enthält
Standort, Komponentenwerte, Zell- und tatsächliche Empfangszeiten, aber keine
HA-States oder Zugangsdaten. Optionaler SSH-Transport verwendet vorhandene
Zugänge; er richtet keine Schlüssel oder Hostvertrauensstellungen automatisch ein.
[Betrieb und Rückweg](../technik/mtg-schattenlernen.md).

| Vorgang | Ziel und übertragene Daten |
| --- | --- |
| Wetterabruf | HTTPS `api.open-meteo.com/v1/forecast`: Breitengrad, Längengrad, Modellkennung, Wettervariablen, Horizont, Einheiten und UTC-Zeitformat; außerdem netzbedingt die öffentliche Quell-IP |
| Marketplace-Installation/Update | GitHub über den ab Core 2026.11 integrierten Marketplace; auf älteren Coreversionen HACS. Unterliegt dessen eigener Implementierung und Bedingungen |
| Paketlieferung durch HA | HAs Requirementsmanager lädt deklarierte Pythonabhängigkeiten von den konfigurierten Paketindizes. Bei fehlendem scikit-learn lädt der Bootstrap ab 0.2.23 auf qualifiziertem Musl zusätzlich das SHA256-gebundene GitHub-Releaseasset; auf qualifiziertem glibc das normale PyPI-Paket. Übertragen werden Paket-/Versions-/Downloadanfragen und netzbedingt die öffentliche Quell-IP, keine Anlagen- oder Lernhistorie |
| Optionale lokale CLI `forecast.py --live` | Derselbe Wetterabruf für die explizit ausgewählte Standortdatei |
| Optionaler Host-Wettercollector `capture_weather.py` | HTTPS `api.open-meteo.com/v1/forecast` für deterministische Produkte und `ensemble-api.open-meteo.com/v1/ensemble` für Ensembleprodukte; Standortkoordinaten, Modellkennung, Wettervariablen, Horizont, Einheiten und Zeitformat sowie netzbedingt die öffentliche Quell-IP |
| Optionaler Archivcollector ab 0.2.16 | Authentifizierter Abruf vom gewählten HA zum privat eingerichteten Archivhost; vollständige Originaleingaben und Ausgaben einschließlich Standort, Entitybindungen und Lernzeilen. Die HA-Option allein richtet keinen externen Transfer ein |
| Separat gestarteter externer Review | Nur der ausdrücklich vorbereitete öffentliche Quelltextumfang geht an den Reviewer; kein Bestandteil des normalen HA-Betriebs |

Die Integration berechnet Physik und Residualmodelle lokal. Ihr Wetterrequest enthält
keine Entity-IDs, Zählerstände, Leistungsreihen, Lernzeilen, Batteriesignale oder
HA-Zugangstokens. Im Integrationscode ist kein Telemetrie-/Crashreportingdienst
implementiert. Andere HA-Integrationen oder Apps können eigene Verbindungen herstellen.

Der neue ML-Bootstrap prüft lokal die exakte Version und den nativen Learnerimport.
Eine gesunde vorhandene Installation verursacht durch diesen Bootstrap keinen
Installer- oder Netzwerkaufruf. Der erste Start in einem frischen kompatiblen
Corecontainer benötigt dagegen Paketnetzwerkzugriff. Diese Aussage umfasst nicht
HAs übrige Requirements oder andere Integrationen. Liefer- und ABI-Grenzen stehen
im [ML-Liefervertrag](../technik/ml-runtime-bundle.md).

Der Coordinator aktualisiert regulär alle fünf Minuten; je Modell/Anlageneintrag
gibt es einen Wettercache von einer Stunde. Das ist keine globale Abrufquote:
Fehlerwiederholungen, Reloads, mehrere Einträge und eigene Live-CLI-Aufrufe können
weitere Requests erzeugen. Die kostenlose API erlaubt laut den am 26.10.2026
geprüften [Bedingungen](https://open-meteo.com/en/terms) nichtkommerzielle Nutzung
mit Grenzen unter 10.000 Aufrufen/Tag, 5.000/Stunde und 600/Minute. Mengen können
nach Abfrageumfang gewichtet werden; aktuelle Bedingungen beim Provider prüfen.
Open-Meteo nennt dort technische IP-Verarbeitung und mögliche Koordinaten in
Webserverlogs mit Löschung nach 90 Tagen. Wetterdaten unterliegen CC BY 4.0;
bei einer eigenen Weiterveröffentlichung die [Attribution](https://open-meteo.com/en/licence)
beachten. Die GPL des Projektcodes ersetzt diese Bedingungen nicht.

Seit 0.2.15 kann die Integration nach Abruffehlern vorhandenes Wetter mit unverändertem
ursprünglichem Empfang höchstens zwölf Stunden lang weiterverwenden. Dadurch
entsteht keine zusätzliche externe Datenübertragung; fehlgeschlagene Abrufe
können weiter wiederholt werden. [Cache- und Fehlerdiagnosen](../technik/forecast-resilience.md).

## 2. Lokale Daten

Nur im lokalen Build 0.2.25 kommt bei opt-in-MTG genau ein separater fester Store
`adaptive_solar.<entry_id>.mtg_shade_v1` mit OUTPUT-RAW-/MTG-Tabellen, Quellenbindung
und Fallbackbeginn hinzu. Er verändert den bisherigen RAW-Store nicht. Seine
Fenster unterliegen denselben Größen-/Freigabegrenzen wie die alte Tabelle.
Originalexporte enthalten dann drei eingefrorene Vergleichsarme, Entscheidungen
und Quellenzeiten zusätzlich; ihre eigenen Journal-/Hostretentionsgrenzen gelten
weiter. Ohne aktivierten Export entstehen daraus keine regulären Recorderreihen.

Standort, Geometrie, numerische Modellparameter und optionale Entitybindungen
liegen im nativen HA-Konfigurationseintrag beziehungsweise dessen Optionen.
Laufzeitdaten umfassen archivierte Forecastfeatures, später gemessene Energieintervalle,
Lern-/Qualitätsdiagnosen, ausgegebene Tagesbeginn-Snapshots und die gelernte
Direktstrahl-Schattentabelle. In den Historienstores
werden keine ausführbaren Modell-Pickles gespeichert; Modelle entstehen lokal aus Zeilen.

Im Entwicklungsstand bilden der Checkpoint `adaptive_solar.<entry_id>.history_v2`
und das optionale `adaptive_solar.<entry_id>.history_delta_v1` die aktuelle Historie.
Beide enthalten private Daten. Bis zum nächsten Checkpoint können bereits
logisch entfernte Zeilen in der älteren Basis erhalten bleiben.
[Aufbewahrung und Sicherung](../technik/ha-performance.md). Zusätzlich gibt es
einen nur lesend berücksichtigten Legacy-Key. Forecast- und Istintervalle sind auf
höchstens 120 Tage, 60.000 Forecastzeilen und 30.000 Istzeilen begrenzt;
Zeilengrenzen können den Zeitraum verkürzen. Tagesbeginn-Snapshots werden separat
ab sieben lokalen Tagen vor dem aktuellen Tag aufbewahrt. Seit 0.2.14 haben sie
eigene ursprüngliche Konfigurationshashes, einen Anlagenidentitätshash, Zeitzone,
Stufenkennungen und ursprüngliche Leistungsgrenzen. Die Administratoraktion zum
Originalimport verarbeitet eine private Originalkonfiguration nur lokal und
persistiert davon diese Metadaten, nicht das vollständige Originalobjekt.
HA-Aktionsspuren/Recorder/Logs können eigene Datenkopien enthalten.
[Provenienz und Import](../technik/forecast-repairs.md).

Seit 0.2.18 werden bei neuen vollständigen Tagesbeginn-Snapshots zusätzlich
deren native Stundenenergien unter `daily_snapshot_curves` in derselben logischen Historie
gespeichert. Sie folgen der vorhandenen Snapshotaufbewahrung. Die Kurve wird
am Tag-0-Sensor angezeigt, bleibt aber wie die laufende Forecastkurve von
Recorder-Attributen ausgeschlossen. Alte Tagessummen werden nicht nachträglich
zu Kurven erweitert; [Kurvenvertrag](../technik/day-start-curve.md).
Die unveränderte Siebentagesretention entfernt regulär ältere Tageswerte,
Kurven und ihre Provenienz aus dem aktiven Store; privat gesicherte
Captureoriginale unterliegen ihrer eigenen Aufbewahrung. Erhaltung bedeutet
deshalb nicht unbegrenzte Bytegleichheit aller aktiven Snapshots über Tageswechsel.

Die Tabelle `beam_shade_v1` speichert je Stufe und Sonnenstandsfenster bis zu
24 zeitlich qualifizierte UTC-Viertelstunden mit echtem Mess-/Verfügbarkeitszeitpunkt
und Transmissionsfaktor. Seit 0.2.15 enthält Schema 3 außerdem höchstens
64 Freigabeänderungen je Fenster. Alte Schema-1/2-Proben bleiben separat als
unqualifizierte Altdaten diagnostisch erhalten, ebenfalls höchstens 24 je Fenster;
sie begründen keine aktive Freigabe. Gespeicherte
Zeilen können länger bestehen bleiben, aber die Anwendung qualifiziert nur Belege
innerhalb 45 Tagen sowie ausreichende Tageszahl und begrenzte Streuung. Die Tabelle
zählt nicht gegen die genannten Forecast-/Istzeilengrenzen. Physische Änderungen oder geänderte relevante
Sensor-/Wettermodellbindungen setzen sie zurück; ein reiner Wechsel der
Prognosetage erhält sie. Ohne den optionalen Originaldatenexport wird sie nicht
extern synchronisiert; bei eingeschaltetem Export gehört ihr verwendeter Stand
zu den privaten Replayeingaben.
Ab 0.2.22 enthält der optionale Schattenexport außerdem den tatsächlich
überwachten Beginn einer konfigurierten Messgültigkeitsphase beziehungsweise
`null`. Dieser Zeitbeleg gehört zu denselben privaten Replayeingaben; ohne
Export entsteht daraus kein eigener externer Transfer oder zusätzlicher Store.
[Persistenzvertrag](../technik/implementation-contract.md).

Der optionale Leistungs-Nowcast-Verlauf ist flüchtig und auf 128 Originalberichte
pro Stufe begrenzt; er wird nicht als eigener Store persistiert. Auch der
[frühe Bias-Shadow](../technik/early-bias-shadow.md) speichert keine ausführbaren Modelle.
Seine Diagnosen und getrennten Kandidatenpunkte dienen der lokalen Beobachtung.
Das [Modellvergleichsarchiv](../technik/model-comparison-archive.md) liegt im separaten festen
Store `adaptive_solar.<entry_id>.comparison_v1`, unabhängig vom Primary-Messstore. Es umfasst Wettermitglieder,
operative Ausgabe/Baseline und freigegebene Bias-Shadowpunkte, mit höchstens 120 Tagen,
250.000 Punktzeilen und 1024 ganzen Snapshots insgesamt; die Grenzen können den
Zeitraum verkürzen. Die erste echte lokale Receipt je Arm und lokalem Tag ab 18 Uhr
wird behalten. Große Vergleichsdaten werden nur nach echten Captures/Retentionänderungen
oder für einen noch nicht bestätigten Schreibretry gespeichert; Zählermeldungen
schreiben sie nicht mit.
Es wird keinem externen Dienst zur Verfügung gestellt. Diagnosen enthalten nur
Umfang, Arme, Zeiten und Status; vollständige private Exporte können selbst
gewählte Stufenkennungen und Forecastfeatures enthalten und gehören unter `data/`.

Recorder, HA-Protokolle und Sicherungen haben eigene Aufbewahrungsregeln, die durch
diese Limits nicht geändert werden. Auch unaufgezeichnete große Forecastattribute
schließen eine Aufzeichnung anderer Zustände/Attribute nicht aus.

### Optionaler Originaldatenpuffer ab 0.2.16

`archive_export` ist eine separate Eintragsoption, standardmäßig aus. Sie wird
über den nativen Standort-/Optionsdialog gewählt. Bei ausgeschalteter Option
legt der neue Exportpfad keine Pufferdateien an. Bei Aktivierung liegt je Eintrag
ein eigener Puffer unter
`<HA-Konfigurationsverzeichnis>/adaptive_solar_archive/<entry_id>/`; der Lernstore
bleibt getrennt. Erst erfolgreiches Erstrefresh, Plattform- und Service-Setup
geben dauerhafte Exportwrites frei.

Der Inhalt ist umfangreicher und sensibler als eine bereinigte Diagnose:
ursprüngliche Wetterantworten mit Standort-/Anfrage- und Empfangsbezug,
Normalisierung und Fehlerfälle, vollständige Prognoseausgaben, private
Anlagenkonfiguration mit Entity-IDs, verwendete Beobachtungen mit Berichtzeiten,
Original-Zähler-/Gültigkeits-/Abregelungsberichte, abgeleitete Messintervalle,
Schattenzustand sowie tatsächlich verwendete Fitzeilen und deren Stichtag.
Die Schattenlern-Erweiterung erfasst außerdem die Rohberichte aller konfigurierten
Leistungs-/GHI-/Temperatur-/Windquellen einschließlich unveränderter und ungültiger
Zustände. Pro Berechnung bleiben Rohzustand, Annahme-/Ablehnungsentscheidung,
Referenzgrößen sowie Schattenzustand vor und nach dem Lernschritt erhalten.
Diese privaten Zeitreihen können Betriebs- und Nutzungsmuster sichtbar machen.
Software-/Bibliotheksstände und Inhaltsprüfsummen verbinden diese Daten; sie
anonymisieren den Inhalt nicht. Ausführbare Modell-Pickles werden nicht gespeichert.

Seit Version 0.2.21 gibt es zusätzlich das optionale
[Nachtprofil und kompakte Hostberichte](../archiv/speichersparprofile.md).
Das Nachtprofil reduziert ausschließlich unveränderte, nichtkritische
Diagnosemeldungen; Mess- und Kontrollberichte bleiben erhalten. Kompakte
Qualitätsberichte behalten Entscheidungen und Herkunft, aber nicht jede
Belegreferenz. Diese Optionen ändern weder Recorder noch alte Archive oder
Sicherungskopien und sind keine Anonymisierung. Ohne explizite Auswahl bleibt
die vollständige Diagnoseaufnahme aktiv.

Die lokale Obergrenze beträgt 72 Stunden, 64 MiB Ereignisbytes und 10.000
Ereignisse; Byte-/Zeilengrenzen können das Zeitfenster verkürzen. Zeitbereinigung
erfolgt beim nächsten Append, nicht allein durch Zeitablauf. Dateioverhead,
Warteschlangen- und temporäres Diskbudget sind im
[Speichervertrag](../archiv/archive-storage-contract.md) ausgewiesen. Große Nutzdaten werden
komprimiert aufgeteilt; vollständige Referenzen sind für einen Replay nötig.

`adaptive_solar.export_archive` ist eine authentifizierte Administrator-Leseaktion
mit begrenzten Seiten. Ihre vollständige Antwort ist ein privater Export und
eignet sich nicht für öffentliche Issues. Ein separat eingerichteter Collector
legt die Daten auf dem gewählten privaten Archivhost ab; die HA-Integration
verschickt sie nicht selbst an einen fest eingebauten Empfänger. HA-Token nur
über die Umgebung des Collectors bereitstellen und nicht in Konfigurationen,
Quelltext, Archive oder Reviewpakete schreiben. Für externe Archivkopien gelten
eigene Zugriffs-, Sicherungs- und Aufbewahrungsregeln. Das Hostarchiv unterstützt bei
ausdrücklich ausgeführter Wartung eine rollierende Frist von 24 Kalendermonaten;
eingefrorene Vergleichspakete können bewusst länger aufbewahrt werden. [Bedienung](bedienung.md#8-optionalen-originaldatenexport-einrichten)
und [Archivbetrieb](../archiv/archivbetrieb.md).

## 3. Diagnose, Exporte und öffentliche Fehlerberichte

Die integrierte Diagnoseausgabe lässt Standortkoordinaten, konfigurierte Entity-IDs
und rohe Historienzeilen weg. Sie enthält unter anderem Wettermodelle, Fehlertypen,
Zeitpunkte, Zähler, begrenzte Wetterkorrektur-Rohwertbeispiele, Ressourcen-/Fitdiagnosen
und Bias-Shadow-/Lernstatus je selbst gewählter Stufenkennung. Hinzu kommen begrenzte
Exportstatus-/Größen-/Fehlerangaben, nicht die rohen Exportnutzdaten. Solche Kennungen
können persönliche Bezeichnungen enthalten; die Datei vor Weitergabe prüfen.

**Ab 0.2.24 veröffentlicht und installiert; begrenzter Quellen-/Exportnachlauf bestätigt:**
`learning.<Stufe>.beam_shade_windows` liefert einen lokalen, versionierten
Diagnosesnapshot mit höchstens 648 gespeicherten Sonnenfenstern je Stufe,
einschließlich Legacy-/abgelaufener Fenster. Er enthält Sonnenstandskoordinaten,
aggregierte Faktoren, Freigabestatus/-gründe, Probenzähler und Alter, aber keine
Rohbeobachtungen oder Freigabehistorien. Auch diese Aggregate können lokale
Verschattungsmuster offenlegen und sind vor Weitergabe zu prüfen. Es entstehen
kein zusätzlicher Store, keine längere Aufbewahrung und kein neuer externer
Transfer; das gesamte `learning`-Attribut bleibt vom Recorder ausgeschlossen.
Bestehende Originalarchive, Snapshots und Checkpoints werden nicht umgeschrieben.
Paketquellen, ML-Runtimeanforderungen und der unveränderliche Dependency-Release
aus 0.2.23 bleiben unverändert. Die Diagnose erzeugt keine neue Dashboardressource
und enthält keine separate Liste angenommener ML-Zielintervalle.
[Diagnosevertrag und Grenzen](../technik/schattenfenster-diagnose.md).

Sensorattribute enthalten Forecastkurven, Eingangsqualität und Lerninformationen.
Screenshots und kopierte Entwicklertools-Ausgaben können zusätzliche Namen/IDs zeigen.
Die Capturewerkzeuge sind bewusste lokale Exporte mit weitergehenden Roh-/Zuordnungs-
und Zeitinformationen. `HA_URL` und `HA_TOKEN` nur lokal über die Umgebung setzen;
Archive/Zuordnungen bleiben unter ignoriertem `data/`. Generierte Prüfarbelege gehören
nach `artifacts/`, rohe Reviewdaten nach `reviews/private/`.

Vor einem öffentlichen Issue nur die zur Reproduktion nötigen bereinigten Ausschnitte
teilen. Keine Tokens, internen URLs, Standorte, kompletten Config-Entries, ungeprüften
Diagnosearchive oder Sicherungen hochladen. Eine `.gitignore` schützt keine bereits
versionierten Dateien und anonymisiert keinen exportierten Inhalt.

## 4. Entfernen und Aufbewahrung

Deaktivierung beendet nach dem Entladen die laufenden Beobachtungen und Wetterabrufe
dieses Eintrags. Der Entladepfad kann zuvor noch seinen Verlauf und bereits angenommene
Exportereignisse speichern. Ausschalten von `archive_export` beendet nach dem
Reload neue Exportaufnahmen, löscht aber keine vorhandenen Puffer- oder Hostkopien.
Der Code hat keinen eigenen `async_remove_entry`-Bereinigungshandler für Lernstores.
Eintragsentfernung und HACS-Deinstallation sind deshalb keine Zusage, dass alle
Lern-/Recorder-/Sicherungsdaten oder optionale Exportpuffer und externe Archive
gelöscht werden.

Für vollständige Löschung zuerst Verbraucher und Sicherungsbedarf klären, dann den
Eintrag entfernen und seine exakten Storekeys in einen getrennten administrativen
Löschplan aufnehmen: Primary `adaptive_solar.<entry_id>.history_v2`, optionales `adaptive_solar.<entry_id>.history_delta_v1`, Vergleichsarchiv
`adaptive_solar.<entry_id>.comparison_v1` und nur lesender Legacy-Key
`adaptive_solar.<entry_id>`. Falls jemals MTG verwendet wurde, zusätzlich den vierten
Key `adaptive_solar.<entry_id>.mtg_shade_v1` einschließlich Quellenbindung,
Fallbackbeginn und AC-/DC-Lernproben berücksichtigen; Abschalten löscht ihn nicht.
Auch Recorder-/Backupkopien gehören in den Plan. Beim optionalen Export das eintragsspezifische Pufferverzeichnis,
externe Originale, eingefrorene Datasets und deren Sicherungskopien berücksichtigen. Keine pauschale Löschung
von `.storage` und keine direkten Änderungen laufender HA-internen Daten als
Installationsanleitung verwenden. Es gibt derzeit keine eigene Schaltfläche für
garantiert vollständige Datenlöschung. Aufbewahrung externer Provider liegt außerhalb
der lokalen Integration.
