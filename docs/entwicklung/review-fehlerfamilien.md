# Fehlerfamilien gemeinsam prüfen

Stand: 11.11.2026; Arbeitsablauf einschließlich der Erkenntnisse aus der
MTG-Inbetriebnahme. Die Inventur der Schreibwege stammt aus der Entwicklung
nach `5a53b08`; dieses Dokument erteilt keine neue Releaseabnahme.
Dieser Ablauf ergänzt die [Validierung](validierung.md#4-lokale-prüfung-und-review).
Transferfreigaben, Quellhashbindung und die Sicherheitsgrenzen externer Reviewer
bleiben unverändert. Ein lokaler Subagentenreview ist kein Provider-Vollreview.

## Vorgehen bei Befunden

1. Den Fehler am alten Stand reproduzieren und die verletzte Regel benennen.
   Beispielsweise: Eine Berichtausgabe darf keine Eingabe überschreiben und
   keinen fremden Baum im Originalarchiv anlegen.
2. Alle Einstiegspunkte derselben Fehlerfamilie erfassen, bevor ein Nachreview
   startet. Schreibende Helfer anhand der folgenden Tabelle prüfen; bei
   Zeitfehlern alle Ausgabe-/Empfangs-/Zielgrenzen, bei Vergleichsfehlern alle
   betroffenen Auswertungsarme und Kennzahlen verfolgen. Bei Einheitenfehlern
   sämtliche numerischen Eingangsklassen sowie Metadatenwechsel, Unterbrechung
   und Wiederanlauf der Messkontinuität über native HA-Ereignisse prüfen.
3. Bestätigte Geschwisterfälle gemeinsam korrigieren. Regressionen prüfen das
   beobachtbare Ergebnis einschließlich Originalerhalt und zulässiger Fälle;
   sie spiegeln nicht lediglich die neue Implementierung. Mindestens einen
   tatsächlichen Einstiegspunkt durchlaufen: Ein korrekter Schutzhelfer genügt
   nicht, wenn sein Aufrufer zuvor einen Symlink auflöst und dessen Identität
   verwirft. Native HA-Pfade zusätzlich ohne verändernde Testadapter prüfen,
   wenn diese Threadwechsel oder verzögerte Callbacks verdecken können.
   Bei umfangreichen Eventloop-Arbeiten Restore, Speichern und laufende
   Archivauswahl gemeinsam betrachten. Native Reaktionsproben müssen während
   der Workerarbeit laufen; zusätzlich tatsächliche Verfügbarkeit, gleichzeitige
   Messereignisse, Retention, Importe und Abschlussgrenzen prüfen. Kleine,
   begrenzte Zustandsübernahmen bleiben auf dem zuständigen Eventloop.
   Bei Statusnamenskollisionen sowohl frei gewählte Kennungen gegen technische
   Schlüssel als auch mehrdeutige zusammengesetzte Schlüssel prüfen. Produzent,
   HA-Anzeige, JSON-Export und strikter Replayvergleich müssen denselben
   kanonischen Vertrag verwenden; eine alte flache Ansicht ersetzt ihn nicht.
4. Ein anderer Bearbeiter prüft die Korrektur und ihre Aufrufer gezielt. Befunde
   als konsolidierte Liste zurückgeben; die erste Entdeckung beendet die Suche
   innerhalb des vereinbarten Umfangs nicht. Gegenbeweise dürfen einen Befund
   widerlegen, ohne vorsorglich Produktionslogik hinzuzufügen.
5. Nach Abschluss aller Familienprüfungen die integrierte Änderung einmal
   insgesamt prüfen und die erforderliche Testsuite ausführen. Neue Änderungen
   oder konkrete offene Risiken können weitere Prüfungen erfordern. Es gibt
   weder eine feste Ein-Review-Garantie noch automatische Wiederholungen eines
   Vollreviews nach jedem einzelnen Fix.

Prüfbericht und Urteil nennen den tatsächlichen Umfang, Quellstand, Prüfer und
Nachweisgrenzen. Ein fokussierter Nachreview ersetzt keinen behaupteten neuen
Vollreview. Alte akzeptierte Receipts gelten weiterhin ausschließlich für ihre
ursprünglichen Bytes. Frühere Reviewurteile als historischen Kontext kennzeichnen;
eine ausdrücklich unabhängige Erstsuche erhält sie erst beim Ergebnisabgleich.
Ein Volltextscope wird dafür nicht stillschweigend gekürzt.

## Prüfschleifen begrenzen

Die MTG-Arbeit zeigte am 11.11.2026 neben echten Fehlerkorrekturen vermeidbaren
Prozessaufwand. Diese Unterscheidung gehört zum Abschlussbericht; die Anzahl
der Durchgänge ist kein Qualitätsnachweis.

| Ursache | Erkenntnis für weitere Aufträge |
| --- | --- |
| Verwandte Zeit-, Einheiten-, Quellen- und Grenzwertfehler kamen über mehrere Korrekturrunden hinzu. | Zuerst die betroffene Fehlerfamilie einschließlich Aufrufern und Ausgaben untersuchen; bestätigte Fälle und Regressionen gemeinsam fertigstellen. |
| Ein Werkzeug importierte einen älteren installierten Quellstand. Eine Laufzeitprüfung erwartete eine andere Neustartquittung; ein erster Kontrollabruf traf noch die Startphase. | Vor dem ersten produktiven Schritt tatsächliche Importpfade und Werkzeugverträge prüfen; Quittung, laufenden Start und abgeschlossene Laufzeitprüfung getrennt behandeln. |
| Wiederholt erweiterte Prüfumfänge und Änderungen nach dem Einfrieren erzeugten neue Hashbindungen und Nachprüfungen. | Den erforderlichen Umfang und Abschluss vorab bestimmen, Korrekturen vor dem Einfrieren bündeln und weitere Durchgänge konkret begründen. |

Für den nächsten Auftrag gilt:

1. **Ziel und Abschluss festlegen.** Aus dem Nutzerauftrag die erforderlichen
   Ergebnisse und Nachweise ableiten: Implementierung, Installation, Aktivierung
   und Messgüte getrennt benennen. Technisch aktiviertes Lernen darf nachts
   pausieren; eine positive Tagesprobe oder ein späterer Genauigkeitsnachweis
   wird dadurch nicht zur zusätzlichen Installationsbedingung. Bestehende
   Kontroll- und Quellenqualitätsgates bleiben wirksam.
2. **Vorbereitung früh erledigen.** Checkout, fremde Änderungen, Interpreter,
   tatsächlich importierte Modulpfade und Versionen lesen. Werkzeugantworten
   anhand ihrer aktuellen Schnittstelle und realen Rückgaben behandeln.
   Vor einem produktiven Schreibzugriff müssen die verwendeten Importpfade
   zum geprüften Stand gehören; ein bloß gesetzter `PYTHONPATH` ist kein Beleg.
3. **Arbeit bündeln.** Bei angeforderter oder sinnvoller Delegation klare
   Zuständigkeiten und einen gemeinsamen Quellstand vergeben. Bearbeiter liefern
   konsolidierte Befunde innerhalb ihres Umfangs. Implementierung und
   Betriebsplanung können parallel vorbereitet werden; Änderungen und abhängige
   Prüfungen bleiben geordnet. Keine zusätzliche Agenten- oder Modellrunde
   ohne konkrete Fragestellung.
4. **Erst korrigieren, dann einfrieren.** Betroffene Familien einschließlich
   Dokumentation fertigstellen, passende Verhaltenstests ausführen und den
   integrierten Stand aktiv selbst prüfen. Danach den erforderlichen
   Reviewumfang einfrieren und die Abschlussprüfung durchführen. Ein neuer
   Hash allein begründet keinen beliebig erweiterten fachlichen Prüfumfang;
   geänderte Bytes benötigen trotzdem ihre erforderliche neue Bindung.
5. **Weitere Prüfungen begründen.** Nach bestandenen erforderlichen Prüfungen
   zum Abschluss übergehen. Zusätzliche Tests oder Reviews benötigen neue
   Änderungen, fehlgeschlagene Prüfungen oder ein konkretes ungelöstes Risiko.
   Unveränderte Nachweise nur innerhalb ihres ursprünglichen Umfangs nutzen;
   einen Teilreview niemals als Vollabnahme ausgeben. Verlangt das gewählte
   Integritätsverfahren eine neue Gesamtprüfung, diese gebündelt ausführen.
6. **Fehler richtig einordnen.** Quellfehler, lokale Umgebung, Transport,
   Parservertrag und noch laufenden Start unterscheiden. Einen unveränderten
   deterministischen Fehler nicht durch Wiederholungen oder weitere Reviewer
   behandeln. Eine Startphase erfordert einen späteren Readback; vor einem
   erneuten Schreib- oder Neustartbefehl zuerst den tatsächlichen Zustand lesen.

Diese Regeln sparen administrative Wiederholungen. Erforderliche unabhängige
Prüfungen, unveränderte historische Originale, Hash-/Kontextprüfungen, frische
Sicherungen und produktive Readbacks bleiben erhalten. Ein neuer Auftrag zur
Betriebskonfiguration erhält einen eigenen gezielten Nachweis; er öffnet nicht
automatisch den gesamten abgeschlossenen Implementierungsauftrag erneut.
Private Fehlerprotokolle, Installationsdaten und Laufzeitbelege bleiben unter
ignoriertem `data/docs/betrieb/` und werden hier nicht veröffentlicht.

## Inventur der Schreibwege

Die Tabelle erfasst die Python-CLI-Einstiegspunkte dieses Entwicklungsstands
einschließlich indirekter Schreiber. Sie ist eine Wartungsübersicht, kein
Nachweis gegen beliebige gleichzeitige Manipulationen des Dateisystems.
Bei neuen Helfern oder neuen Schreibarten die passende Zeile ergänzen.

| Einstiegspunkt | Schreibart / Ziel | Schutzregel und Zuständigkeit |
| --- | --- | --- |
| `benchmark_ha.py` | Temporäre HA-Konfiguration und Journal in eigenem Verzeichnis unter `artifacts/`, Bericht auf stdout | Eingabekopien, eigener temporärer Baum, SHA-256-Abgleich vor und nach dem Replay |
| `forecast.py`, `evaluate.py` | Bericht atomar ersetzen | `replay_paths`: Eingaben, Programme und Ressourcen erhalten; Ziel vor Lesen und Veröffentlichung prüfen |
| `analyze_learning_support.py`, `qualify_actuals.py` | Bericht atomar ersetzen | Gemeinsamer Programmschutz und sämtliche expliziten Daten-/Policy-/Qualitätseingaben |
| `continuous_quality.py`, `replay_archive.py` | Bericht atomar ersetzen | Zusätzlich außerhalb der Quellarchivwurzel, lexikalisch und aufgelöst |
| `replay_shading.py` | Temporären JSONL-Bericht atomar veröffentlichen | Gemeinsamer Ausgabeschutz vor Ausgabe und Veröffentlichung; Quell-/Pinprüfung vor Veröffentlichung abschließen |
| `capture_actuals.py`, `capture_ha.py` | JSONL anhängen | Dedizierte Datei, Elternpfad vor Abruf festhalten und Dateiname für Symlinksperre erhalten; private Grenze vor/nach Abruf, Eingaben/Programme, geöffneten Deskriptor und Pfadidentität prüfen; vollständige Altzeilen erhalten |
| `archive.py export-observations` | Neue Exportdatei veröffentlichen | Ziel außerhalb des Quellarchivs; Veröffentlichung ohne Überschreiben bestehender Ziele |
| `archive.py export-dataset` | Neues Exportverzeichnis | `ArchiveStore.export_dataset`: neues Ziel außerhalb der gesamten Quellarchivwurzel; Originale und Pins erhalten |
| `archive_host.py` | Status atomar ersetzen; Writerlock öffnen | Statusverzeichnis und alle festen Status-/Locknamen vor Anlage gegen Archiv, Hostkonfiguration und konfigurierte Eingabedateien prüfen |
| `archive.py collect`, `capture_weather.py`, `archive_observations.py` | Originale aufnehmen, Index fortschreiben | `ArchiveStore` besitzt den ausdrücklich gewählten Archivbaum; keine Berichtausgabe in dessen Originalablage |
| `archive.py pin`, `maintain`, `migrate-layout`, `rebuild-index` | Archivverwaltung, teils Löschen/Umordnen | Native Archivoperationen mit eigenen Pin-/Hash-/Transaktionsregeln; keine allgemeinen Berichtschreiber |
| `archive.py stats`, `verify`; Replay-/Qualitätsleser | Archiv öffnen und ggf. abgeleiteten Index abgleichen | Ein Archivleser ist nicht automatisch frei von Dateischreibzugriffen; Originalprüfung bleibt Pflicht |
| `install_archive_host.py` | Venv anlegen; Pakete installieren | Explizit gewählte isolierte Hostumgebung; eigener Installationsauftrag, keine Ausführung bei einem bloßen Quellreview |
| `build_haos_wheel.py` | Neuer Buildbaum, Downloads und Buildausgaben | Neues direktes Unterverzeichnis des dedizierten `/work`-Mounts; vorhandene Ziele nicht wiederverwenden |
| `build_ml_runtime.py` | Neue Dependency-Releaseassets, keine Downloads | Frisches direktes Unterverzeichnis von `artifacts/`, keine Symlink-Eltern; alle Eingaben, Wheelmetadaten und Quell-/Lizenzbeigaben vor erster Zielanlage prüfen; bestehende Ziele nie überschreiben |
| `review.py` | Neue private Reviewablage und Laufartefakte | Neues Verzeichnis unter `reviews/private/`; Scope/Transfer/CLI-Audit separat, kein Schreiben in Quellarchive |

`replay_paths.py` und `actual_quality_io.py` sind gemeinsame Hilfsmodule ohne
eigene CLI-Ausgabe. Die native HA-Persistenz verwendet feste `Store`-Schlüssel;
das Exportjournal verwendet `ArchiveJournal`. Deren Lebenszyklus, Migration und
Retention gehören zur HA-/Archivprüfung, nicht zum Schutz frei gewählter
Berichtziele. Shell-/systemd-Installation und native Providerwerkzeuge sind
gesonderte Betriebs- beziehungsweise Reviewabläufe.

Für eine betroffene Tabellenzeile mindestens Eingabekollision, Programmkollision
und gegebenenfalls Archivkollision beurteilen. Direkte Pfade sowie die bereits
unterstützten Symlink-/Hardlinkfälle beachten. Eine Grenze auf `data/` allein
schützt keine Eingaben oder über Hardlinks erreichbaren Inodes. Atomarer Ersatz
und Append sind unterschiedlich: Append verändert den geöffneten Inode.
Bei einer Pfadkorrektur auch prüfen, ob ein bisher festgehaltener Elternalias
nun über einen Netzabruf hinweg neu aufgelöst wird. Die CLI-Regressionen prüfen
sowohl das Umhängen des ursprünglichen Alias als auch eine ersetzte Zielwurzel.

## Bewusst getrennte weitere Arbeit

Der Support-Guard bleibt ein Offlineexperiment mit unveränderter Policy. Weitere
Schwellen oder automatische Aktivierung benötigen qualifizierte prospektive
Vergleiche; Tests und Review allein liefern diesen Nachweis nicht.

Die Verlagerung von Offlineanalysemodulen aus der ausgelieferten Integration ist
ein eigener späterer Schritt. Der derzeitige Producerhash umfasst weiterhin alle
Pythondateien der Integration. Eine Auslagerung muss Paket-/Importpfade,
Hostinstallation und alte Replays prüfen; der Runtime-Producerpin darf dabei
nicht durch eine ungeprüfte Liste angeblich relevanter Dateien abgeschwächt werden.
Archivscans erst anhand von Laufzeit und Datenumfang bewerten, bevor zusätzliche
Indizes oder Caches eingeführt werden.
