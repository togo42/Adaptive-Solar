# Adaptive Solar im lokalen HA-Prozess messen

Der [Benchmark](../../scripts/benchmark_ha.py) vergleicht zwei Quellstände
unter Linux mit denselben privaten Eingaben. Er verwendet HA Core, die echten
Koordinatoren, native Stores und ein leeres lokales Exportjournal je Prozess.
Eine zusätzliche [Drei-Tage-Probe](../../tests/test_ha_multiday_replay.py)
prüft beide Berliner Zeitumstellungen mit stündlichen Aktualisierungen,
fünfminütlichen Zählerständen, unterschiedlicher Bewölkung, Nacht, Abregelung,
fehlenden und verspäteten Werten sowie einem Neustart des Koordinators.

## Eingaben vorbereiten

Nur mit einer autorisierten privaten Kopie unter `data/` arbeiten. Zugangsdaten,
gesamte Konfigurationsdateien und Fremdintegrationen sind unnötig. Für jede
Anlage mit aktiviertem MTG und Originalexport benötigt der Lauf folgende Dateien.

| Relativer Pfad | Inhalt |
| --- | --- |
| `entries.json` | Objekt mit Eintrags-ID als Schlüssel, darunter `options` einschließlich vollständigem `site`, Exportoptionen und MTG-Bindung |
| `.storage/adaptive_solar.<ID>.*` | Zusammengehörige unveränderte HA-Store-Dateien aus der Sicherung einschließlich aller vorhandenen Geschwister |
| `adaptive_solar_inputs/*.json` | Lokaler MTG-Handoff gemäß Optionen |
| `<ID>.jsonl` | Durchgehende Sequenz originaler Journal-Envelopes je Zeile, beginnend vor der letzten vollständig enthaltenen `forecast_issued`-Ausgabe vor dem Start, einschließlich Chunks und aller Berichte bis zum Ende |

Die Sicherung muss zum Start passen. Vorab Zeitstempel, Datenvertrag, letzte
Messung, Cutoff, Abdeckung und Endcursor prüfen. Eine lückenlose Teilsequenz
allein belegt keine Randabdeckung. Dateien und Quellstände vorher per SHA-256
fixieren. Der Benchmark validiert die Eingabe-Envelopes, vergleicht die
Dateihashes vor/nach dem Lauf und liest nur Kopien im temporären Arbeitsbaum.
Einen vertrauenswürdigen, lokalen Arbeitsbaum auf einem echten Dateisystem
verwenden. Bei tmpfs sind Schreibzähler nicht vergleichbar.

## Vergleich durchführen

Das Beispiel setzt die [Prüfumgebung](entwicklung.md) und die Variablen
`INPUT`, `ENTRY_ID`, `START` (ISO-Zeit mit UTC-Offset) voraus. Für die
Laufzeitprüfung eine eigene Umgebung mit den tatsächlichen Versionen von
Core, NumPy, SciPy, pvlib und scikit-learn verwenden. `BASE` bezeichnet einen
neuen privaten Ordner. Der ursprüngliche Quellstand muss importiert werden,
auch wenn bereits ein Paket im Testsystem installiert ist.

```bash
umask 077
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 PYTHONHASHSEED=0
mkdir "$BASE"
git archive a0bf1b8 custom_components | tar -xf - -C "$BASE"
run_ha_benchmark() {
    .venv/bin/python -B -c 'import sys,runpy; sys.path[:1]=[sys.argv.pop(1)]; runpy.run_path("scripts/benchmark_ha.py",run_name="__main__")' "$@"
}
run_ha_benchmark "$BASE" "$INPUT" "$ENTRY_ID" "$START" --seconds 660 > "$BASE/before.json"
run_ha_benchmark "$PWD" "$INPUT" "$ENTRY_ID" "$START" --seconds 660 \
    --compare "$BASE/before.json" > "$BASE/after.json"
.venv/bin/python -m pytest -qs tests/test_ha_multiday_replay.py
```

Für jede Anlage getrennt und in frischen Prozessen ausführen. Die Ausgabe
`producer` gegen den jeweiligen Quellhash und die Laufzeitversionen prüfen.
`--compare` verlangt identische Bibliotheken, Eingabehashes, Startzeit, Dauer
und fachliche Prüfsummen. Eine Abweichung führt zu Exit ungleich null.
`--audit-saves` zusätzlich in einem separaten Lauf verwenden. Dieser liest
nach jeder Speicherfrist die logische Historie von Platte zurück, vergleicht
sie mit der Live-Sicht in der lokalen Instanz und ermittelt SHA-256, Bytezahl
und Serialisierungs-CPU je Feld mit separater HA-JSON-Hülle. Diese Teilgrößen
sind wegen der Hüllen nicht additiv. Auditzeiten aus dem Zeitvergleich ausschließen.

## Messgrenzen

- Die virtuelle UTC-Uhr bestimmt die Ausgabegrenzen. Die letzte bereits
  vorhandene Wettertrajektorie und der Satelliten-Handoff bleiben konstant.
  Meldungen gehen mit ihren originalen Zeit- und Einheitenfeldern an die
  Koordinator-Callbacks. Die Frist ab der ersten Anforderung wird beschleunigt
  ausgelöst. Das Journal wird nach jedem Bericht geleert und vollständig
  geprüft. Diese definierte Reihenfolge ersetzt die zufälligen Überlappungen
  und das Batching eines laufenden HA-Systems.
- `cycles` enthält Prozess-CPU und Laufzeit der vollständigen Aktualisierung
  einschließlich RAW, MTG, Lernentscheidung, Vergleichsarmen, Replayaufbereitung
  und Archivauswahl. `drained_wall` schließt den Exportworker ein.
  `phases` nennt Thread-CPU und Wallzeit je Aufruf in Sekunden. Aufrufe
  verschachteln sich. Die erste Aktualisierung enthält den Startfit.
  Wiederkehrende Vorbereitung separat über `join` ab der zweiten Ausgabe messen.
- Für neue Trainingsdaten den Zeitraum über mindestens eine weitere
  abgeschlossene Zielstunde ausdehnen. `phases.fit` misst den gesamten
  Aufruf von `ResidualLearner.fit` mit allen Teilmodellen. Die erstmalige
  Anpassung, spätere Anpassungen und vollständige Wiederverwendungen getrennt
  auswerten. Nur bei einem ausgeführten Fit mit aktivem Teilmodellcache
  enthält `fit_cache` die Anzahl gespeicherter Modelle (`size`), den
  geschätzten Platzbedarf (`bytes_used`) und die in diesem Fit angefallenen
  Zähler. `hits` zählt übernommene Modelle, `misses` neue Signaturen,
  `bypasses` übersprungene Vergleiche, `capacity_skips` wegen Platzmangels
  ausgelassene Aufnahmen und `errors` interne Cachefehler. Fehlende
  Zähler innerhalb eines befüllten Objekts sind null. Für den Gesamteffekt
  zusätzlich die Prozess-CPU über das gesamte Fenster vergleichen.
- `metrics` umfasst Restore bis einschließlich lokaler Journalverarbeitung
  und fälliger Speicherungen. `close` und der zweite Restore sind getrennt.
  Die Startzeit des Koordinators ergibt sich aus Restore und erster Ausgabe.
  Core-Boot, Netzabruf, Plattformregistrierung und andere Integrationen sind
  nicht enthalten. RSS und Peak-RSS sind Prozesswerte in KiB. Der 5-ms-Takt
  erfasst verspätete Eventloop-Callbacks samt GIL- und Betriebssystemeinfluss.
- `writes` erfasst vorbereitete HA-Store-Hüllen, Größe und Serialisierungs-CPU.
  `/proc/self/io` liefert die vom Prozess geschriebenen Bytes (`wchar`),
  Schreibaufrufe und dem Blockgerät zugerechnete Bytes (`write_bytes`).
  `cancelled_write_bytes` separat betrachten. Pagecache, Dateisystem,
  Kompression, ZFS und Gast unterscheiden sich. Keine Umrechnung in NAND-Bytes.
- Die Ergebnisprüfung umfasst die vollständigen Trainingssignaturen, Fit- und
  Wiederverwendungszähler, Status, Prognosen, Ausgabeprovenienz, Archive,
  Intervall- und Schattenzustände, Tageskurven und den ausgelesenen Journalstrom.
  Für den Vergleich werden lokale UUIDs deterministisch vergeben, der
  Producerhash allein im Testjournal auf die eingefrorene Identität gesetzt
  und der zufällige Journal-Generationswert samt vorher geprüfter Hüllensumme
  aus dem Vergleich entfernt. Die numerische Toleranz ist null. Kein
  Testjournal darf zum produktiven Archiv gelangen. Ein neuer Produktivbuild
  benötigt seine eigene Producerbindung.
