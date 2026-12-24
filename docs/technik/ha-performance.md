# Schreiblast und Trainingsdaten im HA-Koordinator

Entwicklungsstand vom 24.12.2026 auf Basis von 0.2.25 mit Fit-Wiederverwendung.
Der [Offlinevergleich](../entwicklung/benchmark-ha.md) und die Tests betreffen
die Verarbeitung identischer Eingaben. Produktivmessung und Prognosegüte
bleiben getrennte Nachweise. Es gibt keine zusätzlichen Entitäten, Optionen,
Binärpakete oder Änderungen der Abruffristen.

## Welche Daten sich ändern

Ein Zählerbericht kann einen neuen Messabschnitt abschließen, den letzten
Abschnitt durch eine zusammengefasste Zeile ersetzen oder nur den nächsten
Anker festlegen. Ungültige Messungen, Qualitäts- und Abregelungssignale
unterbrechen gegebenenfalls die Kontinuität. Zeitanker, offene Zählerdifferenzen
und die seit dem Start überwachten Freigaben bleiben flüchtig. Ein alter
Anker würde eine Messung über den unbeobachteten Ausfall hinweg vortäuschen.
Nach Neustart beginnt die Beobachtung wieder mit einem echten Bericht.

Die erste Anforderung setzt weiterhin eine Frist von 30 Sekunden. Folgeberichte
verschieben sie nicht. Beim Speichern zählen die nach der bisherigen Retention
verbleibenden Daten einschließlich neuer Messabschnitte, ausgewählter
Forecast-Origins, Schattenzustand, Tagesprognosen, Kurven und Herkunft. Auch
ohne neue Energie kann eine Änderung vorliegen. Eine unveränderte logische
Sicht benötigt nach bestätigter Speicherung keinen erneuten identischen Patch.
MTG, Vergleichsarchiv und Exportjournal behalten ihre eigenen Schreibwege.

## Checkpoint und kumulatives Delta

Pro Eintrag bleibt `history_v2` der vollständige Checkpoint. Der alte
Legacy-Key bleibt nur lesbar. Ein passender vollständiger v2-Stand kann nach
Validierung direkt als Basis dienen. Eine neue Installation, ein notwendiger
Vertragswechsel oder ein erfolgreicher Wiederanlauf mit Delta schreibt beim
nächsten Speichern einen vollständigen Stand. Vor erfolgreichem Setup gibt es
keine Migration auf Platte.

`history_delta_v1` ist ein einzelner optionaler HA-Store. Er beschreibt alle
Änderungen gegenüber genau einem per SHA-256 gebundenen Checkpoint. Er braucht
keine früheren Deltas. Unveränderte Zeilenfolgen in `archive` und `intervals`
werden durch halboffene Indexbereiche ersetzt, geänderte Zeilen vollständig
abgelegt. Die Reihenfolge enthält auch die Information über entfallene Zeilen.
Für Tagesdaten und `beam_shade_v1` werden geänderte Felder als Ganzes übernommen.
Ein zusätzlicher Hash bindet Basiskennung und Änderungen. Nach 120 bestätigten
Delta-Schreibvorgängen löst die nächste Änderung einen Checkpoint aus, ebenso
ein kompakter JSON-Deltainhalt über 1 MiB. Einrückung, Hash und HA-Hülle kommen
zur tatsächlichen Dateigröße hinzu. Solange ein Checkpoint besteht, kann er
bereits logisch entfernte Daten enthalten. Die Grenzen der aktiven Historie
gelten unverändert.

Der Eventloop übernimmt die Momentaufnahme der äußeren Container. Veröffentlichte
Zeilen samt Features und Messstücken dürfen Schreiber ausschließlich durch
Ersetzen einer ganzen Zeile ändern. Der Koordinator hält die Basiszeilen
für den Identitätsvergleich fest. Die Arbeiter berechnen Inhalt und Prüfsummen,
serialisieren und prüfen die gespeicherte Datei. Timer, Tagesimport und
Abschluss teilen sich eine Schreibsperre. Währenddessen eintreffende Berichte
lösen eine eigene Frist aus. Es gibt keine zusätzliche Datenbank.

Beide Stores verwenden atomare HA-Schreibvorgänge. Eine unterbrochene
Delta-Aktualisierung lässt den alten oder den neuen vollständigen Patch
zurück. Beim Checkpointwechsel kennzeichnet
`supersedes_history_delta_sha256` exakt den überholten Patch. Erst nach
Rücklesen und Verzeichnissynchronisation darf dieser entfernt werden. Ein
Fehler beim Entfernen macht den bestätigten Checkpoint nicht ungültig.
Nach einem Schreibfehler im laufenden Betrieb wird ein neuer Versuch geplant.
Während eines anhaltenden I/O-Fehlers sind unbestätigte Änderungen gefährdet.
Die Frist ist keine Garantie für einen Plattenabschluss innerhalb von 30 Sekunden.

Beim Laden prüft der Koordinator zuerst die HA-Hüllen, die Paarung und
den Patch, dann den bisherigen Fachvertrag auf der rekonstruierten Sicht.
Ein verwaistes oder widersprüchliches Delta sperrt die Primärhistorie gegen
Schreiben. Eine fehlende Delta-Datei ist dagegen bei einem eigenständigen
Checkpoint normal. Deshalb ist ein beim Kopieren ausgelassenes aktives Delta
aus der Basis allein **nicht erkennbar**. Beide Dateien immer aus demselben
konsistenten Sicherungszeitpunkt übernehmen. Für eine Offlineprüfung rekonstruiert
`history_delta.restore(primary_data, delta_data)` die logischen Daten aus
den beiden `data`-Objekten. Der vollständige Restore prüft zusätzlich die
Hüllen, Konfigurationsbindung und die fachlichen Grenzen.

## Vorbereitung vor dem Modellfit

Die bisherige Signatur schützt den teuren Fit erst nach dem Abgleich von
Messungen und Archiv. Der neue flüchtige Cache hält pro Koordinator genau
einen abgeschlossenen Abschnitt dieses Abgleichs. Seine Grenze liegt an
UTC-Mitternacht oder am früheren Anfang einer darüberliegenden Messzeile.
Beide Listen müssen an der Grenze vollständig teilbar sein. Ein Ziel oder
Messintervall über der Grenze, eine noch ausstehende frühere Meldung oder
eine ungeeignete Reihenfolge erzwingt die vollständige Berechnung. Dasselbe
gilt für externe Aufrufe mit dynamischer Schattentabelle oder ohne Cutoff.

Die Kennung bindet Grenze, Ausgangsgrenzen, Zeilenzahlen und alle früheren
Zeilen in ihrer Reihenfolge einschließlich verschachtelter Messstücke,
Qualität, Quellen, Verfügbarkeit und Features. Die typisierte Kodierung
über `marshal.dumps` dient nur der Hashbildung im Arbeitsspeicher. Es wird
kein Marshal-Inhalt eingelesen oder gespeichert. Korrekturen und Pruning
ändern die Kennung oder den erneut berechneten Teil. Zeitrücklauf,
Tageswechsel und Freigabezeitpunkte werden je Lauf geprüft. Bei Reload oder
Neukonfiguration erhält der neue Koordinator einen leeren Cache.

Nur abgeschlossene Stichproben, Diagnosedaten, Zeitabdeckung und offene
Endpunktfenster werden weiterverwendet. Der aktuelle Bereich bekommt neue
Messindizes. Offene Fenster nutzen auch frühere Originalausgaben und
berücksichtigen bereits belegte Direktziele. Der neue Stand wird erst mit
erfolgreichem Forecast übernommen. Vollständige expandierte Indizes bleiben
auf den Workeraufruf begrenzt. Das Laden prüft die Ausgangsgrenzen aller
Messstücke bei der ohnehin nötigen Expansion. Fit-Signatur, Reihenfolge,
numerische Verfahren und Zeitgrenzen bleiben erhalten. Jede Ausgabe behält
ihre eigenen vollständigen Replay-Chunks und die bisherigen Cursorregeln.

## Teilmodelle bei einem erneuten Fit

Bei gleichen Trainingszeilen und unveränderter zeitlicher Zulassung verwendet
der Koordinator weiterhin den vollständigen Learner mit seinem ursprünglichen
Fit-Zeitpunkt. Kommen neue Daten hinzu, können sich nur die jüngsten
Validierungsstunden ändern. Bisher baute der Learner dann auch die unveränderten
Regressoren für frühere Zeitfenster komplett neu auf.

Bei einem erforderlichen Fit berechnet der Koordinator zuerst wie bisher die
zulässigen Trainingsblöcke einschließlich Empfangszeiten, Schattenauswahl und
Überlappungsgewichten. Erst am einzelnen Aufruf von
`GradientBoostingRegressor.fit` vergleicht er den Hauptregressor und die
kausalen Teilmodelle mit dem letzten erfolgreichen Fit desselben Eintrags.
Ein SHA-256 bindet Wechselrichter, Regime, Merkmalsnamen, Modellparameter
einschließlich festem Zufallsstart sowie Typ, Form, Reihenfolge und Bytes
von Merkmalsmatrix, Residuen und Gewichten. Bei Änderungen, nicht unterstützten
Eingaben oder fehlendem Treffer trainiert der Learner regulär.
Auch bei Treffern ermittelt er Validierung, Kalibrierung, Schattenfreigaben,
Aktivierung und Diagnosen für die aktuelle Ausgabe neu. Für den Export
gelten die aktuellen Fit-Stichproben und der aktuelle Fit-Zeitpunkt.

Fertige Modelle dienen ausschließlich der Vorhersage. Der Worker baut einen
eigenen Nachfolger auf. Erst nach erfolgreicher Archivauswahl übernimmt der
Koordinator diesen zusammen mit dem Learner. Ein fehlgeschlagener Fit
verwendet weiterhin die Physik. Bei Rücksprung vor den Fit-Zeitpunkt,
Reload, neuem Koordinator und Neustart beginnt die Wiederverwendung leer.
Das Archiv-Replay kann die Modelle unabhängig davon regulär trainieren.

Pro Eintrag bleibt eine Generation im RAM. Während des Fits können Vorgänger
und Kandidat gleichzeitig existieren und dieselben Modelle referenzieren.
Je Generation gelten 48 Modelle und 24 MiB geschätzter Modellbedarf als
Aufnahmegrenzen. Pro Modell zählen 64 KiB plus je Baum 4 KiB und 128 Byte
je maximal möglichem Knoten. Bei 100 Bäumen der Tiefe drei passen bis zu
37 Modelle hinein. Weitere Modelle werden berechnet und für diesen Lauf
genutzt. Die Grenzen betreffen ausschließlich die Wiederverwendung zwischen
Fits. Sie begrenzen weder den temporären Arbeitsbedarf noch den Prozess-RSS.
Es gibt keine neuen gespeicherten Daten oder Änderungen des Exportformats.

## CPU-Zeit im Exportjournal

Messberichte lösen auch zwischen Prognosen Schreibvorgänge im Exportjournal
aus. Der HA-Worker nutzt die bei der Kapazitätsprüfung ermittelten Zähler
für den Status nach dem Commit. So entfällt bei neuen Stapeln die zusätzliche
Summierung aller Ereignisgrößen vor und nach dem Schreiben. Der Abruf zählt
die kanonischen Bytes je neu hinzukommendem Ereignis und validiert die
fertige Seite. Im [Speichervertrag](../archiv/archive-storage-contract.md)
sind die Grenzen, Fehlerfälle und Cursor beschrieben.

Das Journal bleibt kompatibel mit dem bisherigen Archivhost. Weder der
Abrufrhythmus noch die SQLite-Synchronisation oder die Aufbewahrung ändern
sich. Der optionale native Originalreader auf dem Host bindet auch reine
Journaländerungen über den Hash der gemeinsamen Python-Datei. Deshalb
werden dessen Differentialtests und die des Qualitätsbackends separat
ausgeführt. Ein HA-Update ändert die Hostinstallation nicht.

## Upgrade und Rückweg

1. Vor dem Wechsel Codehash, Optionen, Quellbindungen, Journalgenerationen,
   letzte Cursor und Historienbestände festhalten. Vollständige HA-Sicherung
   nach sauberem Entladen oder konsistenter gemeinsamer Snapshot. Lesbarkeit
   und Wiederherstellung isoliert prüfen.
2. Externe [Quellenbindungen](../archiv/istwert-qualitaetsadapter.md) bei
   jedem Python-Codewechsel getrennt behandeln. Den alten Zeitraum vor dem
   Wechsel beenden. Neuen Producerhash und Messgrenzen an Originalexporten
   prüfen. Cursor und Generationen beibehalten.
3. Nach autorisierter Installation Restore, ersten Fit, Folgeausgaben,
   Speicherfehler, Store-Paar und vollständigen Abruf jeder Quelle prüfen.
   Ein Test der Aktualisierung ersetzt keine Prüfung des Start- und Abschlusspfads.
4. Zum Downgrade noch mit dem neuen Code sauber entladen oder HA geordnet
   beenden. Erst bei verifiziertem aktuellem `history_v2` und **fehlendem**
   `history_delta_v1` den gesicherten Code wieder einsetzen. Alte Versionen
   ignorieren aktive Deltas. Bei Schreibfehlern oder unklarer Paarung
   anhalten, vollständiges Paar bewahren und mit dem neuen Code isoliert
   prüfen. Keine direkten Eingriffe in produktive Store-Dateien. Die Rückkehr
   zu einem älteren Backup kann zwischenzeitliche Daten verlieren und
   erfordert eine eigene Entscheidung.
