# R6: Kalibrierradius an das veröffentlichte Modell binden

Stand: 11.11.2026, isolierte Entwicklungsbasis
`63051b91383895180b84c978858fceda0b5e88c3`, lokaler Build 0.2.25.
Nur `learning-interfaces / AS-003` der R6-Teilreviewserie wird hier behandelt.
Dieser Bericht hält den isolierten Autorenprüfstand vor der Integration fest,
nicht eine produktive Freigabe oder neue externe Serienabnahme. Der spätere
[R6-Gesamtabgleich](mtg-review-korrekturen.md#10-r6-zwei-codekorrekturen-drei-gegenbeweise-und-eine-transportgrenze)
trennt die unabhängige Nachprüfung und Zusammenführung von der Gesamtabnahme;
andere R6-Befunde sind nicht durch diesen Einzelbericht abgenommen.

## Bestätigter Fehler und eingegrenzte Behauptung

Der Aktivierungsreplay berechnet je Validierungsissue ein Modell aus den damals
verfügbaren Trainingslabels. Das ist beabsichtigt und bleibt unverändert. Der
veröffentlichte Punktforecast verwendet hingegen das ausschließlich auf dem
abschließenden Trainingsblock gefittete Vollmodell, ohne Validierungs- oder
Kalibrierlabels nachzufitten.

Vor der Korrektur benutzte der Kalibrierradius ebenfalls den kausalen Replay.
Er konnte damit Fehler früherer Teilmodelle beschreiben, während `predict`
die Grenzen um ein anderes, abschließendes Modell zentrierte. Mit verspäteten
Trainingslabels reproduzieren echte sklearn-Fits einen Radius von **0 W** bei
einem Ausgabemodellfehler von **66,64 W** auf denselben Kalibriertargets.

Die Zuordnung nur zu Vorläufen ab etwa 24 Stunden ist nicht allgemeingültig:
Verspätete Labels betreffen auch 0–6 Stunden; bei rechtzeitigen Labels und
ausreichend großem chronologischem Abstand kann selbst ein 156-Stunden-Lead
vollständig vom finalen Modell gestützt sein. Es folgt weder eine pauschale
Langvorlaufsperre noch ein nachgewiesener Zukunftslabelgebrauch im aktuellen Fit.

## Kleinstmögliche konservative Änderung

- Trainingspopulation, Aktivierungs-MAE, Tagesgewinnquote und unterstützter
  Leadbereich bleiben unverändert. Insbesondere bleibt der ablehnende
  Acht-Tage-Kausaltest erhalten.
- Die deterministisch erste archivierte Origin je Kalibriertarget und Bin wird
  **vor** dem neuen Schnitt gewählt wie bisher. Ein späterer geeigneter Origin
  darf den ersten ungeeigneten nicht ersetzen.
- Der gewählte Issue muss mindestens `max_train_observed` des bisherigen
  gesamten Regime-Trainingsblocks erreichen. Gleichheit ist erlaubt. Der Cut
  umfasst alle Lead-Bins und konservativ auch die durch den abschließenden
  Schattenphasenfilter ausgeschlossenen Trainingszeilen.
- Kausale und finale Schattenstützung bleiben zusätzlich erforderlich. Auf den
  zugelassenen Originalfeatures berechnet dasselbe finale Trainingsmodell die
  Fehler nach genau den bisherigen Null-/Ausgangskappenclips.
- Eindeutige gemessene Dauer, Dauergewichte, mindestens 30 Kalibrierstunden und
  die unveränderten Mindesttage gelten **nach** diesem Schnitt. Bei zu wenig
  Kalibrierstützung bleibt das aktive Punktmodell verfügbar, ohne Radius und
  mit `residual_no_uncertainty`. Keine Labels werden ergänzt oder nachgefittet.

Ziele nach dem Trainingsblock zu verlangen reicht nicht: Ihre Forecastissues
können früher liegen, oder Trainingslabels können später empfangen worden sein.
Der neue Schnitt prüft deshalb tatsächliche Labelverfügbarkeit, ohne Issues
zurückzudatieren oder den Aktivierungsreplay zu lockern.

## Verhaltensbelege

`tests/test_mtg_r6_calibration_regressions.py` benutzt echte deterministische
`GradientBoostingRegressor`-Fits statt einer Ersatzmodellattrappe. Konstante
synthetische Merkmale und zeitlich getrennte Istleistungsphasen isolieren die
Modellidentität; sie behaupten kein realistisches Wetter oder physisch
qualifizierte Messquelle.

Die 36 Regressionen umfassen:

- verspätete Trainingslabels in beiden Regimen und allen fünf Lead-Bins;
- rechtzeitigen 156-h-Vorlauf mit 28 und 50 Historientagen: im ersten Fall bleiben
  48 Stunden/vier Tage, im zweiten 120 Stunden/zehn Tage für den finalen Fit;
- ein unabhängig berechnetes dauergewichtetes Fehlerquantil der tatsächlich
  ausgegebenen Vorhersage, inklusive Null-/Capclips und halbstündiger Messdauer;
- exakte Empfangsgleichheit und eine Mikrosekunde spätere Labelverfügbarkeit;
- konservativen Schnitt über andere Lead-Bins und ausgeschlossene Trainingsphasen;
- unveränderte erste Originwahl, Duplikatentdoppelung, Stunden- und Tagesminimum;
- unveränderte Punktprognose und Validierungskennzahlen bei geänderten
  Kalibrierlabels sowie weiterhin gesperrte inkompatible Schattenbaselines;
- echte Originalexport-Chunks, Rekonstruktion der gebundenen Fitinputs und
  numerisch exakten Replay eines Physik-/Residualforecasts, mit vorhandenem und
  wegen verspäteter Labels unverfügbarem Radius.

Die endgültige neue Testsuite ergibt am unveränderten Ausgangsmodul
**22 fehlgeschlagene und 14 bestandene Fälle, keine Skips**. Am korrigierten
Modul bestehen alle **36 Fälle ohne Skips**. Der Originalgegenlauf ersetzt
ausschließlich temporär die Datei im isolierten Worktree durch die exakten
Git-Basisbytes und stellt die Korrektur anschließend wieder her.

Der bestehende Fokus aus Lernen, Regimen, Support, nativer HA-Persistenz,
Archiv-Replay, Supportauswertung und nativer R4-Aufruferkette besteht unverändert
mit **235 Tests ohne Skips**. Darin bleiben die bisherigen Teilstundenoffset-/
DST-, Kausal-, Quellen- und Wiederaufbauprüfungen erhalten. Der abschließende
gemeinsame Fokuslauf umfasst **414 bestandene Tests, keine Skips**, einschließlich
der 36 neuen Fälle sowie zusätzlicher Engine-, GHI-/Nowcast- und
Replay-Rundungsregressionen. Quellhashes stehen im lokalen Autorreceipt.
Alte Testerwartungen mussten nicht geändert werden.

## Speicher, Dokumentationsabgleich und Grenzen

Die Korrektur ändert weder physische Historienbindung noch gespeicherte
Originalfeatures. Der Coordinator persistiert keine ausführbaren Modellbäume
oder separat nachgefitten Radien; Originalexporte binden Fitcutoff und Samples.
Ein Replay mit korrigierten Producerbytes kann deshalb andere Grenzen als ein
alter Producer berechnen. Die ursprüngliche Ausgabe und Softwareprovenienz
bleiben erhalten; numerische Übereinstimmung allein zertifiziert kein altes
Archiv neu.

Der [Implementierungsvertrag](../technik/implementation-contract.md#lernen-und-archiv)
trennt jetzt Aktivierungsreplay und finale Kalibrierung ausdrücklich.
Die [R3-Lernzeitprüfung](mtg-lernzeit-pruefung.md) bleibt historisch erhalten und
verweist auf diese Ergänzung. Die Abgrenzungen in
[Trainingsabdeckung](../technik/learning-support-guard.md#kandidat-und-zeitliche-trennung)
und [Schattenvertrag](../technik/adaptive-solar-verschattung.md#44-speicherung-und-lernbaseline)
bleiben gültig: Radius ist kein Korrekturlimit; Lead-/Schattenstützung, Fallbacks
und Regimetrennung werden nicht gelockert. Der Support-Guard erbt den korrigierten
Radius. Der Enginevertrag entzieht angewandten GHI- und tatsächlich verändernden
Leistungs-Nowcasts weiterhin nicht belegte Grenzen.

Empirische Kalibriergrenzen sind weiterhin weder garantierte zukünftige Deckung
noch zertifizierte P10/P90. Tests, Ruff und Quellhashes belegen lokale Mechanismen,
keine Prognoseüberlegenheit, Quellenqualifikation oder Produktionsstabilität.
Die native Prüfumgebung verwendet Python 3.14.4, Core 2026.10.4,
HA-Testplugin 0.13.375, sklearn 1.9.1, NumPy 2.3.2 und pvlib 0.16.1.
Es gab keine produktiven HA-/Hoständerungen, Netz-/SSH-Zugriffe oder externen
Reviews. Vor Integration ist eine unabhängige Prüfung durch den Parent nötig.
