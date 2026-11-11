# R5: Abregelung zwischen Recorder-Capture und Auswertung erhalten

Stand: 10.11.2026. Lokale Prüfung des Ausgangsstands
`81c1504fd78f4ed628eadce5f52591e11dfa6103`, Befund `tooling-interfaces/AS-001`.
Der R5-Serienreview bleibt historisch `blocked_series`: neun gültig auditierte
Partitionen ohne Auditfehler sind keine fehlerfreie Serienabnahme.
Diese Korrektur ist weder eine neue externe Abnahme noch eine Quellen-, Lern-,
Produktions- oder Prognosegütefreigabe.

## Vertrag und Triage

Geprüft wurden `scripts/capture_actuals.py`, `scripts/evaluate.py`,
`core/evaluation.py`, `core/actual_quality.py` und `scripts/actual_quality_io.py`
gegen [Aufnahmevertrag](benchmark-aufnahme.md),
[Qualitätsadapter](../archiv/istwert-qualitaetsadapter.md),
[Messgültigkeit](../technik/measurement-validity.md),
[Messdatenvertrag](../technik/measurement-learning.md) und
[vollständige geplante Origins](validierung.md#3-vorläufige-annahmekriterien).
`core/` bezeichnet `custom_components/adaptive_solar/core/`.

- Der Originalqualitätsadapter verlangt die getrennten, tatsächlich verfügbaren
  Facetten `configuration`, `meter` und `curtailment`, passende Quelle,
  Generation, Entity, Producer und Konfiguration sowie vollständige originale
  Stundenabdeckung. Er erzeugt keine Abregelungsstunden aus fehlenden nativen
  Positivintervallen. Dieser Vertrag wird nicht erweitert: Aus fehlender
  Freigabe entsteht keine belegte Abregelung.
- Der Recorder-Capture unterstützt daneben ausdrücklich extern geprüfte
  Qualitätsmasken mit `curtailed: true`. Allein ein solches Flag genügt nicht:
  Rohmetadaten, Werte, Vorläufer, vollständige Stundenabdeckung, Reset- und
  Qualitätsstatus müssen unabhängig bestehen. Die Maske ist eine extern zu
  belegende Behauptung; die Software zertifiziert deren Quelle nicht.
- `normalize_capture` bewahrt abgeregelte Stunden unter
  `normalization.excluded`, nicht als positive Messenergie. Der alte Importer
  übernahm ausschließlich `normalization.records`. Der Evaluator sah daher
  `missing_actual`, obwohl sein bestehender Vertrag explizite Abregelung aus
  dem Intervallnenner nimmt. Der Befund ist bestätigt, nicht nur hypothetisch.
- Direkte `ActualRecord`-Eingaben unterstützen bereits `curtailed: true` und
  `power_w: null`. Nur tatsächlich verfügbare Beobachtungen wirken:
  `end <= observed_at <= as_of`. Direkte Eingaben tragen die Verantwortung für
  die eigene Qualitätsprovenienz; die API qualifiziert keine physische Quelle.
  Sie dürfen nicht mit nichtleeren Inline-Istwerten zusätzlich zu
  `--actual-captures` verwendet werden. Der bestehende Evaluator nimmt jede
  verfügbare Abregelungsüberschneidung als Sperre des gesamten Zielfensters;
  der Capture-Importer erzeugt neue Marker nur für vollständig belegte Stunden.

## Begrenzte Korrektur

Die gespeicherte Normalisierung und ihre Rohdaten bleiben unverändert lesbar.
Nach exakter erneuter Prüfung des Captures übernimmt
`actual_records_from_captures` zusätzlich nur Stunden mit genau
`reasons: ["curtailed"]`. Der exportierte Record hat dieselben vollständigen
UTC-Grenzen und denselben Scope, `curtailed: true`, `power_w: null` und
`observed_at = max(retrieved_at, quality.provenance.validated_at)`.
`normalized_at` wird nicht als künstlich neuer Empfang verwendet.

Es gibt keine Wh-/kWh-Freigabe, Nullersatzenergie, Aufteilung oder positive
Freigabe des nicht abgeregelten Stundenrests. Intern bleibt der echte Rohwert
allein für Revisionsvergleiche verfügbar, damit zwei verschiedene Recorderwerte
nicht wegen gleicher Nullmarker als Duplikate erscheinen. Der ausgehende Record
enthält diese Leistung ausdrücklich nicht.

Auch historische Captures im bestehenden `excluded`-Format verwenden diese
Leseregel, ohne Umschreiben oder neue Empfangszeit. Die Endlichkeitsprüfung der
Rohsumme läuft nun auch vor einem reinen Abregelungsausschluss. Ein alter
Capture mit überlaufender Rohsumme und dadurch unvollständigen gespeicherten
Ausschlussgründen besteht die exakte Integritätsprüfung nicht; solche ungültigen
Ableitungen sind keine kompatiblen gültigen Messnachweise.

Fehlende oder unbestätigte Abdeckung, unbekannte Abregelung, Reset,
Statistiklücken, ungültige Metadaten, fehlende Vorläufer und unfertige Stunden
bleiben fehlende Istwerte, nicht aus dem Nenner entfernte Abregelungsbelege.
Widersprechende/überlappende Masken, doppelte Recorderstunden und geänderte
Quellrevisionen bleiben gesperrt. Spätere negative Evidenz wird nicht entfernt,
auch nicht aus unqualifizierten Rohcaptures mit explizitem ungültigem/geändertem
Vorläufer. Ein neutraler Marker ersetzt kein positives Energielabel und löst
keinen bestehenden Qualitätskonflikt: Spätere Invalidierungen verlangen weiter
Klärung beziehungsweise eine tatsächlich neuere vollständige positive Revision.
Reine passende Abregelungsevidenz invalidiert dagegen nicht ihren eigenen
neutralen Marker. Alle anderen Qualitätsgründe bleiben auch für ihn wirksam.

## Synthetischer CLI-Gegenbeweis

Der vor den Ergebnissen festgelegte synthetische Plan enthält 32 vollständige
UTC-Tage ab 01.06.2026, je einen Vortagsorigin um 18 Uhr, dieselbe Ausgangsgrenze
`roof` und drei vollständig archivierte Quellen. An den ersten beiden Tagen
sind je 20 Stunden ausschließlich als abgeregelt belegt. Die übrigen 728
Stunden haben vollständige qualifizierte Recorderwerte und Prognosen.

| Lesepfad | Gepaarte/eligible Intervalle | Ausschluss | Abdeckung | Vollständige Energietage | `comparison_eligible` |
| --- | --- | --- | --- | --- | --- |
| Ursprünglicher Capture-Importer | 728/768 | 40 `missing_actual` | 94,7917 % | 30 | `false` |
| Explizite manuelle neutrale Records | 728/728 | 40 `curtailed` | 100 % | 30 | `true` |
| Korrigierter Capture-Importer | 728/728 | 40 `curtailed` | 100 % | 30 | `true` |

Die vollständigen CLI-Berichte des korrigierten und manuellen Pfads sind gleich.
Alle 32 geplanten Tagesorigins bleiben in `expected_pairs`; die beiden
abgeregelten Tage liefern keine vollständigen Energietotale. Die Korrektur
verändert den Intervallnenner, nicht den Vollständigkeitsvertrag der
Tages-/Originprüfung. Ohne Bootstrap bleibt
`statistical_acceptance: not_evaluated`; die synthetische Vergleichsbereitschaft
ist kein empirischer Überlegenheitsnachweis.

Der Test verwendet den tatsächlichen `capture_actuals.main`-CLI-Einstieg mit
ersetztem synthetischem Transport und startet `scripts/evaluate.py` als echten
Unterprozess. Es findet kein HA-/SSH-/Netzabruf statt. Der Originalgegenbeweis
wurde vor der Korrektur mit den damaligen Quellen ausgeführt und scheiterte
gezielt am Vergleich des Captureberichts mit dem manuellen Bericht.

## Regressionen und lokale Belege

`tests/test_mtg_r5_capture_regressions.py` prüft zusätzlich beide
Verfügbarkeitsachsen, das historische Ausschlussformat, manuelle
`ActualRecord`-Semantik, Defekte neben Abregelung, manipulierte Ableitungen,
Duplikate, überlappende Masken, Rohwertkonflikte, spätere negative Qualität,
unqualifizierte Vorläufergegenbeweise und beide DST-Tage mit 23/25 echten
UTC-Stunden. Vorhandene Qualitäts-, Vorläufer-, Quellen- und Evaluatortests
bleiben Teil des angrenzenden Vertragslaufs.
Der erste gezielte Lauf bestand mit **276 bestandenen Tests ohne
Überspringen**; Ruff besteht für beide neuen/geänderten Pythondateien.
Weitere **128 Tests** für Beobachtungsarchiv, kontinuierliche Qualität und
Qualitätsaudit bestehen. Ein zusätzlich versuchter Gesamtlauf der
Satelliten-Nowcasttests wurde nicht vollständig abgeschlossen: Zeitgrenzen von
120 beziehungsweise 240 Sekunden wurden überschritten. Im kombinierten
Erstfehlerlauf scheiterte außerdem der synthetische CLI-Snapshotfall `stable`
mit einem abgefangenen `ValueError`; derselbe Fall bestand anschließend im
frischen isolierten Prozess. Der unabhängige Nachreview reproduzierte den
isolierten Fehler erneut; sein separater Diagnose-Trace bestand. Der Fehler
ist deshalb **nicht einmalig oder erledigt**, und seine Ursache bleibt unbelegt.
Die negativen/unvollständigen Läufe bleiben als solche in den lokalen Belegen;
es wird keine vollständige grüne Satellitenprüfung behauptet.

Aus der Repositorywurzel mit gemäß Entwicklungsanleitung eingerichteter Venv:

```bash
.venv/bin/python -m pytest -q \
  tests/test_mtg_r5_capture_regressions.py tests/test_capture_actuals.py \
  tests/test_actual_quality_revisions.py tests/test_actual_predecessor_revisions.py \
  tests/test_evaluation.py tests/test_evaluate_actual_sources.py \
  tests/test_actual_quality.py tests/test_qualify_actuals.py
```

Eigene lokale Belege liegen unter `artifacts/mtg-r5-istwertpruefung/`:
`original-source-bindings.json`, `original-cli.xml`,
`repro-original/` mit unveränderten synthetischen CLI-Eingaben und drei
Originalberichten sowie die Nachprüfung und ihre Quell-/Artefaktbindung.
Diese ignorierten Arbeitsartefakte enthalten keine privaten Anlagendaten und
sind keine Voraussetzung zum Verständnis oder Wiederholen des öffentlichen
Tests. Keine Änderung an Replay-, Support-, Physik-, Coordinator-, Relay- oder
Runtime-Tracecode; keine produktiven Eingriffe, externen Aufrufe oder Commits.

## R2: Rohrevisionen vor jeder Statuspräferenz prüfen

Dieser Abschnitt beschreibt ausdrücklich den damaligen R2-Prüfstand mit
bereits qualifizierten Records. Seine Originalbefunde, Zähler und Bindungen
bleiben historisch. Der spätere Abschnitt **Zielrohrevisionen ab Rohreceipt**
korrigiert die damals noch engere Konfliktverfügbarkeit; die damalige
Qualitätswartezeit gilt weiterhin für Labels, nicht für rohe Gegenrevisionen.

Der unabhängige Nachreview bestätigte **CAP-R5-REV-001 (P2)** im ersten Fix:
Der Wechsel zwischen neutralem Abregelungsmarker und positivem Istwert verließ
die Auswahl vor dem Rohwertvergleich. Bei drei Captures mit Rohenergien
`1 kWh abgeregelt`, `2 kWh abgeregelt`, `2 kWh positiv` wurden vier
Permutationen akzeptiert und nur zwei gesperrt. Die wirkliche Evaluator-CLI
publizierte dadurch sogar 768/768 Paare und `comparison_eligible: true` trotz
unaufgelöster Recorderrevision. Das war ein Fehler dieses Fixes, keine erlaubte
Qualitätsrehabilitation. Die behauptete geschlossene Fehlerfamilie war nicht belegt.

Der unveränderte unabhängige Prüfbeleg liegt unter
`artifacts/review-r5-capture-independent/receipt.json`, SHA256
`28ed36172d00730a9b4d0d61aa0fb506a3454fbcb7828052bda12863adc62467`.
Sein 35-Dateien-Scope war während der dortigen Prüfungen stabil, Scopehash
`d83ec683762a317ad196721c7942f5526cdd136fc2e50641941470a3baed9ce3`.
Der Autor reproduzierte vor R2 genau dieselben neun fehlgeschlagenen und
39 bestandenen unabhängigen Proben. Originale negative Berichte und Captures
bleiben unverändert; neue Läufe ersetzen sie nicht.

R2 ergänzt einen **separaten Rohwertsatz je Scope und vollständigem
UTC-Zielintervall**, unabhängig von der ausgewählten Qualitäts-/Abregelungszeile.
Er wird erst nach dem vorhandenen `observed_at`-/As-of-Filter aus vollständig
qualifizierten positiven Records und neutralen Markern gefüllt. Jeder von einem
bereits enthaltenen Wert abweichende echte Recorderwert sperrt das Archiv
unmittelbar mit `Conflicting actual revisions require explicit archive selection`,
bevor eine Statuspräferenz ihn ignorieren oder ersetzen könnte. Keine Sortierung
behauptet eine universell neuere Revision, und eine neue Qualitätsprüfung darf
keine geänderte Rohenergie still auswählen. Verschiedene Scopes oder Stunden
sind dagegen keine konkurrierenden Rohrevisionen.

Identische echte Energiewerte, einschließlich gemessener Nullenergie, bleiben
idempotent. Eine neuere vollständige positive Qualitätsrevision darf dieselben
**unveränderten** Werte weiter freigeben. Der interne Rohmittelwert des neutralen
Markers bleibt für Konfliktprüfungen erhalten, ausgehend bleibt seine Leistung
`null`. Späterer Rohdatenempfang oder eine spätere Qualitätsverfügbarkeit
erzeugt vor `max(retrieved_at, validated_at)` keinen vorgezogenen Konflikt.
Bestehende Qualitätszeitachsen, negative Masken, fehlende/ungültige Rohrevisionen,
Vorläufergegenbeweise und das Verbot gemischter Inline-/Capture-Istwerte wurden
nicht gelockert. Es gibt kein neues Lern-, Volltag- oder 30-Tage-Startgate.

Die neuen öffentlichen Regressionen prüfen alle sechs Dreierpermutationen in
beiden Statusrichtungen und beiden Scopes, identische Werte mit Null-/positiver
Energie, beide späten Verfügbarkeitsachsen und getrennte Scope-/Stundenschlüssel.
Der echte CLI-Prozess muss alle sechs Permutationen des widersprüchlichen
32-Tage-Archivs **vor Veröffentlichung** ablehnen: Ein neuer Bericht entsteht
nicht, ein vorhandener unabhängiger Bericht bleibt bytegleich, ebenso sämtliche
Eingaben. Der Autorennachlauf umfasst die erweiterte Zielgruppe, alle 128
angrenzenden Prüfungen und die unveränderten 48 unabhängigen Proben. Ergebnisse,
Kommandos und aktuelle Quell-/Originalbindungen liegen ausschließlich unter
`artifacts/mtg-r5-istwertpruefung/r2/`; das ist noch kein neuer unabhängiger CLEAR.
Der zusammenhängende Autorennachlauf bestand mit **509 Tests ohne
Failure/Error/Skip**: 333 Ziel-/Vertragstests (davon 87 eigene Regressionen),
128 angrenzende Tests und 48 unveränderte unabhängige Proben. Der gebundene
35-Dateien-Scope blieb während dieses Laufs hashstabil. Diese nachträglich
ergänzte Ergebniszeile ist separat im finalen Dokumentationshash gebunden.

Zur offenen Satellitenprüfung wurden in R2 nur die Originale des Nachreviews
gelesen, kein weiterer Satellitenlauf und keine Timeout-/Modelländerung veranlasst.
`satellite-stable.log` belegt den erneut abgefangenen `ValueError`; der erfolgreiche
CLI-first-Trace enthält laut `satellite-trace-events.json` **keine** ValueError-
Ereignisse während `main`. Daraus ist insbesondere kein Softwarepin-/Quellhash-
Konflikt wegen paralleler öffentlicher Änderungen nachweisbar. Die Ursache bleibt
offen, ebenso der unabhängige volle Satellitenlauf nach 300 Sekunden ohne
Abschluss-XML. Ein späterer vollständiger Lauf auf einem stabilen Commit ist
Aufgabe der getrennten Parentvalidierung und wird hier nicht vorweggenommen.

Der anschließende unabhängige Capture-R2-Familienreview schloss
`CAP-R5-REV-001`: 595 unterschiedliche Testfälle bestanden ohne Fehler oder
Skips, einschließlich der ursprünglichen Gegenfälle und zusätzlicher
Reihenfolge-/Verfügbarkeitsprüfungen. Wiederholte Originalkontrollen sind darin
nicht als neue unterschiedliche Tests gezählt. Das ist ein begrenztes
Sourcefamilien-CLEAR, keine externe Gesamtabnahme oder Quellenqualifikation.

Ein danach gesondert ausgeführter vollständiger Parent-Satellitentestlauf
bestand mit 180 Fällen ohne Fehler/Skips einschließlich der auffälligen
Stable-CLI-Fälle. Die Pythonquellen waren während dieses Laufs hashstabil.
Der neue Targeted-Beleg erklärt weder die Ursache der früheren Fehler noch
ersetzt er deren Originale oder den abschließenden integrierten Commit-Lauf.

Beim integrierten Prüflauf auf `5206ce5` bestanden alle 4212 Haupttests;
die separate native Projektion stoppte dagegen mit drei Fixturefehlern am
veralteten aktuellen Capture-Dateipin. `CURRENT_CONTRACT` bindet deshalb jetzt
ausdrücklich die korrigierten Capturebytes. `COMPACT_CONTRACT`, dessen alter
Verbraucherexport, der Rustkern, die Factory-Allowlist und sämtliche
Differenzial-/Projektionassertions bleiben unverändert. Ein neuer Quellenpin
allein beweist keine Parität: Der native Lauf muss danach tatsächlich beide
Verträge und ihre Ergebnisvergleiche ausführen. Der ursprüngliche gestoppte
Lauf bleibt ein negativer Originalbeleg und wird nicht überschrieben.

## Zielrohrevisionen ab Rohreceipt

Die Familienkorrektur vom 11.11.2026 erweitert den damaligen R2-Satz bereits
qualifizierter Records um vollständige, metadatengültige rohe Zielstunden.
Sobald ein widersprechender Rohwert tatsächlich empfangen wurde, verlangt ein
sonst exponiertes positives Label oder neutraler Abregelungsmarker eine
explizite Archivselektion. Die Gegenrevision wartet nicht auf eine fehlende
oder nachzeitige positive Qualitätsmaske. Vor dem echten Rohreceipt bleibt
sie für historische `as_of`-Cutoffs unsichtbar. Ein rein rohes Archiv erzeugt
weiterhin keine Labels; auch die explizit gewählte neue Revision bleibt bis
`max(retrieved_at, validated_at)` ohne freigegebene Energie oder Marker.

Die aktualisierte R5-Regression
`test_changed_raw_conflicts_at_receipt_while_positive_label_waits_for_both_axes`
prüft beide Eingabereihenfolgen, beide Statusrichtungen und beide späten
Verfügbarkeitsachsen getrennt: alter Wert vor Rohreceipt, Konflikt ab Rohreceipt,
neue Einzelrevision ohne Label vor ihrer tatsächlichen Qualitätsverfügbarkeit
und korrektes Label beziehungsweise neutraler Marker danach. Eingabecaptures
bleiben unverändert. Die übrigen R5-Fälle für gleiche Rohwerte, Scope-/Stundentrennung,
Qualitätskonflikte, Vorläufer, DST und unveröffentlichte CLI-Konfliktberichte
behalten ihren Vertrag. Die ergänzende vollständige Rohstundenfamilie steht in
`tests/test_actual_raw_revisions.py`; maßgeblich ist der aktuelle
[Recorder-Revisionsvertrag](benchmark-aufnahme.md).

Die ursprünglichen blockierten Reviews, fehlgeschlagenen Gesamtläufe und
historischen R2-Nachweise werden dadurch weder ersetzt noch nachträglich als
vollständig bezeichnet. Der Testabgleich erweitert keine Qualitätsfreigabe,
verändert kein Gate und ist keine produktive Abnahme.
