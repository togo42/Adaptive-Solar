# Implementierungsvertrag für Adaptive Solar

Stand: 10.11.2026; Quellvertrag des lokalen Builds **0.2.25**, noch kein Marketplace-Release oder Aktivierungsnachweis. **MTG und der native Ganzstück-Teilsupport sind nicht in 0.2.24 enthalten.** Der veröffentlichte und installierte Stand 0.2.24 samt begrenztem Quellen-/Exportnachlauf bleibt in den [Releasehinweisen](../releases/release-0.2.24.md) dokumentiert; dessen vollständige Gesamtabnahme ist offen. Der optionale [Originaldatenexport](../archiv/archive-storage-contract.md) erweitert den Stand 0.2.15. Die aktuelle Implementierung ergänzt [Messkontinuität](measurement-learning.md), [Bias-Shadow](early-bias-shadow.md), [Physik-/Schattenoptionen](physics-learning-options.md), [Fehlerbehandlung/Ressourcen](forecast-resilience.md) und [Vergleichsarchive](model-comparison-archive.md). Anwenderfelder und Abläufe: [Bedienung](../anwendung/bedienung.md). Verhaltenstests: `tests/`; Prognosegüte bleibt gesondert nachzuweisen.

Die unten markierte [Schattenfenster-Diagnose](schattenfenster-diagnose.md) beschreibt
den veröffentlichten und installierten Vertrag für [0.2.24](../releases/release-0.2.24.md):
**Installation bestätigt, begrenzter Vierquellen-/Exportnachlauf erfolgreich;
keine vollständige Gesamtabnahme.**
ML-Runtimeanforderungen und Dependency-Release-URL aus 0.2.23 bleiben unverändert.

**Nur lokaler Build 0.2.25, nicht Release 0.2.24:** [MTG-Schattenlernen](mtg-schattenlernen.md)
ergänzt einen getrennten AC-/DC-Aufnahmepfad je ausgewählter Ausgangsstufe mit eingefrorener
Korrektur für Clearness und P0/P1, eigener OUTPUT-RAW-/MTG-Persistenz und drei
pro Ausgabe eingefrorenen Kontrollarmen. Physische `SiteConfig`-Fingerprints und
ursprüngliche RAW-Historie bleiben unverändert; der zusätzliche feste Store heißt
`mtg_shade_v1`. Bei aktiver Option wird ausschließlich die gewählte AC- oder DC-Stufe mit
ihrem MTG-Profil, lokalem GHI-Nowcast, aber ohne übertragene Residual-/Power-
Nowcastmodelle veröffentlicht. Abschalten stellt den ursprünglichen Pfad wieder
her. `output_type`, `measurement_boundary` und die vorhandene Stufenphysik bleiben
bindend: AC behält Wechselrichter-Wirkungsgrad und AC-Kappe, DC seine eigenen
Ausgangsverluste und DC-Kappe. Die Ausgangsleistung muss denselben Messpunkt wie
der Energiezähler betreffen; gemeinsam gemessene Strings teilen ein Profil.
Mehrere Einträge lassen sich jeweils separat aktivieren. Langfristige
Tabellenfreigabe und aktuelle Satellitenfrische bleiben getrennt.
Der neue [Nowcast-Shadow](../archiv/satelliten-nowcast-shadow.md) ist nicht live
verdrahtet. Kurze Messunterbrechungen erhalten im Join/Fit getrennte gültige
Ganzstücke nach dem [aktuellen Supportnachtrag](measurement-learning.md).
Die ausdrücklich als 0.2.24 gekennzeichneten Nachweise bleiben historische
Versionsaussagen, keine Nachweise für die neuen Quellfunktionen.

Die [Ablehnungsdiagnose](ablehnungsdiagnose.md) erweitert diesen
Stand um `training_quality.rejection_details` (Schema 1). Join-Ziele stammen aus
den bestehenden Outcomes; Learner-Codes aus den tatsächlichen Prüfstellen.
Je Gruppe höchstens 50 eindeutige Einträge, vollständige unveränderte Rohzähler,
Originalzeiten/Regime und zusammengeführte Gründe. Der bereits gezählte spätere
Schattenfilter erscheint als `incompatible_shade_baseline`; andere spätere Filter
und Validierungsgates erzeugen keine Fake-Zeilen. `alignment` und Detailgruppen
bilden einen gemeinsamen Snapshot des letzten Fitversuchs. Bei Wiederverwendung
bleibt er an dessen Cutoff gebunden. `training_quality.current_alignment` enthält
die Join-Statistik und den Cutoff der aktuellen Aktualisierung. Ein neues
abgeschlossenes Ziel kann diese Statistik auch ohne neue Fit-Zeile verändern.
Ohne optionalen Originaldatenexport keine Detailpersistenz oder neuen Recorderreihen; bestehende Redaktion bleibt. Bei aktiviertem Export gehört der tatsächliche Fit-Snapshot zum getrennten privaten Replayzustand.

## Ziel und Aufteilung

Native Custom-Integration `adaptive_solar` unter `custom_components/adaptive_solar/`; `core/` bleibt HA-unabhängig. HA-Imports erst in Setup-Funktionen des obersten `__init__.py` erlauben Offline-Werkzeuge. Modellkern Python ab 3.13, geprüfte HA-Ziele 2026.10.2/.3/.4 mit Python 3.14; pvlib/scikit-learn sind explizite Abhängigkeiten. Kein Helios-Quellcode.

Ab 0.2.23 liegt der genaue ML-Pin in `runtime_requirements.json`, während das
Manifest pvlib deklariert. Vor Wetter-/Coordinator-
und Storeaufbau prüft `_runtime.py` im Executor die exakte vorhandene Version und
den nativen Learnerimport. Nur eine fehlende Bibliothek wird durch HAs eigenen
Requirementsmanager nachgeliefert, auf qualifiziertem Musl aus dem hashgebundenen
PEP-517-Lieferbundle. Eine gesunde vorhandene Installation braucht dafür keinen
Netzwerkzugriff. Falsche/beschädigte Bibliotheken, unbekannte Liefer-ABIs und
unterbrochene Installationen werden nicht im laufenden Prozess repariert.
Plattform-, Lizenz- und Prüfumfang: [ML-Liefervertrag](ml-runtime-bundle.md).

Ziel: **verfügbares PV-Potenzial ohne betriebliche Abregelung** an `ac_inverter_output` oder `dc_charge_controller_output`. Alle Sensoren tragen `forecast_scope=available_pv_potential_without_operational_curtailment`; keine Prognose künftiger Reglerbefehle. `baseline_w`, `power_w`, `actual_w` teilen dieselbe W-Messgrenze, der Produktionszähler liefert deren kumulative Energie statt Netzbilanz/Batterieentladung. Ladereglerlimits sind keine AC-Limits. Aktive/unbekannte Abregelung wird ausgewiesen und sperrt Power-Nowcast, keine echte Sonnenmessung.

Hardwareunabhängigkeit ist eine Produktanforderung: keine Pflichtfelder für Hersteller, Modell, Batterie-SoC oder feste Exportgrenze. Gerätespezifische Protokolle können außerhalb des Modellkerns auf generische HA-Leistungs-, Energie- und Abregelungssignale abgebildet werden. Ohne gebundenes Abregelungssignal wird ungedrosselter Betrieb angenommen; eine entsprechende Betreiberangabe ersetzt keine Messquellenprüfung. Bei DC kann begrenzte Energieaufnahme oder Exportkapazität betriebliche Abregelung verursachen, ein voller Akku allein belegt sie nicht. Die normale deklarierte Ausgangsbegrenzung gehört zur Physik, nicht automatisch zum Abregelungsfilter. Keine allgemeine Hardwarevalidierung oder Simulation der Batterie-/Exportsteuerung behauptet.

## Gemeinsame Datenverträge

`core/models.py`: validierte Dataclasses, timezone-aware Zeitwerte nach UTC normalisiert; SI-Einheiten mit Leistung W, Anlagenleistung kWp, Energie kWh und Azimut 0=N/90=O/180=S/270=W.

Konstruktoren und JSON-Felder: [models.py](../../custom_components/adaptive_solar/core/models.py). Verbindliche Besonderheiten:

- `HorizonPoint`: `beam_transmission=0.0`, zirkulär interpoliert nur Direktlicht. `StringConfig`: `loss_fraction=0.14`, `temperature_coefficient=-0.004`, `horizon=()`; mehrere Strings teilen eine Stufe.
- `InverterConfig`: alte Positionsargumente bleiben; `output_type="ac"`, `max_output_kw=None`, `dc_loss_fraction=0.0`. Am Ende optional `measurement_valid_entity_id=None`; ungesetzt fehlt das Feld im JSON. Ein gesetzter Binary-Sensor muss `on` sein und darf an derselben Stufe nicht der Abregelungssensor sein. Kanonisch `max_output_kw`/`output_cap_w`, Provenienz `measurement_boundary`/`MEASUREMENT_BOUNDARIES`. AC: `max_ac_kw`-Alias, Effizienz0,96, keine widersprüchlichen Grenzen. DC verlangt `output_type="dc"`/`max_output_kw`, lehnt AC-Alias/-`efficiency` ab.
- `SiteConfig.from_dict/to_dict`: `best_match`, sieben Tage, optionale Sensoren `None`, auch altes GHI-JSON. `MAX_FORECAST_DAYS=7`: ganzzahlig 1–7 einschließlich des heutigen lokalen Tages (maximal Resttag plus sechs Folgetage) in Konstruktor/JSON/UI/maximalen Tagesentitäten; Provider-Quelltage erweitern nicht den Horizont.
- `Observation`: je Signal echte Berichtzeit; GHI kompatibel am Ende. `TrainingSample.features: dict[str,float]`: ausschließlich ausgabezeitlich Bekanntes, `actual_w` echtes Intervallmittel.
- `WeatherForecast.issued_at`: tatsächlicher Empfang, Cache behält ihn; keine erfundene NWP-Vintage. `ForecastResult.issued_at`: Entscheidungszeit. Alle Leads bis Zielmittelpunkt (`midpoint_lead_hours`).
- `ForecastPoint`: frühestens bei Ausgabe; laufende Zelle dort kürzen, Physik/Features/Lead neu am Mittelpunkt. `source_partial_at_issue=1` nicht lernen, Originalwetter behalten. `power_at` ist halboffenes Intervallmittel; `energy_kwh` braucht vollständige Abdeckung/alle Stufen mit UTC-Dauer. Lokale Mitternacht nach UTC übersetzen: echte23/25-Stunden-Tage.

## Schnittstellen der Teilmodule

### Physik und Wetter

`core/physics.py`, `core/engine.py`: `ForecastEngine(config).forecast(forecasts, issued_at, observations=(), learner=None) -> ForecastResult`. Der Learner liefert über `.predict(inverter_id, features, baseline_w, cap_w)` ein Objekt mit `power_w`, `lower_w`, `upper_w`, `status`; fehlendes/abgelehntes ML fällt auf Physik zurück. Mindestfeatures: `baseline_w`, `sun_elevation_deg`, `sun_azimuth_sin`, `sun_azimuth_cos`, `day_of_year_sin`, `day_of_year_cos`, `temperature_c`, `wind_m_s`, `cloud_cover_pct`, `lead_hours`.

`ForecastResult.inverter_status` hält den veröffentlichten Stufenstatus unter
unveränderten Stufenkennungen; `diagnostic_status` enthält technische Wetter-,
Physik-, GHI- und Power-Nowcast-Diagnosen. Diese beiden getrennten Maps sind
maßgeblich für HA-Status und Qualitätsanzeige. Dynamische Modell-/Stufenkennungen
in Diagnoseschlüsseln werden segmentweise URL-kodiert (`quote(..., safe="")`),
einschließlich Prozentzeichen: `a:b` wird `a%3Ab`, die wörtliche Kennung `a%3Ab`
wird `a%253Ab`. Feste Präfixe und Intervallzeiten bleiben unverändert. Dadurch
bleiben auch Modell-/Stufenkombinationen mit Doppelpunkten getrennt.

`model_status` bleibt eine bewusst verlustbehaftete flache Legacyprojektion:
Diagnoseschlüssel werden genau einmal dekodiert; bei einer Kollision gewinnt
der Stufenstatus, ohne Diagnose-Tokens hineinzumischen. Für gewöhnliche Kennungen
bleiben bisherige Schlüssel und Werte erhalten. Keine Kennung wird reserviert
oder umbenannt. Die zwei neuen Felder stehen hinter allen bisherigen
Positionsargumenten. Nur `None`/fehlende Felder kennzeichnen alte Ergebnisse;
explizit leere Maps bleiben maßgeblich und lösen keinen Legacyfallback aus.

Dataclass-Export und CLI liefern beide Maps zusätzlich; HA stellt sie als
Attribute außerhalb des Recorder-Verlaufs bereit. Replay liest sie unverändert
zurück und vergleicht sie bei entsprechend aufgezeichneten Ergebnissen exakt.
Der bisherige exakte `model_status`-Vergleich bleibt für alle Ergebnisse bestehen.
Historische Records ohne die neuen Maps behalten ausschließlich ihren bisherigen
Vertrag; Rohdaten werden weder umgeschrieben noch aus heutigen Diagnosen ergänzt.
Ein historisch bereits vermischter Kollisionsstatus wird nicht still repariert.

Physikkette: GHI/DHI horizontal, DNI normal → pvlib-Sonnenstand → Hay-Davies → Horizontbegrenzung auf `poa_direct` → Stufenfaktor `beam_shade_factor` (Standard `1.0`) auf `poa_direct` → Summe mit `poa_diffuse` → Faiman-Modultemperatur aus Temperatur/Wind → PVWatts-DC (25 °C Referenz) → String-`loss_fraction` → optionale String-Morgen-/Abenddämpfung → Stringsumme je Stufe. Danach AC-Effizienz/gemeinsamer AC-Clip oder nur konfigurierter DC-Stufenverlust/gemeinsamer Ausgangsclip, ohne versteckte AC-Effizienz. Auch ML/Nowcast begrenzen; Physik, Ist-Plausibilität/Restore teilen dieselbe `output_cap_w`.

`core/shading.py` (`BeamShadeTable`) verwaltet je Ausgangsstufe ein `10°`-Azimut- × `5°`-Höhenraster über der scheinbaren Sonnenhöhe (`[0, 360)` × `[0, 90)`). Jedes Fenster speichert höchstens die letzten 24 UTC-Viertelstunden mit Faktoren in `[0, 1]`; je UTC-Viertelstunde bleibt die erste qualifizierte Probe unverändert, samt echtem Mess- und Verfügbarkeitszeitpunkt. Die Freigabe benötigt fünf verschiedene UTC-Viertelstunden an mindestens zwei UTC-Tagen innerhalb 45 Tagen; gleichgewichtete Tagesmediane dürfen höchstens MAD 0,15 aufweisen. Nach Freigabe ist die Änderung auf 0,10 je verstrichenem UTC-Kalendertag begrenzt. Unzureichende/alte/instabile Belege und leere Fenster liefern Faktor `1.0` ohne Nachbarschaftsinterpolation. Schema 3 persistiert bis zu 64 Freigabeänderungen je Fenster und deren echte Verfügbarkeit. Schema 1/2 bleibt lesbar, seine zeitlich unbelegten Proben bleiben aber ausschließlich als unqualifizierte Altdaten diagnostisch sichtbar; neue qualifizierte Berichte sind für aktive Freigaben erforderlich. [Zeitgates und Details](physics-learning-options.md). `inverter_power` übergibt denselben Stufenfaktor an alle Strings der Stufe. `ForecastEngine` liest den Faktor für Stunden- und Teilintervalle am Sonnenstand des eigenen Intervallmittelpunkts und für die Nowcast-Momentanreferenz am Sonnenstand des Leistungszeitpunkts. Aufnahmen entstehen im Coordinator nur, wenn Sonnenhöhe `>= 10°` und Haurwitz-Klarhimmel `>= 50 W/m²`, Clearness-Index `GHI / Haurwitz >= 0,6`, Leistungs- und GHI-Bericht frisch (GHI `<= 5 min`, Leistung `<= 15 min`, nicht `restored`) und höchstens fünf Minuten auseinander, Messung gültig und nicht abgeregelt, unverschattete Momentanreferenz `(P0, P1)` auf der gültigen Stufenkohorte verfügbar (`P0` mit `beam_shade_factor=0`, `P1` mit `beam_shade_factor=1`), Direktanteil `P1 - P0 >= 0,4 * P1` und `>= max(30 W, 0,03 * output_cap_w)` sowie weder `P_messung` noch `P1` bei `>= 98 %` von `output_cap_w` liegen (`t = clip((P_messung - P0) / (P1 - P0), 0, 1)`). Detailvorgabe: [Direktstrahl-Verschattung](adaptive-solar-verschattung.md); ein gemessener Prognosevorteil wird damit nicht behauptet.

`damping_morning`/`damping_evening` sind unabhängige Stringfaktoren von 0 bis 1, standardmäßig 0. Der Leistungsfaktor steigt linear von `1−damping_morning` bei Sonnenaufgang auf 1 in der Tageslichtmitte und fällt bis Sonnenuntergang auf `1−damping_evening`. SPA-Auf-/Untergänge werden geometrisch je Standort berechnet, mit UTC-Dauern auch an Zeitumstellungstagen. Ohne definierten Auf-/Untergang, etwa am Polartag, bleibt die Dämpfung neutral. Die Anwendung folgt dem Stundenmittelpunkt beziehungsweise dem Momentanreferenzzeitpunkt, nach Temperaturrechnung und vor dem gemeinsamen Clip. Es werden keine gemessenen Substundenverluste behauptet. Nullwerte fehlen im kanonischen JSON, damit unveränderte Altanlagen ihre Fingerprints behalten. Aktive Korrekturen ändern die Modellkonfiguration und deren Historienbindung.

Grenzen: Mittelpunkt-Sonnenstand ist keine hochaufgelöste Energiequadratur, Faiman keine vermessene Modulkalibrierung. Nomineller DC-Deckel ist ein Forecastparameter; Stromlimit und wechselnde DC-Spannung können andere Momentangrenzen ergeben. Das zyklisch linear interpolierte Horizontprofil simuliert weder Diffus-Himmelsabschirmung noch elektrische Bypass-/Stringeffekte. Standortverbesserungen sind zu messen.

Version 0.2.15 bietet zusätzlich `iam_ashrae_b0` (Standard 0, nur Direktlicht),
`faiman_u0=25`, `faiman_u1=6.84` und `wind_speed_factor=1` je String. Die
Temperatur verwendet auftreffende Strahlung vor IAM, PVWatts die danach wirksame.
`physics_substeps=1` erhält den Mittelpunkt; 2/4/6/12 aktivieren eine interne
Clear-Sky-Zeitform mit ursprünglicher Quellintervallnormierung und gemeinsamer
Stufenkappung vor dem Mittel. `power_nowcast_window_minutes=0` erhält den bisherigen
Einzelbericht; 1–15 Minuten aktivieren begrenzte, zeitgewichtete normierte Residuen
aus echten Originalberichten. Neue Berichte/Zeitunterstützung werden dafür nicht
erfunden. Diese Parameter sind Kandidatenannahmen; [Details und Grenzen](physics-learning-options.md).

Wetteradapter: ungültige/unvollständige Pflichtwerte bleiben Lücken. Die einzige numerische Nachtkorrektur normalisiert GHI/DNI/DHI gemeinsam aus [-1,0] W/m² zu 0, wenn mindestens einer negativ und die gesamte Stunde am Standort an 13 Fünfminutenstützen höchstens −6° Sonnenhöhe liegt. Bereits gültige endliche nichtnegative Strahlungstupel bleiben innerhalb der Providergrenzen unverändert, auch bei Tageslicht/Dämmerung. Nur sonst ungültige Tupel, die ohne Standort, bei Dämmerung, gemischt positiven/ungültigen Anteilen, größeren Fehlern oder fehlenden/nichtendlichen Werten nicht eng korrigierbar sind, bleiben Lücken. Rohwerte, Zeiten und Zähler stehen begrenzt in `weather_diagnostics`; Parser und SPA laufen beim Wetterabruf im Thread. [Vertrag](forecast-repairs.md). Open-Meteo-Strahlung am API-Zeitpunkt `t` gehört zu `[t-1h,t)`; Temperatur/Wind/Bewölkung sind Momentanwerte bei `t`. Zwei einzeln gültige, genau stündlich benachbarte Endpunkte ergeben eine lineare Mittelpunktnäherung, kein gemessenes Stundenmittel ([Zeitdefinition](https://open-meteo.com/en/docs#hourly-parameter-definition)). Fehlende Stützen werden nicht interpoliert. Cropping/Instant-Geometrieproxy behalten konstante Quellbedingungen; neue Grenzen erzeugen keine gemessene Substundenmeteo.

Unterschiedliche Raster werden an vorhandenen Grenzen und Ausgabezeit geteilt. Je Intervall zählt nur die verfügbare Modellkohorte, ohne rückwirkende Abdeckung oder erfundene Tage. `best_match` kann andere Arme überlappen: keine behauptete Unabhängigkeit oder kalibrierte Ensemble-Unsicherheit. `PhysicsUnavailable` entfernt nur die betroffene Stufe/Modellzelle, erhält gültige Nachbarstufen und führt deren Kohorten, GHI-Regime und Instantreferenzen getrennt. Ohne gültige Berechnung bleibt eine Lücke; `inverter_id` ermöglicht selektive Stufenrechnung, unerwartete Programmierfehler propagieren.

Im Entwicklungszweig fordert der Wetterclient relative Stunden statt einer auf
UTC-Mitternacht verkürzten Tageszahl an: `forecast_hours=(forecast_days+1)*24+1`
und `past_hours=1`, weiterhin UTC/Unixzeit. Der vorherige Momentanendpunkt dient
der laufenden Quellzelle; ein früher endender nativer Modelllauf wird weder
verlängert noch aufgefüllt. Lokale Tages-/DST-Grenzen bestimmt weiterhin der
Forecastkern. Zusätzliche Providerstützen verlängern nicht `SiteConfig.forecast_days`.

### Schattenfenster-Diagnose: veröffentlichter Vertrag ab 0.2.24

Ab 0.2.24 ergänzt der Coordinatorworker additiv
`learning.<Stufe>.beam_shade_windows`. Der abgetrennte, nur lesende Snapshot
verwendet denselben Schatten-Auswertungszeitpunkt als `evaluated_at`;
`beam_shade` und der bestehende aktuelle Status bleiben unverändert. Schema 1,
`scope=stored_solar_windows`, Rasterweiten `10° × 5°`, `max_items=648`, `total`,
`truncated=false`, `filled_bins` und `policy` beschreiben die vollständige,
nach Azimut/Höhe sortierte Liste gespeicherter Zellen einschließlich Legacy-only
und abgelaufener Fenster. Leere, nie gespeicherte Rasterzellen fehlen.
Die unveränderte Policy nennt `min_samples=5`, `min_days=2`, `max_age_days=45`
und `max_daily_mad=0.15`.

Je Zelle werden Koordinaten, wirksame und Kandidatentransmission, Tages-MAD,
verwendbare Proben/Tage, zeitlich ausgeschlossene Proben, Alter der neuesten
verwendbaren Probe sowie `released`/`release_reason` ausgegeben. Zusätzlich
trennen `stored_samples`, `expired_samples`, `unavailable_samples` und
`unqualified_legacy_samples` die gespeicherten qualifizierbaren Proben von
unqualifizierten Altdaten. Ohne verwendbare Proben sind `candidate_transmittance`
und `daily_mad` `null`; Faktor `1.0` als Rückfall ist durch `released=false`
von einer freigegebenen neutralen Schätzung unterscheidbar. Keine Rohbeobachtungen
oder Freigabehistorien; keine neuen Recorderreihen, da das gesamte `learning`
weiter unaufgezeichnet bleibt. [Feldvertrag](schattenfenster-diagnose.md).

Im historischen Releasevergleich 0.2.23 → 0.2.24 bleiben alle 14 bisherigen
`BeamShadeTable`-Methoden AST-identisch. Neu sind die öffentliche lesende Methode
`window_diagnostics()` und ihr privater Helfer `_window_status()`; nur nach
Entfernen genau dieser beiden Methoden ist der Klassen-AST wieder identisch.
Die neue öffentliche Sicht ergänzt ausschließlich den Geschwisterblock im Lernstatus,
nicht die archivierten Schattenentscheidungen. Modell, Fit-Eingaben/-Signatur,
Gates, Featurevertrag, Fingerprints und Storeschema bleiben unverändert;
keine Historienresets und kein Umschreiben ursprünglicher Snapshots, Archive oder
Checkpoints. Dennoch ändert jeder Pythonquellwechsel den vollständigen
Producerhash: Vor dem Rollout ist der Bindungsstand frisch zu prüfen. Bereits
bei 0.2.23 geschlossene v2-Quellenzeiträume bleiben geschlossen. Noch offene
Perioden am exakten realen UTC-Schnitt **vor Dateiwechsel/Neustart** schließen;
neue Pins separat prüfen, nicht aus dem Diagnosevertrag freigeben.
Blindes Weiterführen alter Bindungen kann alte Qualifikationen widerrufen.
Alte Archive behalten ihre ursprüngliche Quellumgebung und exakten alten Pins.
Main-/Branch-/Tag-CI und öffentliche Assetprüfung sind abgeschlossen. Der getrennte
Nachinstallationsreadback bestätigt Core 2026.11.0, die exakten 0.2.24-Komponenten,
vier geladene Einträge, erhaltene Bestandsdaten und vollständige tabellenkonsistente
Fensterdiagnosen. Am 6. November bestehen alle vier nativen Eingangsgates und die
Prüfungen der jeweils neuesten Originalexporte unter unveränderter
900-Sekunden-Leistungsfrischegrenze und allen übrigen unveränderten Gates.
Die zwei `missing_stale_or_invalid`-Befunde vom 5. November bleiben historische
negative Originale, kein Beleg für Bootstrapfehler, Unload oder Historienreset.
Der erneute globale Audit mit der Vortagsbaseline ist negativ; eine fremde HA-Repair ist
gesondert offen. Ein neuer unabhängiger produktiver Runtimeimport ist nicht
separat nachgewiesen. Kein Quellenupdate, Positivlabel oder Gate wurde erzwungen.
Der Deltaabgleich trennt exakte Erhaltung alter Messintervalle und verbleibender
Tagesoriginale von regulärer Snapshotretention, Schattenfortschreibung und fremden
Dashboardergänzungen; diese sind kein pauschaler Storebytegleichheitsnachweis.
Der Vorbereitungsnachweis für `9c9a709` ist
ausdrücklich historisch und keine aktuelle Releaseabnahme.
Dashboardressourcen, Karten und AF-036-Consumerprüfung in HA-Config gehören nicht
zu diesem Integrationsauftrag und werden hier nicht geändert. Die separate Liste
angenommener ML-Ziele ist nicht Bestandteil dieses Releases.

### Lokale Eingaben und Nowcast

Alte/zukünftige Berichte bleiben ungenutzt; Temperatur/Wind werden kurzfristig an NWP angenähert. Opt-in-GHI verlangt höchstens fünf Minuten Alter sowie geeignete Sonnenhöhe/Strahlungsbasis. Haurwitz am echten Beobachtungszeitpunkt und Vierpunkt-Gaussquadratur über das **originale** NWP-Intervall liefern einen Clearness-Abgleich statt naiver Division Momentanwert/Stundenmittel. Ein begrenzter gemeinsamer GHI/DNI/DHI-Faktor erhält die Modellaufteilung; Gewicht mit 30 Minuten Zeitkonstante über maximal 90 Minuten integrieren. Das Ausgabeintervallmittel wirkt bis zum Ende der letzten überlappenden Quellstunde (Stundenraster: weniger als 150 Minuten).

GHI gilt je Stufe atomar für ihre numerisch gültige Modellkohorte, sonst bleibt die gesamte Zelle NWP. Baseline, Gain, Regime und Instantreferenz müssen dieselbe Stufenkohorte beschreiben. Betroffene Zellen veröffentlichen keine für einen anderen Datenstand kalibrierten ML-Grenzen. Entfernte Grenzen ändern auch den punktuellen Kalibrierungsstatus; die Statusunion entsteht erst nach allen Korrekturen.

Der Leistungs-Nowcast addiert eine kurze abklingende Restleistungskorrektur nur bei aktueller plausibler Produktion ohne Abregelung. Bei gebundenem Signal muss der echte Powerbericht **strikt nach Beginn des aktuellen klaren Zustands** liegen; ein älterer bleibt bis zu einem echten neuen HA-Bericht gesperrt. Seine Messzeit wird nie ersetzt. Wiederhergestellte Steuersignale gelten auch bei `off` als unbekannt. Bei Entfernung des `restored`-Attributs begrenzt zusätzlich `last_updated` die neue Freigabephase; `last_changed` allein reicht dafür nicht.

Momentanreferenz: Original-NWP-Strahlungsmittel mit [Ineichen-Klarhimmelform](https://pvlib-python.readthedocs.io/en/stable/reference/generated/pvlib.clearsky.ineichen.html)/Achtpunkt-Gaussquadratur normalisieren, String-/Stufenphysik am echten Power-Messzeitpunkt rechnen. Das ist eine Wolkenpersistenz-Approximation, keine gemessene Feinauflösung/neues Ausgaberaster. Frische Vorstundenproben bleiben nutzbar; fehlende Quellintervalle/Kohorten werden nicht verlängert. Gleichzeitige GHI gegen **dieselbe Momentanapproximation**, nicht den gedämpften zukünftigen Zellgain abgleichen, um Wetterfehler nicht doppelt zu korrigieren. Nichtvergleichbarer Physik-/ML-Status oder unterschiedliche belegte Lernunterstützung sperren die Zusatzkorrektur; unplausible Referenzen liefern kein Residual. Beide Korrekturintegrale durch echte Ausgabezelllänge teilen: zehn Restminuten sind keine Stunde.

Der bestehende Powerpfad verwendet ausdrücklich **Blend 0,5** und unabhängig
davon **Zeitkonstante 0,75 Stunden**, bei maximal drei Stunden Horizont. Der
Blend ist nicht Teil der Integrationsdauer: Für frisches begrenztes Residuum
`r` Watt und ungeclippten aktiven Support `[0,T]` Stunden beträgt die Zusatzenergie
`0.5 * r * 0.75 * (1 - exp(-T/0.75)) / 1000` kWh. Beobachtungsalter,
Horizont-/Ausgangsgrenzen und weitere Zulassungsgates gelten zusätzlich.
Der separate GHI-Gain hat einen anderen Vertrag; dessen volle Integration
verlangt keine Verdopplung des Powerblends. Die Parameterwahl ist keine
empirisch nachgewiesene Optimierung.

### Lernen und Archiv

Bei zusätzlichen Endpunktfenstern aggregiert `core/measurement.py` den
Sonnenazimut zyklisch über den gemessenen Support. Ein vorhandener Gradwert
folgt dem zeitgewichteten Sinus-/Kosinusvektor; bei reinen Gradfeatures werden
die Vektoren daraus gebildet. Ein unvollständiger Vektor oder eine mittlere
Vektorlänge `<= 1e-12` sperrt das Fenster. Der Norddurchgang darf keine südliche
Schattenzuordnung erzeugen. Details: [Messvertrag](measurement-learning.md#endpunktfenster-statt-erzwungener-voller-stunden).

`core/learning.py`: `ResidualLearner().fit(samples, as_of)`, `.predict(...)` wie oben, Diagnose `.status`. Je Stufe getrennte NWP-/GHI-Baselinemodelle. Zusatzfeatures: `ghi_regime` 0/1, `ghi_nowcast_gain` (NWP 1), `ghi_observation_age_seconds` (NWP 0). Im Kern sind markerfreie Zeilen NWP, unvollständige alte GHI-Marker ungültig. Sensorausfall erlaubt kein GHI-Modell auf roher NWP-Baseline.

Fit-Samples benötigen eine endliche positive `output_cap_w` oder eine explizite
konfigurierte `output_caps`-Stufenkappe. Beide müssen bei gleichzeitigem Vorliegen
übereinstimmen; Vorhersagen prüfen eine Featurekappe gegen die übergebene Kappe.
Fehlende Kappen erlauben keine unbegrenzte 110-%-Plausibilitätsprüfung.

Je Regime eigene chronologische Trainings-/Validierungs-/Kalibrierungs-Zieltage nach lokalem Intervallstart, auch über Mitternacht bei Teilstundenoffsets. Ganze frühere Zielzeilen mit `end > nächster Blockstart` werden an beiden Grenzen entfernt; Gleichheit ist zulässig. Historientage/-stunden danach erneut prüfen, Messenergie nie teilen. `purged_boundary_overlap_rows` nennt entfernte Zeilen. Je Regime: Future-Labels, Nacht, Abregelung, ungültige Daten/Duplikatgewichtung ausschließen. Aktivierung, LeadRange/Kalibrierung nicht aus dem anderen Regime leihen. Solar-Geometrie/Saison erlauben wiederkehrende Verschattung; Stufenzähler identifizieren keine Einzelstrings. Modelle aus Zeilen rekonstruieren, keine Pickles.

Standard: mindestens 28 Zieltage/240 Stunden vereinigter Messdauer, keine vollen Stunden aus Kurzfragmenten. Je aktivem Lead-Bin eigene ausreichende Trainings-/Validierungstage/-stunden, strikt mehr als 5 % MAE-Verbesserung gegen Physik und 60 % gewonnene Validierungstage. Unterstützter Lead: Schnittmenge der Trainings-/Validierungsbereiche; unbelegt/abgelehnt bedeutet Physik. Fehlergrenzen brauchen eigene Kalibrierungstage/-stunden im Bin, keine zertifizierten P10/P90.

Der Entwicklungsstand ergänzt einen getrennten
[Offline-Support-Guard](learning-support-guard.md). Nur dieser Kandidat prüft
zusätzlich die Trainingsabdeckung der Merkmale. Der produktive Lerner und seine
Freigaberegeln bleiben unverändert; ein Kalibrierradius ist kein Korrekturlimit.

`training_quality.alignment.rejection_reasons` trennt `issued_after_target_start`,
`target_shorter_than_minimum`, `source_partial_at_issue` und
`stale_beam_shade_baseline`. Der operative Join verwirft ungültige archivierte
Faktorwerte, filtert aber **nicht gegen die heutige Schattentabelle**. Erst der
Lerner legt je Regime die chronologischen Blöcke fest und entfernt unvereinbare
Trainingsphasen gegen den trainingsgebundenen Faktor. Wechsel zwischen `1,0` und
`<1,0` beziehungsweise Abweichungen über `SHADE_BASELINE_TOLERANCE=0,10` bleiben
inkompatibel. Validierungsholdouts verwenden nur Trainingslabels mit
`observed_at <= issued_at` und die dann verfügbare Trainingsphase. Unvereinbare
Validierungsbaselines bleiben als Physikfallback in der Bewertung, nicht als günstig
entfernte Prüftage; Kalibrierfaktoren bestimmen keine früheren Trainings- oder
Validierungsentscheidungen. Vorhersage- und Kalibrierstützung für die abschließende
Baseline bleiben separat geprüft. [Aufrufer-/Endpoint-/Replayvertrag](../entwicklung/mtg-r4-laufzeitpruefung.md#kausaler-joinfit-gesamte-aufruferkette).

**Kalibrierung im lokalen Build 0.2.25 (R6):** Der Radius beschreibt den Fehler
genau des veröffentlichten, ausschließlich auf dem Trainingsblock gefitteten
Modells nach Null-/Ausgangskappenclip, nicht den Fehler früherer kausaler
Teilmodelle. Je Target und Lead-Bin bleibt der deterministisch erste archivierte
Issue gewählt. Nur wenn dieser `issued_at >= max_train_observed` des gesamten
Regime-Trainingsblocks erfüllt und beide bisherigen Schattenstützungsprüfungen
besteht, zählt das Target zur Kalibrierung. Dieser konservative Empfangscut
umfasst auch Trainingszeilen, die der finale Phasenfilter ausschließt, und alle
Lead-Bins dieses Regimes. Ein späterer Origin ersetzt keinen gesperrten ersten.
Erst danach werden eindeutige Messdauer und Zieltage gegen die unveränderten
30 Kalibrierstunden und Mindesttage geprüft. Bei zu wenig Stützung bleibt ein
aktives Punktmodell mit `residual_no_uncertainty` ohne Grenzen; Kalibrierlabels
werden niemals nachgefittet. Zielbeginn nach dem Trainingsblock allein beweist
keine damalige Vollmodellverfügbarkeit. Der kausale Aktivierungsreplay bleibt
unverändert. [Befund und Regressionen](../entwicklung/mtg-r6-kalibrierpruefung.md).

Nur die ausdrücklich mit `join_training(..., shading=...)` angeforderte aktuelle
Diagnoseansicht prüft zusätzlich gegen die übergebene Tabelle und kann dafür
`stale_beam_shade_baseline` melden. Sie ist kein zulässiger Vorfilter einer
unabhängigen chronologischen Fitbewertung. Mehrere Gründe können dieselbe
Zielzelle betreffen. Die unveränderte Mindestdauer von 30 Minuten ist eine
Historienanforderung, kein Leakage-Nachweis für kürzere, ansonsten prospektive
Wetterzellen.

HA verbindet vor Zielbeginn bekannte Features erst nach Intervallende mit echten Zählerdifferenzen. Positive Tages-Baselines ohne `source_partial_at_issue` je Zielzelle/Lead-Bin/Regime getrennt archivieren; Tagesenergie-Snapshots bleiben unabhängig. Mitte heißt Origin am nächsten zur festen Binmitte:

| Stufenzahl | NWP-Origins je Bin/Zelle | Zusätzliche GHI-Origins |
| --- | --- | --- |
| 1–3 | Tatsächlich kleinster/größter Lead und Mitte | Beide Ränder |
| 4–6 | Beide Ränder | Beide Ränder |
| Ab 7 | Mitte | Nahe 1,5 h im ersten Bin, sonst Binmitte |

Bei unmittelbar benachbarten Originalzellen ersetzt eine gemeinsame zeitliche
Paar-Origin-Auswahl die unabhängigen Repräsentanten der betroffenen Zell-Bins:
bis sechs Stufen frühester/spätester gemeinsamer Issue, ab sieben der gemeinsame
Issue an der festen Binmitte. Jeweils beide Originalzeilen bleiben verbunden;
Auswahl ausschließlich nach Zeit/Regime. Isolierte Zellen oder Bins ohne
Paar-Origin behalten ihre bisherige Auswahl. Damit entfernt die Verdichtung
nicht sämtliche passenden Origins für verschobene echte Messfenster. Die
60.000-Zeilen-Grenze bleibt bestehen; der engere Lead-Support des einzelnen
Repräsentanten wird weiterhin nur innerhalb seiner nachgewiesenen Grenzen
freigegeben. [Details und Retentionsgrenzen](measurement-learning.md).

Regime verdrängen einander nicht; Gesamtzeilengrenzen gelten weiterhin. Mehrere Origins/Regime erzeugen keine zusätzlichen Iststunden. Zeitdauergewichte und Entdoppelung begrenzen häufige Mess-/Ausgabeereignisse. Im flachen Lernbericht stammen Zustand, MAE, Gewinnquote und Lead-Bins nur aus `primary_regime`: aktives NWP vor aktivem GHI. `active_regimes` und vollständige `regimes` bleiben getrennt; Gesamt-Historienzähler tragen `history_scope=deduplicated_all_regimes` und sind keine Primärregime-Trainingsmenge.

### Messintervalle und Persistenz

`join_training(as_of=...)` schließt Labels mit späterem `observed_at` vor Samplebau und Duplikaterkennung aus; Gleichheit ist zulässig. Der Lerner prüft die As-of-Grenze zusätzlich.

Anker nur bei strikt steigender Messzeit; ältere/doppelte Events im gewöhnlichen Counterpfad ändern weder Anker noch Sperren. Negativer Vorwärtsdelta: Resetanker ohne Label. Keine Brücken über Lücken, unplausible Leistung/Abregelung. Gefilterte HA-Reports können unveränderte/Null-Stände als Empfangsgrenzen liefern, Polling gehaltener Werte nicht. HA-Empfang zertifiziert keine Quellenqualität. Ohne Abregelungssensor: optionale Unconstrained-Annahme statt bewiesener Freiheit; Messquelleneignung separat prüfen.

Ein zunächst unplausibles kleines positives Zählerdelta kann bis zu einem echten Folgebericht höchstens 15 Minuten ab dem ursprünglichen Anker zurückgehalten werden; diese Wartezeit unterstützt auch langsamere echte Meldezyklen. Energiegrenze: höchstens die bei Stufengrenze plus 10 % in 60 Sekunden mögliche Energie. Erst eine plausible ganze Differenz ergibt ein Label mit ursprünglichem Anker und echter Endbericht-/Empfangszeit. Keine Energieclips oder Änderung bereits angenommener Intervalle; große Sprünge, anhaltende Überleistung, Timeout, Reset und ungültige/abgeregelte Phasen bleiben gesperrt. Resetprüfung nutzt auch den neuesten zurückgehaltenen Originalwert. `pending_counter_aggregation`, `deferred_power_check`, `accepted_deferred_delta` und `counter_aggregation_timeout` erklären diesen flüchtigen Zustand; er wird nicht persistiert.

Mit optionaler [Messgültigkeitsquelle](measurement-validity.md) sperren `off`, unbekannt/unverfügbar, fehlend und restauriertes `on` Energie- und Powerdaten. Der erste Originalbericht streng nach Monitoringstart/Wiederfreigabe ankert nur; frühere gültige Intervalle bleiben. Ein verspäteter Bericht vor dieser neuen Grenze kann konservativ auch einen inzwischen neuen Anker verwerfen; daraus entsteht eine Lücke, kein rückwirkend gültiges Label. Original-Nullberichte bleiben erhalten, Umweltbeobachtungen und PV-Potenzial werden nicht gesperrt. Wiederholtes gültiges `on` setzt die gültige Phase nicht neu. Gültigkeit ist weder Abregelung noch ein physischer Ganzintervallnachweis; zusätzliche Zählerpolls können die Original-Berichtssemantik verletzen.

Angrenzende Messdifferenzen derselben nachgewiesenen Phase innerhalb einer UTC-Stunde werden exakt zusammengefasst; ganze gültige Stundenübertritte bleiben ungeteilt gespeichert. Der Join schneidet daraus keine unbekannte Randenergie: mindestens halbstündige Zielzelle, **mindestens 92 % Messabdeckung, höchstens 180 Sekunden Verlust an jedem Rand**. Der längste verfügbare qualifizierte Block wird gewählt, bei gleicher Dauer der frühere; keine Auswahl nach Ertragswert oder Modellfehler. Ein frühes Fragment verdeckt keinen längeren späteren Block. Exakte Messduplikate zählen einmal. Im nativen Teil-Supportpfad werden von Widerspruch/Überlappung berührte ganze Deltas lokal ausgeschlossen; verbleibende kompatible Stücke müssen dieselben 92-%-/Randgates bestehen. Der Legacy-Pfad sperrt solche Ziele weiterhin vollständig. Diese Prüfung erfolgt vor der Auswahl vollständig enthaltener Teile und umfasst alle zeitlich verfügbaren Stücke, die das Ziel schneiden, auch links vor Zielbeginn startende und rechts über Zielende laufende. Einmalige verfügbarkeitsgefilterte Intervall-/Konfliktindizes mit Prefix-Max-Enden verhindern Historienvollscans je Ziel; zukünftige Receipts beeinflussen frühere Cutoffs nicht. Unabhängige Ziele und Endpunktfenster bleiben trotz eines lokalen Konflikts nutzbar. Bei `as_of` muss auch das ursprüngliche Ziel beendet sein. Istleistung verwendet die reale Messdauer als Nenner. `ResidualLearner` prüft die Grenzen unabhängig; `measurement_edge_fraction` bleibt Samplemetadatum, die Policy nennt nun `max_missing_edge_seconds=180`. `training_quality` nennt Zähler-/Alignment-Ablehnungen je Stufe ohne Origin-Mehrfachzählung. Neue Messzeilen tragen `measurement_contract=counter-lineage-support-v2`, `continuity_id` und `boundary_reason`. Für echte Kontinuitätsbehauptungen und Endpunktfenster sind nur innerhalb derselben belegten Phase Zeitstempellücken bis eine Sekunde einzeln und fünf Sekunden pro Stunde ursprünglicher Zieldauer zulässig; gewöhnliche Zielzellen dürfen zusätzlich unabhängige native Ganzstücke mit kompatibler Quellenbindung und höchstens 288 Sekunden Einzellücke nutzen, ohne eine neue Kontinuität zu behaupten; der genaue `measurement_support` schließt diese Lücken aus Energie, gemessener Dauer und Gewichten aus. Reset/ungültige Quelle/Abregelung/Neustart werden nicht überbrückt. Alte Zeilen ohne Nachweis erhalten keine Gaptoleranz. Zusätzlich dürfen disjunkte Fenster ab echten Messendpunkten mindestens eine Stunde, höchstens 75 Minuten umfassen. Sie integrieren die ORIGINAL archivierten Baseline-Intervallmittel und numerischen Features desselben tatsächlich ausgegebenen Origins/Regimes über genau denselben Support, ohne Messdeltas zu teilen oder historische Physik nachzurechnen. Bereits belegte Messbereiche werden nicht als zusätzliches Fenster angenommen; Sweep-Gewichte und Dauerunion begrenzen auch überlappende Originalziele und mehrere Origins. [Messvertrag und Grenzen](measurement-learning.md).

HA `Store`: höchstens120 Tage,60.000 Forecast-/30.000 Istzeilen; Raster/Stufenzahl können die Dauer verkürzen. Istintervalle behalten 10 % Ausgangsgrenzentoleranz. Ab 0.2.22: Tagesstart-Snapshots und jede ihrer Kurvenzellen sind dagegen auf die ursprüngliche physische Cap begrenzt, mit ausschließlich 1e-12 absoluter/relativer Rundungstoleranz. Für beide gelten echte UTC-/DST-Dauern und keine Bool-Werte. Im Entwicklungsstand bilden [Checkpoint und kumulatives Delta](ha-performance.md) die logische Primärhistorie (`history_v2` und optional `history_delta_v1`). Legacy bleibt ausschließlich lesend. Version 0.2.15 ergänzt genau einen unabhängigen festen `comparison_v1`-Store für prospektive Vergleiche, keine Hash-Namespaces. Dessen opaker Vollhash muss zur Migration exakt passen; sonst Original behalten/neuen Primary kalt beginnen. Moderner `history_fingerprint` bindet Physik/Zeitzone/Output/Energie-/Curtailmentquelle und eine gesetzte Messgültigkeitsquelle; ungesetzt bleiben beide bisherigen Fingerprints unverändert. Die Direktstrahl-Schattentabelle liegt im `history_v2`-Primary unter `beam_shade_v1`, geht nicht in `history_fingerprint` ein und zählt nicht gegen die 120-Tage-/Zeilengrenzen von `archive` und `intervals`.

Fehlt `beam_shade_v1`, wird eine leere Tabelle geladen, ohne valide übrige
Historie zu verwerfen. **Lokaler Build 0.2.25:** Beschädigte aktuelle
Schattentabellen sperren dagegen das Laden und Schreiben des Primary, statt
dessen Originalbytes mit einer leeren Tabelle zu ersetzen. Der ausgewiesene
Kaltstart alter Tabellenschemas bleibt getrennt erhalten. Auch ein abweichend
gebundener `mtg_shade_v1`-Sibling bleibt nur lesend erhalten; ein kalter
In-Memory-Start autorisiert kein Überschreiben seines bisherigen Profils.
[MTG-Erhalt und Tagesprovenienz](mtg-tagesprovenienz.md).

Wetter/Horizontlänge/Temp/Wind/GHI/Power-Bindungswechsel erhalten valide Istintervalle und ausgegebene Tages-Snapshots; `beam_shade_v1` ist an `shade_fingerprint` (Anlagengeometrie, Stufen, Wettermodelle und Leistungs-/GHI-/Umwelt-/Gültigkeits-/Curtailment-Bindungen ohne `forecast_days`) gebunden, sodass ein reiner `forecast_days`-Wechsel `beam_shade_v1` erhält, während Sensor- oder Wettermodellwechsel `beam_shade_v1` zurücksetzen. Forecastfeatures brauchen zusätzlich Vollhash und `learning_feature_contract="beam-shade-table-v1"`; deren Wechsel verwirft nur Lernfeatures/abgeleitete Modelle. Bekannte physische Änderungen (`history_fingerprint`) beginnen den festen Primary einschließlich `beam_shade_v1` neu, **erst nach erfolgreichem Erstrefresh/Plattform-/Service-Setup**. Zuvor kein Delay-/Close-Save; unbekannte/korrupte Primärdaten werden nicht überschrieben. Keine unbegrenzten Hash-Namespaces. AC-JSON/Fingerprint und HA-Store-Version bleiben kompatibel. Seit 0.2.14 bleiben historische Tagesstartwerte als unabhängig gekennzeichnete Originalprognosen im selben Store erhalten: `daily_snapshot_provenance` bindet ursprüngliche Konfigurationshashes, Identität, Zeitzone und Ausgangsgrenzen. Physische Änderungen verwerfen weiterhin Lernhistorie und zukünftige Alt-Snapshots, nicht bereits ausgegebene historische Werte derselben Anlagenidentität. Standort/Zeitzone/Stufenidentität dürfen nicht wechseln; opake Altprovenienz wird nicht geraten. [Details und Administratorimport](forecast-repairs.md).

Der [flüchtige Trainingscache](ha-performance.md#vorbereitung-vor-dem-modellfit) beschleunigt den Join vor dem Fit.
Die Fit-Signatur umfasst die vollständigen Trainingszeilen und die Freigabe
ihrer Istwerte sowie den Abschluss des ursprünglichen Zielintervalls am
Berechnungscutoff. Der Lerner prüft die archivierten Schattenphasen kausal. Geänderte Zeilen oder eine geänderte zeitliche Freigabe
lösen einen neuen Residualfit aus. Der ursprüngliche Fit-Cutoff muss für
Wiederverwendung am oder vor dem aktuellen Berechnungscutoff liegen. Ein neuer
Learner wird erst mit erfolgreicher Prognose übernommen. Ein Fitfehler verwirft
den alten Learner, liefert Physik und erlaubt einen späteren Retry.
Join-, Fit- und Prognoselaufzeiten sowie Fitereignisse stehen in `resources`.
Der separate `EarlyBiasShadow` verändert keine veröffentlichten Punkte. Sein
Fitcutoff und sein Status stehen in `bias_shadow`. HA serialisiert Updates.

Tagesbeginnenergie: eigener vollständiger Snapshot bis lokalem Tagesbeginn; sowohl ursprüngliches `issued_at` als auch tatsächliche lokale Verfügbarkeit nach Rückkehr des vollständigen Executor-Ergebnisses müssen diese Grenze einhalten. Spät fertige Läufe erzeugen keine fehlenden historischen Tageswerte und überschreiben keine vorhandenen Snapshots/Operatorimporte. Neue Trainingszellen werden nur archiviert, wenn ihre ursprüngliche Ausgabe und diese tatsächliche Verfügbarkeit spätestens am Zielbeginn liegen; keine rückdatierte Ausgabezeit und kein nachträglicher Zuschnitt. Noch zukünftige Tage/Zielzellen bleiben nutzbar. Keine Secrets/ausführbaren Modellobjekte persistieren. Das große Vergleichsarchiv wird ausschließlich nach echten Tagescaptures, Retentionänderungen oder dem Retry einer noch unbestätigten Änderung geschrieben, unabhängig vom 30-Sekunden-Savepfad der Zählerhistorie. Export, JSON-Serialisierung, Validierung und Readback-Hashprüfung laufen in Workern mit unveränderlicher Capturesicht. Erst eine passende tatsächliche Diskrücklese bestätigt die gespeicherte Revision; Fehler lassen sie für einen späteren Retry offen. Unbekannte/defekte Vergleichsdateien bleiben unverändert und nur lesend, während Messungen und Prognosen weiterlaufen. Einrichtung und Schließen respektieren dieselbe erfolgreiche Setupgrenze. [Vergleichspersistenz](model-comparison-archive.md).

Die Auswahl repräsentativer und gepaarter Forecast-Origins läuft nach der
Modellrechnung ebenfalls im Executor auf einer unveränderlichen Archivsicht.
Erst dessen tatsächliche Rückkehr begrenzt die Verfügbarkeit. Überschreitet die
Auswahl einen neuen Zielbeginn oder hat ein zwischenzeitlicher Messbericht
Historienzeilen entfernt, wird aus der aktuellen Originalsicht erneut gewählt;
ein früheres Auswahlergebnis wird dabei nicht als Originalbasis verwendet.
Der anschließende Eventloop-Commit enthält keinen weiteren Await. Er erhält
zwischenzeitliche Messintervalle und Operatorimporte und prüft Tagesbeginnwerte
gegen die tatsächliche Verfügbarkeit; Ausgabezeit und Cohortenauswahl werden
nicht rückdatiert. Beim Schließen wird ein noch laufender Kandidat verworfen.

Der Primary serialisiert JSON im nativen HA-Executor. Sein verzögerter
Speichercallback übernimmt Pruning und Snapshotbildung auf dem HA-Eventloop;
auch nativer Pending-Load-Readback darf ihn dort direkt aufrufen. Abgetrennte
Container und ausschließlich ersetzte veröffentlichte Zeilen, Messungsteile,
Tageskurven und Provenienz halten den Snapshot während der Serialisierung
stabil. Der native 30-Sekunden-Delay sowie Setup-, Import- und Abschlussgrenzen
bleiben erhalten; Legacy wird weiterhin ausschließlich gelesen.

Historien werden ohne native Load-/Migrationsnebenwirkungen jeweils einmal
read-only im Executor gelesen. Auch vollständige Forecast-/Messhistorienprüfung,
Messungsteil-Expansion, Restore-Join, Tageskurven-/Provenienzprüfung,
Schattentabellenaufbau und Retention-/Indexvorbereitung laufen dort auf einem
privaten Kandidaten. Erst der geprüfte Zustand wird auf dem HA-Eventloop
übernommen; Worker ändern keinen lebenden Coordinatorzustand. Dies gilt für
Primary und Legacy sowie die gesonderte Tagesstartprüfung nach physischer
Konfigurationsänderung. Das Vergleichsarchiv wird ebenfalls im Worker gelesen,
validiert und vor seiner Übernahme beschnitten. Nur ein tatsächlich fehlender Primary erlaubt
Legacyfallback. Vorhandene JSON-/UTF-8-/I/O-Fehler, Verzeichnisse und unbekannte
Envelopes einschließlich falschem Key, Haupt-/Unterversion oder `data=None`
sperren Primary-Laden und -Persistenz, ohne die Originaldatei umzubenennen.
Ein historisch fehlendes `minor_version` bleibt als Unterversion 1 lesbar.
Bei wirklich fehlendem Primary und unlesbarem Legacy ist weiterhin ein neuer
neutraler Primary nach erfolgreichem Setup möglich; der Legacy bleibt unverändert.
`history_storage_status` benennt den Speicherzustand. [Fehlervertrag](forecast-resilience.md#geschützte-historien-beim-start).

### Tagesbeginnkurven ab 0.2.18

Neue vollständige Tagesbeginn-Snapshots enthalten zusätzlich die Stundenkurve
desselben ursprünglichen Laufs. `daily_snapshots` behält das alte Format;
`daily_snapshot_curves` liegt als getrenntes optionales Feld im selben Store.
Der echte 0.2.17-Leser kann Tageswerte und kompatible Historie weiter lesen.
Alte Tagessummen erhalten keine rekonstruierte Kurve. Ungültige optionale
Kurven werden beim Laden isoliert verworfen; der explizite Operatorimport
bleibt strikt. `forecast_curve_status` unterscheidet `available`, `not_stored`
und `unavailable`; die Kurve bleibt von Recorder-Attributen ausgeschlossen.
[Vollständiger Datenvertrag](day-start-curve.md).

### Optionaler Originaldatenexport ab 0.2.16

`archive_export` ist eine separate boolesche Config-Entry-/Optionswahl; fehlt sie,
gilt `false`. Der native Standortdialog bietet den Schalter. Sie gehört nicht
zu `SiteConfig`, `history_fingerprint` oder `shade_fingerprint`. Ein bestehender
Eintrag wird durch die Codeaktualisierung nicht aktiviert. Der neue Pfad schreibt
bei ausgeschalteter Option keine Exportdateien und verändert die deterministische
Modellgewichtung nicht.

`archive_export.py` führt einen vom Lernstore getrennten `ArchiveJournal` unter
`<HA-Konfigurationsverzeichnis>/adaptive_solar_archive/<entry_id>/`. Writes beginnen
erst nach erfolgreichem Erstrefresh, Plattform- und Service-Setup; ein
Setupabbruch verwirft bis dahin nur im Speicher vorgemerkte Ereignisse.
Schreibarbeit, Kompression und Quell-/Bibliotheksprovenienz laufen im Executor.
Journal- oder Serialisierungsfehler werden abgefangen und als Exportfehler
ausgewiesen; gültige Forecasts werden weiterhin veröffentlicht.

`weather_response` bindet die tatsächliche ursprüngliche Antwort, Anfrageparameter,
Modell, Empfang, HTTP-/Parserstatus und Normalisierungsbeleg an eine stabile ID.
Auch gültiges JSON mit falscher Objektstruktur (`null`, Liste oder ungültige
`hourly_units`-/`hourly`-Container) wird als Parserfehler erfasst. Bei aktiviertem
Export bleiben die unveränderten JSON-Werte mit `status=failed`, HTTP-Status und
`error_type=WeatherError` erhalten. Diese Antwort wird nicht als neue verfügbare
Wetterquelle veröffentlicht; ein erlaubter Altcache behält seinen alten Empfang.
Ein Cachehit behält deren ID und ursprünglichen Empfang; eine unbekannte
Providerlaufzeit bleibt unbekannt. `forecast_issued` bewahrt alle ausgegebenen
Zellen einschließlich Nacht/Teilstunden, ursprüngliche normalisierte Wetterzellen
und ihre Antwort-IDs, Beobachtungen, vollständige Anlagenkonfiguration, Software-
und Featurevertrag sowie die Einzelmodell-Physikausgaben ohne Beobachtungs- und
Residualkorrektur. `issued_at` ist der Berechnungscutoff; `computed_at` und der
Ereignisempfang sind davon getrennt: Die Berechnungszeit folgt den numerischen
Modellläufen, der Ereignisempfang erst der Rückkehr aus dem Executor einschließlich
Serialisierung und begrenzt die tatsächliche Replayverfügbarkeit.

Historienzeilen, Beobachtungen, Schattentabelle, Quellen-IDs und Historienrevision
werden vor der Workerberechnung eingefroren. Der Replayzustand bewahrt die
tatsächlich an den letzten Fit übergebenen `fit_samples`, `fit_as_of`, den
gemeinsamen Diagnosesnapshot und den zur Ausgabe angewandten Schattenzustand.
Bei Wiederverwendung bleiben `fit_as_of`, `fit_samples` und `training_snapshot`
dem ursprünglichen Fit zugeordnet. `history_revision` beschreibt die bei der
jeweiligen Ausgabe eingefrorene Historienrevision. `source_report`
bewahrt Original-Zähler-/Gültigkeits-/Abregelungsberichte sowie bei aktiviertem
Export alle konfigurierten Leistungs-/GHI-/Temperatur-/Windberichte mit Quell-
und Empfangszeiten. Unveränderte, ungültige, restaurierte und entfernte Zustände
bleiben erhalten; die Attribute sind auf Einheit, State-Class und `restored`
beschränkt. Bei `state_changed` wird der ursprüngliche Berichtszeitpunkt aus
dem unveränderlichen `new_state.last_updated` übernommen; `new_state.last_reported`
kann durch weitere Berichte bereits verändert sein. Bei `state_reported` gilt
weiterhin der im Ereignis eingefrorene `last_reported`-Wert. Das gilt auch, wenn
ein früher registrierter nativer Listener synchron weitere Berichte auslöst,
bevor der Eltern-Callback diese Integration erreicht. Journalreihenfolge und
ursprüngliche Ereigniszeit können dann voneinander abweichen; Originalzeiten
werden nicht auf den späteren veränderlichen Zustand umgebogen. Bei Entfernung
bleiben die fehlenden Zustandszeitstempel leer. Die deduplizierte Subscriptionmenge ändert keine Zählerverarbeitung
und erzwingt keine Quellenaktualisierung. `qualified_interval` ist ein getrenntes abgeleitetes Messergebnis,
kein unabhängiger Beweis physischer Quellenqualität. Der Entwicklungskandidat
ergänzt am exportierten Originaldelta `source_binding` (`schema: 1`,
`energy_entity_id`, `config_sha256`, `producer_sha256`); die internen Lernintervalle
bleiben unverändert. Die bedingte, zeitlich begrenzte v2-Quellenpolicy verlangt
diese Pins für jede freigegebene Stunde.
[Vertrag und Probelauf](../archiv/istwert-qualitaetsadapter.md#5-fortlaufende-quellenbindung-und-qualitätsaufnahme).

`forecast_issued.shade_learning` (`schema: 1`) ergänzt den Rohzustandssnapshot
aller konfigurierten Quellen, normalisierte Stufeneingaben sowie Entscheidungen
einschließlich abgelehnter Lernversuche, Referenzleistungen, Sonnenstand, Faktor
und versionierter Regelparameter. Der Replayzustand enthält `shading_before`
und den weiterhin unter `shading` gespeicherten angewandten Folgezustand.
`session_id`, `step_sequence`, `step_id` und `previous_step_id` binden jeden
Schritt an seinen Vorgänger; die Nummer wird unabhängig vom Exporterfolg erhöht.
Der erste Zustand ist ausdrücklich `unverified_preexisting_history`, kein
rückwirkender Nachweis früherer Lerndaten.

Version 0.2.22 ergänzt additiv
`shade_learning.measurement_valid_since`: je Stufe mit konfigurierter
Messfreigabe der am Berechnungscutoff eingefrorene Beginn ihrer durchgehend
überwachten gültigen Phase oder `null`. Für verwendbare Leistung muss deren
Originalbericht strikt nach dieser Grenze liegen; die Grenze darf weder vor
`raw.last_changed` noch nach dem Berechnungscutoff liegen. Wiederholtes `on`
und Attributänderungen beginnen keine neue Phase. Alte Exporte ohne diesen
Beleg können weiterhin den Forecast rekonstruieren; vollständiger
Schattenneulern-Replay akzeptiert daraus keine freigabeabhängige Leistung.

`core/shade_learning.py` enthält die gemeinsame Schrittfunktion; ihre Standardregel
entspricht dem bisherigen Coordinator. `core/shade_replay.py` prüft eine gewählte
vollständige Sitzung ab Schritt 1, Originalwetter-/Rohquellenbindung, Normalisierung,
Zeitverfügbarkeit, Entscheidungen und Tabellenfortschreibung. Kandidaten besitzen
unabhängige Tabellen und erhalten keine früher auf der alten Schattenbaseline
trainierten Residualmodelle. Der separate Kontroll-Replay vergleicht weiterhin
die tatsächlich ausgegebene Gesamtprognose. Der CLI schreibt schrittweise JSONL
und benötigt einen Datenpin. Alte Exporte ohne Schattenlernvertrag bleiben für
den normalen Prognose-Replay lesbar, nicht für vollständiges Schattenneulernen.
[Ablauf und Grenzen](../archiv/archivbetrieb.md#51-schattenlernen-chronologisch-vergleichen).

`forecast_state_chunk`, `forecast_payload_chunk` und `weather_payload_chunk`
verbinden große Zustände beziehungsweise vollständige Nutzdaten mit komprimierten
Fragmenten, Gruppen-ID, Indizes und Prüfsumme. Ein kleines Manifest referenziert
die vollständigen Inhalte; es ersetzt sie nicht durch Summen. Vor Replay werden
Vollpayload-, Zustands- und Originalwetterabhängigkeiten einschließlich gleicher
Quelle/Generation, Empfangsgrenze, Inhaltsprüfsummen und deklarierter
Dekompressionsgrenze geprüft. Fehlende Originale bleiben ein Fehler. Jeder
Forecast erhält eigene Zustandschunks mit seiner tatsächlichen Empfangszeit,
auch bei unverändertem Fit. Ein alter Chunkverweis würde sonst früher ablaufen
als der neuere Forecast. Das gilt ebenso für die unveränderten eingebetteten
Zustandsverweise bereits komprimierter Vollforecasts.

Die Aufnahme hat insgesamt 64 Ereignisse und 8 MiB Warteschlangenbudget
einschließlich laufender Writes. Ein vollständiges Forecastpaket wird gemeinsam
angenommen oder als Aufnahmeverlust gekennzeichnet. Der Journalwriter bestätigt
Chunks, Nutzdatenmanifeste und Aufnahmebelege einer Schreibcharge
gemeinsam in einer SQLite-Transaktion einschließlich nötiger Verdrängungen.
Ein fehlgeschlagener später Datensatz lässt keine vorherigen Teilereignisse
der Charge zurück. Journalgrenzen sind
72 Stunden, 64 MiB Ereignisbytes und 10.000 Ereignisse; keine garantierte
72-Stunden-Abdeckung. `archive_export` in Diagnostik/Statussensor und
`status` der Exportantwort nennen Größen, Verdrängungszähler und letzte
Fehlertypen. Cursorbrüche und verbleibende Referenzen müssen zusätzlich geprüft
werden. Physische Dateigrenzen und temporärer Platzbedarf stehen im
[Speichervertrag](../archiv/archive-storage-contract.md).

`adaptive_solar.export_archive` wird als Administratorservice mit
`SupportsResponse.ONLY` registriert: geladene eigene `config_entry_id`, optional
`cursor`/`generation`, 1–1.000 Ereignisse pro Seite, 1 KiB–4 MiB Seitenbudget
(Standard 100/2 MiB). Antwort: `page` und separater `status`; ausgeschaltet
`page=null`. Der native HA-Authentifizierungskontext prüft Administratorrechte.
Die Aktion aktualisiert weder Wetter noch Prognosen und bestätigt oder entfernt
keine Daten. Erfolgreich geladene Einträge teilen die Registrierung; der letzte
Unload entfernt sie. Setupfehler entfernen vorgemerkte Servicebesitzer.

Der externe Collector bestätigt seinen lokalen Cursor erst nach dauerhafter
Originalspeicherung. HA-Puffer, externe Aufnahme, 24-monatige Hostaufbewahrung,
Backups, Replay und Genauigkeitsbewertung bleiben getrennte Nachweise.
[Archivbetrieb](../archiv/archivbetrieb.md), [Speicher-/Cursorvertrag](../archiv/archive-storage-contract.md)
und [Datenschutz](../anwendung/datenschutz.md) beschreiben den privaten Betrieb. Keine produktive
Aktivierung, Modelländerung oder Überlegenheit folgt aus den lokalen Tests.

### HA und native Energy

`weather.py`, `coordinator.py`, `config_flow.py`, `sensor.py`, `__init__.py`, `const.py`, `manifest.json`, Strings/Übersetzungen: Anlagen-/String-/Stufen-UI, native Entity-Selektoren, lokale Einheiten-/Zeit-/unavailable-Prüfung. Netzwerk async mit Timeout, Physik/ML im Executor, Wettercache, häufigerer Resttag-Refresh. Nach Abruffehlern ist unverändertes Cachewetter höchstens zwölf Stunden ab ursprünglichem Empfang und nur mit verbleibendem Zukunftsintervall zulässig; Fehler/Alter/Abdeckung bleiben sichtbar. Der Kern prüft das Alter zusätzlich an seiner Ausgabezeit. [Fehlervertrag](forecast-resilience.md). Keine produktiven Fremdeinstellungen ändern.

Alle Sensorarten lehnen `restored`-Berichte ab: Leistung, GHI, Temperatur, Wind und Energie. Ein aktueller HA-Wiederherstellungszeitstempel belegt keine neue physische Messung. Neue reguläre Berichte können die Beobachtungspfade wieder aktivieren. Featurevertrag `beam-shade-table-v1` (Nachfolger von `atomic-ghi-cohort-centered-weather-v2`) trennt ältere Archivfeatures ohne Direktstrahl-Schattentabelle oder mit restaurierten Eingaben von neuen Baselines; unabhängig validierte Messintervalle, tatsächlich ausgegebene Tagesbeginn-Snapshots und eine gültige `beam_shade_v1`-Tabelle bleiben nach den bestehenden Provenienzprüfungen erhalten. Je Stufe ergänzt `learning.<Stufe>.beam_shade` den Lern- und Diagnosestatus um `azimuth_bin_deg`, `elevation_bin_deg`, `transmittance`, `samples`, `released`, `filled_bins` und überlappende `last_rejection`-Gründe (`low_elevation`, `low_clearness`, `stale_or_unpaired`, `low_beam`, `at_cap`, `curtailed_or_invalid`, `no_reference`, `insufficient_samples`).

AC-JSON behält unverändert Serialisierung/Fingerprint, neue DC-Stufen ändern ihn. Keine Power-/Energy-Bindung für mehrere unabhängige Stufen; gemeinsames Curtailment erlaubt. AC/DC-Typwechsel im Optionsflow verwirft alte Messbindungen. AC-Entity-IDs bleiben kompatibel, DC-/Mixed-Gesamtsensoren nutzen getrennte Historien-Namespaces.

Qualität: `SensorDeviceClass.ENUM`, keine Genauigkeits-/Konfidenzklasse. Priorität: aktive Abregelung → partielle Resttagabdeckung → beeinträchtigte konfigurierte Eingaben/unbekannte Abregelung, Residualfitfehler oder verwendeter alter Wettercache nach Abruffehler → Physik, teilweise (`mixed`) oder vollständige Residualanwendung. Tatsächlicher Ausgabestatus gilt horizonweit; inaktives Gegenregime/Nacht-/Nullzellen verdecken aktive Tageskorrekturen nicht. `learning_horizon`: globaler Scope, Rohstatus, NWP-/GHI-Validierungsranges; `coverage_scope`: Resttag. Horizonweite Wetter-/Physikdiagnosen und letzter Abruffehler bleiben Attribute: Zusatzproviderausfall/ferne Lücke degradieren gültige heutige Ausgabe nicht; echte Resttagslücken bleiben `partial`.

Native `wh_hours`: nur vollständige UTC-Stunden **aller** Stufen homogener AC-/DC-Entries; kleinere Zellen nach Dauer integrieren. Angefangene Stunden fehlen, Resttag/Qualitätskurve behalten verbleibende Teilenergie. Keine Minutenkeys als Stunden-Wh/erfundene Vorenergie; DST behält 23/25 UTC-Stunden.
Beim Lesen fremder `wh_hours` normalisieren Referenzservice und Collector zuerst
nach UTC und prüfen erst danach Minuten/Sekunden/Mikrosekunden. Äquivalente
Offsetdarstellungen belegen denselben Zeitpunkt, doppelte absolute Stunden
bleiben ungültig; Originalkeys und Wh-Werte werden im Snapshot nicht umgeschrieben.

Mixed-Entries behalten Stufensensoren und `mixed_output_generation_sum` verschiedener Messpunkte, ohne AC-Netz-/Batteriefluss oder nativen Gesamtforecast einer Messgrenze. `native_energy_eligible=False` gilt der Entry-Schnittstelle, nicht fehlenden Stufenprognosen. `output_type`, `output_types`, `measurement_boundary`, `measurement_boundaries`, `output_stage_boundaries` bleiben auch ohne Zustände verfügbar. CLI nennt Stufe/nominelle W-Grenze ohne Sensorbindungen/Standort.

## Nachweis

Der [Offline-Qualitätsadapter](../archiv/istwert-qualitaetsadapter.md) ergänzt seit
0.2.20 eine separate Ableitung aus nativen Originalintervallen und
explizit attestierten Quellen-/Konfigurationszeiträumen. Er benötigt vollständig
belegte Stunden, bewahrt die ganze Recorderenergie und datiert neue positive
oder ausdrücklich negative Qualitätsrevisionen auf den tatsächlichen Prüflauf.
Unbestätigte Zuordnungen erlauben nur Diagnose; es erfolgt keine HA-Aktivierung.

`services.py` liest native Helios-/Open-Meteo-Wh mit Domain-Allowlist/Timeout, ohne Energy-Preferences-Write. `capture_ha.py`/`capture_actuals.py` bewahren Empfang, Rohrevision, Einheiten/Qualitätsprovenienz; spät geprüfte Altstände verdecken keine neuere Invalidierung und erzeugen keine rückdatierten Labels. Positive Recorderfreigabe braucht weiterhin vollständige Stundenabdeckung;
negative oder ausdrücklich unbestätigte Qualitätsmasken invalidieren jede
zeitlich überlappte unteilbare Stunde, auch angenommene Stunden außerhalb der
aktuellen Rawquery. Maskenrevision und tatsächliche Verfügbarkeit
`max(retrieved_at, validated_at)` bleiben getrennt; zukünftige Evidenz wirkt
nicht rückwirkend. Eine partielle positive Maske erneuert keine Freigabe. Tatsächlich vorhandene
explizit ungültige Recorder-Vorlaufwerte gelten für ältere angenommene Stunden
als negative Rohrevision ab ihrem Empfang; eine fehlende Vorlaufzeile ist
bloße Abwesenheit. Ein vollständiger metadatengültiger geänderter Vorlaufsummenwert
widerspricht derselben angenommenen Stunde ab deren letzter qualifizierter
Rohrevision. Identischer Vorlauf erzeugt weder Positivlabel noch positive
Revisionsfortschreibung und heilt keine Invalidierung. Native Core-2026.10.4-
Semantik und Grenzen sind im Aufnahmeleitfaden erläutert.
Neuere vollständige positive Evidenz kann requalifizieren; gleichzeitige oder
noch neuere negative Evidenz sperrt. Der Consumer validiert gespeicherte
Normalisierungen erneut: Alte fehlerhafte Teilnegativ-Derivationen erfordern
eine explizite neue Ableitung aus unveränderten Originalen mit unveränderten
Quell-/Qualitätszeiten. `evaluate.py --actual-captures` lehnt gleichzeitig
nichtleere Inline-`actuals` ab, statt Qualitätsinvalidierungen an ihnen
vorbeizulassen. Ablauf/Formate: [Aufnahmeleitfaden](../entwicklung/benchmark-aufnahme.md).

`core/evaluation.py` bewertet archivierte statt neu rekonstruierte Prognosen auf identischen Fenstern/Cutoffs. Gemeinsamer Lead geht vom Cutoff bis Fenstermitte, Issuezeiten wählen nur zulässige Snapshots. Ganze gemessene Istintervalle bleiben ungeschnitten, Prognosemittel zuschneidbar, fehlende Werte niemals Null. `interval_task_identity=[cutoff,inverter_id,start,end]`: Intervallzählung/-energie ist Taskexposition, dauergewichtet, keine unabhängige Stichprobe/einmalige Erzeugung.

Je Stratum/Referenz liefern nur vollständige geplante Origins eines Zieltags mittleren Fehler/eine Stimme; Gesamtquote ist das Minimum. `statistical_validation.py` resampelt alle Strata/Referenzen desselben Tages gemeinsam. Familienkonfidenz, Bonferroni, Seed/Resamples versioniert; keine Ersatzaussage bei fehlenden Strata/gescheitertem deskriptivem Gate. [Vorabkriterien/Reviewaudit](../entwicklung/validierung.md) und Testdatenfluss sind keine Feldgüte; fairer prospektiver Vergleich bleibt nötig.

Die deskriptive Mindesthistorie je Stufen-/Horizontstratum zählt dieselbe
vollständige Tagesmenge wie die Tagesgewinnquote: Sämtliche geplanten Origins
des Tages müssen vollständig gepaart sein. Bei weniger als 30 solchen Tagen
sperren Bereitschaft und Tagesgewinnprüfung auch ohne Bootstrap; Tage mit nur
einem erfolgreichen Teil der geplanten Origins erhöhen diesen Nenner nicht.

Energie-Horizontwerte (`scores.*.by_horizon.*.energy`) und Stratumwerte
(`strata.*.scores`) für die 5-%-/2-%-Gates verwenden genau dieselben vollständigen
Tagesgruppen. `count` zählt vollständige Stufen-/Horizont-/Zieltaggruppen; jeder
Tag hat gleiches Gewicht und seine Origins gleiche Anteile. MAE und Bias mitteln
absolute beziehungsweise vorzeichenbehaftete Originfehler zunächst je Tag.
RMSE zieht die Wurzel erst nach dem Mittel der je Tag gemittelten quadrierten
Originfehler. Die Policyfelder `energy_gate_count_scope`,
`energy_gate_weighting` und `energy_gate_rmse` benennen diesen Vertrag.
`energy_pairs`, Missingness und deskriptive Einzel-Origin-/Intervallwerte
bleiben vollständig erhalten. Numerische Gateschwellen und Bootstrapverfahren
bleiben unverändert.


## Abregelungsprüfung und Bestandsdaten ab 0.2.11

Neue Messintervalle mit konfiguriertem Abregelungssignal tragen den Zeilenmarker
`curtailment_measurement_contract=non-restored-control-v1`. Nur echte, nicht
wiederhergestellte `off`-Zustände sind freigegeben. Ein unbekannter/aktiver Zustand
invalidiert den Anker; nach Freigabe liefert erst das zweite Originalzählerereignis
wieder ein Delta. Zeilen mit unterschiedlichem Vertragsmarker werden nicht koalesziert.

Alte Intervalle werden innerhalb der bisherigen Provenienz-/Aufbewahrungsgrenzen
weitergenutzt und nicht nachträglich als geprüft markiert. Der Meterdiagnosezähler
`legacy_curtailment_intervals` weist die technisch nicht belegte alte Kontrollprovenienz
aus. Ihre Nutzung verlangt Betreiberqualifikation. Eine Betreiberbestätigung
ist kein nachträglicher technischer Signal- oder physikalischer Nachweis.
Archivbaselines und echte Tagesanfangsprognosen bleiben davon unabhängig erhalten.
