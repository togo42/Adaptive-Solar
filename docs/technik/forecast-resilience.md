# Fehlerbehandlung und Ressourcen der Prognose

Version 0.2.15 ergänzt die bestehende Physik- und Lernpipeline.
Historische Quell- und Testangaben stehen in den [Prüfnachweisen](../entwicklung/pruefnachweise.md);
diese Fehlerbehandlung ist kein Nachweis besserer Prognosen.

## Optionales Residualmodell

Jeder nötige Fit entsteht in einem neuen lokalen `ResidualLearner`. Erst nach
vollständig erfolgreichem Fit und erfolgreicher Prognoseberechnung übernimmt der
Koordinator den Learner und die zugehörigen Diagnosen gemeinsam. Scheitert der Fit,
bleibt die gültige Physikprognose verfügbar; ein vorheriger Learner wird dabei
nicht weiterverwendet. Der nächste Aktualisierungslauf versucht den Fit erneut.
Die Fehlerbehandlung umfasst ausschließlich das optionale Fitten: beliebige Fehler
der verpflichtenden Physikberechnung werden weitergegeben.

Der Koordinator stellt bei jeder Aktualisierung die vollständigen Trainingszeilen
mit dem aktuellen `as_of` zusammen. Der Residualfit ist
wiederverwendbar, wenn alle Zeilen einschließlich Features und Messsupport
übereinstimmen, Istwert und Zielabschluss dieselbe zeitliche Freigabe haben und der
ursprüngliche Fit-Stichtag spätestens auf dem aktuellen Berechnungsstichtag liegt.
Auch bei gleicher Zeilenzahl löst eine inhaltliche Änderung einen Fit aus.
Zusätzliche Messintervalle, die nur die Alignmentstatistik verändern, lassen
den Fit wiederverwendbar. Die Qualitäts- und Historiengates gelten weiterhin.
`training_quality.current_alignment` zeigt den aktuellen Abgleich.
`training_quality.alignment` und `rejection_details` bilden gemeinsam den
[Fit-Nachweis](ablehnungsdiagnose.md#3-snapshot-speicher-und-grenzen).

## Geschützte Historien beim Start

Der Worker liest `history_v2` und das optionale `history_delta_v1` gemeinsam.
Der nur lesende Legacy-Key kommt nur bei Abwesenheit beider Dateien infrage.
[Checkpoint, Wiederanlauf und Trainingscache](ha-performance.md). Der Ladepfad prüft die reale Datei und ihren HA-Store-Envelope,
bevor Historienzeilen verwendet werden. Ausschließlich ein beim Dateisystemcheck
tatsächlich fehlender Primary erlaubt den Legacyfallback. Ungültiges JSON oder
UTF-8, ein Verzeichnis, fehlende Leserechte, andere Lesefehler und unbekannte
Envelopes gelten nicht als fehlender Primary. Key, Haupt-/Unterversion und
Dictionary-Payload müssen passen; historisch fehlendes `minor_version` bedeutet
wie bei HA Unterversion 1 und löst keinen Schreibvorgang aus.

Vorhandene beschädigte oder unbekannte Primärdateien bleiben bytegleich erhalten.
Ihre Historie wird ausgeschlossen; weder Legacyfallback noch Primary-Saves beim
Setup, verzögerten Speichern oder Schließen werden freigegeben. Gültige aktuelle
Physik kann weiterhin berechnet werden. `history_storage_status` erklärt diesen
Zustand in der HA-Diagnose. Der Ladepfad verwendet hierfür nicht das native
`Store.async_load()`, dessen automatische Umbenennung oder Migration sonst vor
der erfolgreichen Setupgrenze stattfinden könnte.

Fehlt der Primary wirklich, bleibt das bisherige Neutralstartverhalten erhalten:
Ein gültiger passender Legacy wird unter den bisherigen Daten-/Hashgates gelesen;
ein unlesbarer oder unbekannter Legacy liefert keine Historie und bleibt selbst
unverändert. Ein neuer Primary darf in beiden Fällen erst nach erfolgreichem
Erstrefresh und Plattform-/Service-Setup gespeichert werden. Ein fehlgeschlagenes
Setup schreibt weiterhin nichts. Der unabhängige Vergleichsstore behält seine
eigenen Schutz- und Schreibfreigaben.

## Wettercache und Abruffehler

Der normale Wettercache gilt für weniger als 3600 Sekunden. Scheitert danach ein
Abruf eines Mitglieds, darf dessen unveränderter letzter Forecast weiterlaufen,
wenn sein ursprünglicher Empfangszeitpunkt nicht in der Zukunft liegt, höchstens
12 Stunden alt ist und mindestens ein unterstütztes Intervall noch in der Zukunft
endet. `OpenMeteoClient(max_stale_age=...)` erlaubt eine engere Grenze zwischen
null und 12 Stunden; sie kann die Frischegrenze des Prognosekerns nicht erweitern.
Die Begrenzung gilt auch am exakten Grenzzeitpunkt. Es werden weder neue
Wetterintervalle erzeugt noch Empfangszeiten aktualisiert. Der Prognosekern
prüft das Wetteralter zusätzlich bei seiner eigenen Ausgabezeit.

Dies ist keine pauschale Trainings- oder Benchmarkausschlusspolicy für alle
älteren, damals tatsächlich bekannten Trajektorien. Vergleichsarchiv und
Originalexport behalten deren ursprüngliche Wetterreceipts; reale degradierte
Ausgaben bleiben Teil der tatsächlich gelieferten operativen Politik. Im
kompakten Lernarchiv/-vektor fehlen dagegen eigene Wetteralters-/Cachemerkmale.
Ein älterer und ein frischerer Lauf mit denselben Zahlen können dort dieselben
Features haben. Diese fehlende Alterskonditionierung ist eine Diagnose- und
Modellierungsgrenze, kein Nachweis von Biasfreiheit oder höherer Prognosegüte.
Neue Altersmodelle oder Ausschlussregeln benötigen einen eigenen expliziten
Feature-/Validierungsvertrag; Legacyzeilen erhalten keine erfundene Provenienz.

Ein einzelnes fehlerhaftes Mitglied blockiert verfügbare Mitglieder nicht.
Wenn weder ein erfolgreicher Abruf noch ein zulässiger Cache verfügbar ist,
scheitert der Wetterlauf ausdrücklich. Der letzte Abruffehler bleibt auch bei
verwendetem Cache in `weather_errors` sichtbar. Ein erfolgreicher Folgeabruf
löscht ihn. Verwendeter alter Cache erhält `cache_state=stale_if_error` und macht
bei vollständiger verbleibender Tagesabdeckung den Qualitätssensor `degraded`.
Auch ein Fitfehler wird so sichtbar; fehlende Abdeckung bleibt `partial`.

## Begrenzte Diagnosen

`weather_diagnostics` ergänzt die bestehende Normalisierung kleiner negativer
Nachtstrahlung um Ablehnungsgründe für Strahlung, ungültige Umgebungsendpunkte,
fehlende benachbarte Endpunkte und Zeitstempel. Maximal acht Beispiele je Liste
bleiben erhalten. Fehlende Intervalle bleiben Lücken.

Je Wettermodell werden ursprünglicher Empfangszeitpunkt, Alter, Cachezustand,
Abruffehlertyp, Abdeckungsbeginn und -ende sowie die unterstützten Sekunden je
angefordertem lokalem Tag ausgegeben. Der laufende Tag beginnt für diese Prüfung
an der Aktualisierungszeit. Die Tagesgrenzen berücksichtigen auch 23- und
25-Stunden-Tage. Diese Wetterabdeckung ist keine Zusage gültiger Physik oder
einer vollständigen Anlagenprognose.

`resources` in HA-Diagnosen und Qualitätsattributen enthält monotone Laufzeiten
für Join, Fit und Prognose (Sekunden des letzten erfolgreichen Ausgabelaufs),
Fitversuche, Wiederverwendungen und Fitfehler seit Neustart, letzte Fit-Erfolgs-
und Fehlerzeitpunkte, den letzten Fehlertyp und akzeptierte eindeutige gemessene
Stunden je Wechselrichter/Ausgangsstufe. Fitzeiten sind bei Wiederverwendung null.
Eindeutige Messstunden sind keine vervielfachten Forecast-Origins und auch kein
Nachweis ausreichender Modellhistorie. Die Ressourcenattribute sind vom Recorder
für die normale Attributaufzeichnung ausgeschlossen.
