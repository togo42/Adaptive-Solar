# MTG-Eingangskorrektur für getrenntes AC-/DC-Schattenlernen

Stand: 10.11.2026. Lokaler opt-in-Build 0.2.25 auf Basis 0.2.24, kein neuer
Marketplace-Release. Installation und
frischer Laufzeitnachweis werden separat protokolliert. Kein allgemeiner
Genauigkeitsvorsprung und keine statistische Prognoseabnahme aus Tests ableitbar.
Der [Satelliten-Nowcast](../archiv/satelliten-nowcast-shadow.md) bleibt getrennt
und wird nicht durch diesen Schalter produktiv aktiviert.

## 1. Kleine Änderung, unveränderte Messgrenze

Nur die zusätzliche Schattenaufnahme erhält korrigierte lokale GHI. Der echte
Rohsensor, dessen Verbraucher und der bestehende lokale GHI-Nowcast bleiben
unverändert. Dieselbe korrigierte GHI erreicht **Clearness-Gate und P0/P1**.
Die eingefrorene Politik ist ausschließlich
`only::dwd_sis_europe_africa_v4.gated`: Amplitude **4.0**, Decay **0.104**, Fit bis
einschließlich **10.10.2026**, ursprüngliche Höhenstützung
2.211770911582461–47.32229808103299°. Es findet kein Onlinefit und keine Auswahl
nach PV-Testfehlern statt:

```text
f_direct = min(1, max(0, direct_horizontal / GHI_satellite))
GHI_korr = min(3 * GHI_roh,
               GHI_roh * (1 + 4 * f_direct * exp(-0.104 * Sonnenhöhe)))
```

`Sonnenhöhe` ist in **Grad** einzusetzen. Die Formel wird nur innerhalb der
oben genannten geschlossenen Höhenstützung angewendet; außerhalb entsteht keine
MTG-Lernprobe. Der unveränderte Observation-Vertrag erlaubt GHI bis 1600 W/m².
Überschreitet der unverändert berechnete Korrekturkandidat diese Grenze, wird die
Probe mit `corrected_ghi_outside_observation_contract` verworfen – **kein
Clipping und keine Erweiterung des Modells**. `correction_candidate_w_m2` hält
den berechneten Wert fest, `corrected_ghi_w_m2=null` dessen Nichtverwendung.
RAW-Forecast und getrennte OUTPUT-RAW-Kontrolle gehen dadurch nicht verloren.

Die bestehenden Aufnahmegates bleiben: Höhe ≥10°, Haurwitz ≥50 W/m²,
Clearness ≥0,6, frische nicht restaurierte GHI/Leistung, Paarabstand ≤5 Minuten,
gültige ungedrosselte Messung, ausreichender Direktanteil und Abstand zur Kappe.
Die erste qualifizierte Probe je UTC-Viertelstunde bleibt unverändert. Freigabe
erst nach fünf Viertelstunden an zwei UTC-Tagen, Tagesmedian-MAD ≤0,15,
45-Tage-Alterung, 24 Proben/64 Freigabeänderungen und Driftlimit bleiben erhalten.
Keine hypothetischen Offline-Endtabellen werden nach HA importiert.

MTG lernt aus **punktuellen frischen Leistungs-/GHI-Paaren**, nicht aus
lückenlosen Stunden oder Tagen. Ein Ausfall von 60 oder 120 Sekunden betrifft
die währenddessen fehlenden Aufnahmeversuche; anschließend kann ein neues
gültiges frisches Paar wieder aufgenommen werden. Ein bereits freigegebenes
Profil bleibt nach seinen normalen Altersregeln nutzbar. Der allgemeine
Energie-Teilsupport mit 92 % Abdeckung/288 Sekunden Innenlückengrenze ist davon
getrennt; diese Recoverypräzisierung lockert keine Zahlen- oder Frischegates.

Für jede ausgewählte AC- oder DC-Stufe ist ausdrücklich **echte Ausgangsleistung
in W** zu binden, passend zur kumulativen Ausgangsenergie in kWh an derselben
Messgrenze: `ac_inverter_output` beziehungsweise `dc_charge_controller_output`.
Ein PV-Eingangsleistungssensor, Netzsaldo oder Batteriefluss ist kein Ersatz.
Der neue Pfad kann eine bereits vorhandene Ausgangsentität verwenden, ohne den
alten globalen `power_entity_id` umzubinden. Die konfigurierte AC-/DC-Physik,
Effizienz und gemeinsame Ausgangskappe bleiben maßgeblich; aus einer AC-Stufe
wird durch MTG keine DC-Stufe.

Aktivierte Optionen dürfen keine bereits als Leistung/Energie einer anderen
Stufe oder als Umwelt-, Kontroll- oder Gültigkeitsquelle bekannte Entität als
MTG-Ausgangsleistung verwenden. Die eigene Ausgangsleistung bleibt zulässig.
Das erkennt deklarierte Rollenkonflikte innerhalb der übergebenen `SiteConfig`,
bescheinigt aber nicht die physische Herkunft beliebiger neuer Sensoren und
verbietet nicht grundsätzlich unabhängige Vergleichseinträge mit gleicher
Messquelle. Ein deaktivierter Altbezug kann erhalten bleiben, muss vor erneuter
Aktivierung aber dieselben Prüfungen bestehen.

## 2. Einschalten und Rückweg

Im Standortdialog ist `mtg_shade` eine **separate Eintragsoption**, kein Feld
von `SiteConfig`. Standard `{}` bedeutet aus. Beispiel mit fiktiven Kennungen:

```json
{
  "enabled": true,
  "inverter_id": "output",
  "power_entity_id": "sensor.output_power",
  "satellite_path": "adaptive_solar_inputs/mtg-latest.json"
}
```

Pro Eintrag ist genau eine vorhandene AC- oder DC-Ausgangsstufe mit Energie-
und lokaler GHI-Bindung auszuwählen. Mehrere Einträge können unabhängig aktiviert
werden: Jeder hat seine eigenen gebundenen Tabellen und Ausgangsmessgrenzen.
Mehrere Solarflächen/Strings an einem gemeinsam gemessenen Wechselrichter oder
Regler lernen weiterhin ein gemeinsames Stufenprofil, keine aus Summenleistung
erfundenen stringindividuellen Schattenfaktoren. Der Pfad liegt relativ zum HA-Konfigurationsverzeichnis unter
`adaptive_solar_inputs/`; keine URL oder Pfadtraversierung. Nur der vom nativen
HA-Aufrufer ausdrücklich übergebene `hass.config.config_dir` darf selbst ein
Installationsalias sein: dieser Root wird strikt kanonisiert, **nicht** der
relative Inputsuffix. Symlinks innerhalb von `adaptive_solar_inputs/` und auf
der Zieldatei bleiben verboten. Standalone-Leser ohne ausdrücklich vertrauten
Konfigurationsroot behalten die strikte Prüfung aller Pfadvorfahren.

**Abschalten:** Dasselbe Objekt mit `"enabled": false` über den Optionsdialog
speichern. Nur dieser Eintrag wird neu geladen. Der alte RAW-Pfad einschließlich
seines erhaltenen Lernstands wird wieder maßgeblich; die MTG-Tabellen werden
nicht in RAW importiert. Ein späteres erneutes Aktivieren kann den separat
gebundenen MTG-Stand wieder lesen. Vor einem Code-Rollback Komponentenbytes und
Option sichern; keine Integration löschen, keine Stores direkt editieren.

## 3. Drei getrennte Tabellen und ehrlicher Prognosevergleich

Die bestehende `beam_shade_v1`-Tabelle und ihre Lernfeatures laufen auf dem
unveränderten RAW-Pfad weiter. Ein zusätzlicher fester Store
`adaptive_solar.<entry_id>.mtg_shade_v1` hält ausschließlich zwei **kalt beginnende**,
gebundene Tabellen: OUTPUT-RAW-Kontrolle und OUTPUT-MTG. Bindung an Standort,
Ausgangsentität, Quellenpfad und Modellvertrag; beschädigte/abweichende Daten
bleiben schreibgeschützt erhalten. Keine Hash-Storevermehrung.

Ein Bindungswechsel meldet `binding_mismatch_preserved_read_only`: Im Speicher
beginnen beide Siblingtabellen kalt, die vorhandene Datei bleibt auch nach
erfolgreichem Setup, verzögertem Speichern und Schließen bytegleich. Unter der
abweichenden Bindung werden neue Proben nur flüchtig geführt; es gibt keine
automatische Migration oder Freigabe zum Überschreiben. Abschalten und späteres
Zurückschalten zur ursprünglichen Bindung können den alten Stand wieder laden.
Auch ein beschädigter aktueller RAW-Schattenpayload im passenden `history_v2`
sperrt das Überschreiben des Primary, statt eine leere Tabelle zurückzuschreiben.
Fehlende Tabellen und der ausgewiesene Legacy-Kaltstart bleiben davon getrennt.

Bei aktivierter Option verwendet die ausgewählte Stufe das MTG-Profil dauerhaft
nach dessen normalen Alters-/Freigaberegeln. Ein kurzfristiger Satellitenausfall
oder die Nacht löscht **kein gelerntes Profil**. Auf dieser Stufe sind im MVP
Residualmodell und Leistungs-Nowcast bewusst nicht auf die neue Schattenbaseline
übertragen. Der lokale GHI-Nowcast bleibt aktiv. Andere Stufen behalten ihren
bisherigen operativen Pfad. Diese Änderung der aktiven Baseline ist sichtbar,
nicht als reine Diagnose getarnt.

Der Qualitätsstatus der gewählten Stufe heißt bei erfolgreicher Anwendung
`mtg_profile`, nicht `physics`-Rückfall. Zusammen mit regulär angewandten
Residualpfaden anderer Stufen lautet die Anwendung `residual_mtg_profile`
und bei vollständiger Abdeckung/gültigen Eingaben der Qualitätswert `complete`.
Echte Teilabdeckung, eingeschränkte Eingaben und Rückfälle bleiben sichtbar.
Im Lernattribut steht für die gewählte Stufe `state=mtg_profile` und
`raw_fit_applied=false`; der unveränderte RAW-Fit ist separat unter `raw_fit`
diagnostisch sichtbar. Er erscheint nicht als aktive Validierungsstützung der
veröffentlichten MTG-Kurve. Beim unerwarteten MTG-Fehlerfallback bleibt dagegen
der tatsächlich verwendete RAW-Lernstatus maßgeblich.

Der optionale RAW-`early_bias`-Shadow ist für die ausgewählte Stufe während
aktiviertem MTG ausdrücklich ausgesetzt, auch im einzelnen RAW-Fehlerfallback.
Seine RAW-Fitbasis ist nicht für die neue MTG-Baseline qualifiziert. Status und
Originalexport nennen den Ausschluss unter `excluded_inverters`; der tägliche
Vergleichsarm bleibt für diese Stufe fehlend statt eine RAW-Kandidatenkurve mit
der operativen MTG-Kurve als Paar auszugeben. Andere Stufen und ausgeschaltetes
MTG behalten ihren bisherigen Shadow. Die drei eigenen MTG-Kontrollarme bleiben
unverändert; es werden keine RAW-Residuals oder Biasmodelle auf MTG übertragen.

Die GHI-Definitionen haben bewusst verschiedene Aufgaben: korrigierte GHI nur
für die momentane Transmissionsaufnahme (Clearness und P0/P1), unveränderte
lokale Roh-GHI für den zeitlich abklingenden operativen GHI-Nowcast. Die
Satellitenkorrektur wird **nicht** nochmals als Gain an die Forecastengine
übergeben. Alle drei Vergleichsarme erhalten identische rohe Umweltbeobachtungen;
sie unterscheiden sich nur in ihrer Schattentabelle. Das belegt Isolation,
nicht die Güte dieser Kombination: eine mögliche Verzerrung aus lokalem
GHI-Nowcast und dauerhaftem Profil bleibt empirisch zu prüfen. Eine zweite
Korrektur, Deaktivierung des GHI-Nowcasts oder ein neuer Fit wird daraus nicht
stillschweigend abgeleitet.

Scheitert der optionale MTG-Rechenschritt unerwartet, bleibt der bereits
berechnete originale RAW-Forecast erhalten (`original_raw_error_fallback`,
`mtg_step_failed`). Teilweise bearbeitete MTG-Tabellen werden nicht übernommen;
der Export markiert den Ausfall mit leerem `arms` statt erfundenen Kurven.
Status/Log nennen ausschließlich den Fehlertyp, keinen privaten Exceptiontext.

Jeder erfolgreich berechnete MTG-Originalexport enthält unter `mtg_shade.arms`
drei echte Enginekurven auf
identischem Wetter und identischen Umweltbeobachtungen, ohne Residual- und
Power-Nowcast: `no_profile`, `output_raw`, `output_mtg`. Dazu gehören die **am
jeweiligen Ausgabeorigin eingefrorenen** Tabellen, Fenster und Lernentscheidungen.
Der ursprüngliche operative RAW-Gesamtforecast ist zusätzlich `raw_result`.
Der bisherige Vollreplayer lehnt aktive MTG-Payloads ausdrücklich ab: Der RAW-
Checkpoint darf nicht versehentlich die neue operative MTG-Ausgabe bestätigen.
Die eingefrorenen Arme sind für Monitoring lesbar; eine vollständige neue
kausale MTG-Replayabnahme wird damit nicht behauptet.

Der separate Schattenreplayer prüft dagegen weiterhin die ursprüngliche
RAW-Lernkette aller Stufen. Bei MTG-Exporten vergleicht er ausdrücklich nur
`mtg_shade.raw_result` gegen den RAW-Checkpoint; fehlt dieser, wird kein anderer
Arm als Ersatz genommen. Schritt und Zusammenfassung tragen
`curve_scope=original_raw_checkpoint_only` und
`published_mtg_replay=not_evaluated`. Seine NWP-Schattenkandidaten sind keine
MTG-Arme. Der optionale Support-/Residualvergleich weist ausgewählte MTG-Exporte
und bekannte deklarierte RAW-/MTG-Konflikte in manuell eingefrorenen Inputs
vollständig vor jedem Fit zurück. Er paart keine operative MTG-Baseline mit
RAW-Fitdaten. [Replaygrenzen und Regressionen](../entwicklung/mtg-r5-replay-pruefung.md).

Neue Tagesbeginnwerte binden zusätzlich die **beim Issue angewandte** MTG-Phase,
Option, Stufenkennung, Modell-SHA und separate Bindung in ihre Provenienz.
Historische unmarkierte Werte bleiben unmarkiert, auch nach Optionswechsel oder
Restore; keine Rekonstruktion aus heutigen Einstellungen. Details zum neuen
Vergleichs-/Restorevertrag: [MTG-Tagesprovenienz](mtg-tagesprovenienz.md).

## 4. Zellzeit, Empfang und Ausfälle

Die HA-Integration führt **keine neue Satellitenabfrage** aus. Sie liest die
normalisierte Datei im Executor: maximal 256 KiB und 288 native Zehnminutenzellen.
Standort, Einheiten, Zahlenwerte, Zellende und tatsächlicher Empfang werden
geprüft; das Zellende und der Empfang dürfen jeweils höchstens **30 Minuten**
alt sein. Die am GHI-Bericht verwendete Zelle muss bereits abgeschlossen sein.
Empfangszeiten werden beim Kopieren nicht erneuert.

Aus der **neuesten Antwort** wird die letzte vollständige abgeschlossene Zelle
verwendet; erwartete noch fehlende Tailzellen bleiben als Anzahl/Ende sichtbar.
Das ist kein Rückgriff auf einen älteren erfolgreichen Abruf. Ein neuer
fehlgeschlagener Versuch ersetzt die Erfolgsdatei und sperrt MTG-Aufnahmen.
Ein HA-only-Capture mit `not_due` ist dagegen kein neuer Satellitenversuch.

Bei fehlendem geeigneten MTG-Eingang wird zunächst höchstens **30 Minuten**
Roh-GHI-Fallback als getrennte OUTPUT-RAW-Lernkontrolle diagnostiziert; danach
`mtg_learning_paused`. Dieser Beginn wird gegen Neustartverlängerung persistiert.
RAW-Kontrolle und korrigierte Tabelle werden niemals vermischt; fehlende GHI
erzeugt auch im Fallback keine Probe. Das bereits gelernte MTG-Profil bleibt
unabhängig davon nach seinen langfristigen Regeln verwendbar.

## 5. Bestehenden Collector anschließen, statt doppelt abzufragen

`scripts/publish_mtg_shade_input.py --capture … --output …` entfernt aus einem
persistierten hashgeprüften `irradiance-live-capture-v1` alle HA-States,
Credentials und Rohbodydaten. Zell-/Empfangszeiten, fehlende Komponenten und
Fehlversuche bleiben erhalten. Eingabearchive werden nicht geändert.

Für den Dauerbetrieb kann `scripts/collect_mtg_shade.py` einen ausdrücklich
angegebenen vorhandenen Studiencollector mit **fünf vollständigen Dateihashes**
weiterverwenden. Er **ersetzt** dessen 48-Stunden-Pilotprozess. Vor dem Start
den bisherigen Prozess beenden; nie beide parallel aktivieren. `--continuous`
muss ausdrücklich gesetzt sein, alternativ genau ein Versuch mit `--once`.
Der Runner hat keinen versteckten 48-Stunden-Ablauf; Archivgrößen- und
Freiplatzgrenzen des vorhandenen Readers bleiben strikt. Ein schlanker neuer
Produktionsarchiveingang erhält die alten versiegelten Pilotoriginale.
Die Satellitenuhr wird am tatsächlichen Beginn des Versuchs verankert, nicht am
späteren Antwortende: Bei 300 Sekunden HA- und 600 Sekunden Satellitenintervall
wird die Satellitenabfrage auch mit Antwortlatenz jeden zweiten regulären Poll
fällig, statt unbemerkt auf 900 Sekunden zu rutschen. Fehlversuche zählen ebenso;
kein Zusatzretry, keine parallele Abfrage oder Änderung der echten Empfangszeiten.

```bash
.venv/bin/python scripts/collect_mtg_shade.py \
  --collector-checkout /path/to/existing-collector \
  --collector-manifest data/collector-pins.json \
  --config data/mtg-collector.json --archive data/mtg-archive \
  --handoff-output data/mtg-latest.json --continuous
```

Das Pinobjekt ordnet `collect_irradiance_live.py`, `collect_irradiance.py`,
`collect_irradiance_sources.py`, `irradiance_common.py`, `replay_paths.py`
jeweils ihrem SHA256 zu. Die vorhandene Credential-/Konfigurationsstruktur
des Collectors wird weiterverwendet, nicht neu erfunden. Optional kann
`--handoff-ssh user@existing-host` mittels bereits eingerichteter Schlüssel und
strikter Hostprüfung ausschließlich die feste HA-Eingabedatei atomar übertragen.
Keine automatische Einrichtung von Zugangsdaten, kein Hostkey-Akzeptieren.

Die öffentliche SSH-Publishervorlage kanonisiert ausschließlich den festen,
vom Betreiber eingerichteten `/config`-Root. Ein legitimer SSH-App-Rootalias
wird damit unterstützt; Suffix `adaptive_solar_inputs`, Zieldatei und ihre
kanonischen Vorfahren bleiben symlinkfrei, sämtliche Datei-/Größen-/Schema-/
Atomic-/Readbackgates erhalten. Der optionale direkte Push ist Best-Effort:
Ein Transferfehler wird gezählt und protokolliert; ein späterer regulärer Poll
kann dieselbe lokal veröffentlichte Datei auch ohne neuen Satellitenversuch
erneut übertragen. Ein laufender Collector allein belegt weder aktuelle
Quellenaufnahme noch erfolgreiche Zustellung. Ein enger privater Adapter kann
zusätzlich den erwarteten kanonischen Zielroot fest binden. Keine allgemeine Symlinkerlaubnis,
kein Dockerzugriff oder Abschalten eines App-Schutzmodus als Ausweg.
Die HA-Leserprüfung erhält ihren vertrauten Root dagegen direkt aus
`hass.config.config_dir`, nicht aus der Mountansicht einer anderen App.

Fehlt dem Collectorhost bereits eingerichteter SSH-Zugang zu HA, **keinen neuen
Rootzugang erfinden**. Der reine Dateihelfer `scripts/relay_mtg_shade_input.py`
kann über zwei bestehende Zugänge die normalisierte Datei weiterreichen. Er
fragt weder Satelliten noch HA-States ab. Ein Fehler beim **Quellabruf oder dessen
Validierung** erzeugt lokal `handoff_transport_error`, mit `received_at=null` und
getrenntem tatsächlichen `observed_failure_at`; er erfindet keinen Satellitenempfang.
Dieser Fehler ersetzt den Erfolg auf HA nur, wenn auch lokale Veröffentlichung
und anschließender **Zieltransfer** gelingen. Bei ausgefallenem Zieltransport
kann sowohl beim Relay als auch beim direkten Push die bisherige HA-Datei stehen
bleiben. Über denselben unerreichbaren SSH-Weg lässt sich ihre sofortige Ersetzung
nicht garantieren. Scheitert die Rückbestätigung, kann die atomare Ersetzung
bereits erfolgt sein: Der Ausgang bleibt unbestätigt, nicht nachweislich ungeschrieben.
Die ursprünglichen Satellitenreceipts bleiben auch bei wiederholtem Transfer gleich.
Der Relayhost prüft Struktur, Standort und innere Zell-/Empfangskonsistenz,
entscheidet aber nicht über die Verfügbarkeit anhand seiner eigenen Uhr.
Eine intern gültige, dort noch zukünftige Receipt wird unverändert weitergereicht,
nicht zum synthetischen Transportfehler umgeschrieben. Erst HA prüft sie gegen
seine Uhr; bis zum tatsächlichen Empfangszeitpunkt bleibt sie dort unverfügbar.
Es gibt keine neue Zukunftstoleranz und keine künstlich aktualisierte Frische.
Unlesbare oder inkonsistente Eingaben bleiben explizite Relayfehler.

Ein erfolgreicher Dateiabruf ist umgekehrt kein Nachweis eines gesunden Collectors:
Auch nach dessen Stopp oder einem Fehler vor lokaler Veröffentlichung kann eine
alte Datei noch lesbar sein. HA erhält durch erneute Zustellung keine neue Frische.
Es gelten weiter die unveränderten Grenzen von höchstens 30 Minuten für die
ursprüngliche Receipt und das vollständige Zellenende sowie der Zeitbezug der
ausgewerteten GHI-Probe. Die verbleibende Nutzbarkeit beginnt nicht beim
Transferfehler neu. Ein noch zulässiger zurückgebliebener Erfolg kann bei sonst
erfüllten Gates die erste unveränderliche Viertelstundenprobe liefern; eine
spätere Fehlerzustellung schreibt diese nicht rückwirkend um. Es gibt keinen
neuen Lernfilter, Retry oder Watchdog. Die [R6-Transportprüfung](../entwicklung/mtg-r6-transferpruefung.md)
grenzt Quell-/Zielausfall und unbestätigte Zustellung mit lokalen Verhaltenstests ab.

Einen freigegebenen lokalen Dienst beaufsichtigen lassen. Status, Alter,
Archivwachstum und verbleibenden Platz beobachten; ein Kapazitätsstopp bleibt
sichtbar und erlaubt weder Löschen alter Studien noch unbegrenzte Retention.
Die vorhandene HA-Originalarchivaufnahme muss die drei Arme tatsächlich abholen;
eine laufende 48-Stunden-Aufnahme wird nicht als Dauerbetrieb ausgegeben.

Die Vorlagen `deploy/adaptive-solar-mtg.service` und
`deploy/adaptive-solar-mtg-relay.{service,timer}` sind ausdrücklich getrennte
Collector-/Dateirelayrollen. Erstere ersetzt den Piloten am Archivhost, letztere
läuft nur auf dem Rechner mit den schon vorhandenen beiden SSH-Zugängen.
`relay.env` enthält ausschließlich `MTG_SOURCE_SSH`, `MTG_SOURCE_PATH`,
`MTG_TARGET_SSH`, keine Tokens. Pfade/Interpreter vor Installation an den
geprüften Hostbestand anpassen. Die Relaykadenz ist UTC-basiert, verändert aber
keinen Empfangscutoff. Der Collector bleibt bei seiner festen Satellitenkadenz.

## 6. Kompakte Beobachtung und Grenzen

`learning.<Stufe>.mtg_shade` zeigt aktive Option/Phase, separate Lernphase,
Speicherstatus, Roh-/Korrektur-GHI, Zell-/Empfangszeiten, Alter, fehlenden Tail und
Fensterstatus. `configuration.scope=single_output_shade_learning`, `output_type`
und `measurement_boundary` bezeichnen die gewählte AC-/DC-Ausgangsstufe.
Es bleibt wie `learning` vom normalen Recorder ausgeschlossen.
Der private Originalexport archiviert die Entscheidungen einschließlich
abgelehnter Aufnahmen und die drei vollständigen eingefrorenen Arme.

Der herunterladbare HA-Diagnosebericht entfernt dagegen Quellenentitäten,
`configuration` und `satellite_path` rekursiv aus seiner Lernansicht. Der
operative Sensorattributblock und der ausdrücklich private Originalexport
bleiben unverändert; der Diagnose-Download ist kein Quellenzuordnungsbackup.

`shade_learning.step_sequence` zählt ausgewertete Versuche, nicht nur erfolgreich
archivierte Ausgaben. Fehlende Exporte durch Serialisierung, Queue-/Diskfehler
oder abgebrochene Berechnungen bleiben absichtlich als Lücke der Sitzungskette
erkennbar. Kein Zurückrollen auf die letzte archivierte ID, das eine vollständige
Episode vortäuschen würde; der strikte Replayer muss solche Lücken ablehnen.
Die tägliche Vergleichsaufnahme behält unabhängig davon den ersten echten
Versuch ab 18 Uhr einschließlich Ausfällen; spätere Erfolge ersetzen ihn nicht
(siehe [Capturepolitik](model-comparison-archive.md#feste-capturepolitik-und-brauchbare-aufbewahrung)).

`scripts/monitor_mtg_shade.py` liest vorhandene hashgeprüfte Forecastoriginale
und einen expliziten nativen Messintervallexport. Ein fester Plan hat Schema
`mtg-shade-monitor-plan-v1`, `as_of` und `tasks` mit `cutoff`, `start`, `end`,
`inverter_id` und `history_fingerprint`; beispielsweise Morgen- und Resttagaufgaben
zu vorher festgelegten Origins. Der Fingerprint ist die vorab eingefrorene
physische Identität aus `config_fingerprints(SiteConfig)[1]`, einschließlich
Standort, Ausgangsstufe und Messquellen. Aufgaben verschiedener Entries tragen
jeweils ihre eigene erwartete Identität. Neuester empfangener Forecast je Cutoff
zählt; ein jüngerer Standort-/Messquellenwiderspruch erlaubt keinen älteren Ersatz.
Die Auswahl gilt zuerst für die gesamte gewählte Quelle, erst danach wird die
Stufenexistenz geprüft. Eine inzwischen entfernte, umbenannte oder gar nicht
vorhandene Zielstufe bleibt als `latest_forecast_has_no_target_stage` ungepaart;
sie darf keinen älteren Forecast mit passender Kennung wieder sichtbar machen.

```bash
.venv/bin/python scripts/monitor_mtg_shade.py data/mtg-monitor-plan.json \
  --forecast-originals data/frozen-export/originals --source example_source \
  --measurements data/native-intervals.json --output artifacts/mtg-monitor.json
```

Der Messinput enthält `captured_at` und originale `intervals`; `observed_at`
und native `measurement_parts` bleiben erhalten. Gemeldet werden je Aufgabe
Abdeckung/Fehlzeit, ganze gemessene Energie, Energie-Bias, Leistungs-MAE/RMSE auf
nativen Stückmitteln, gefrorene Fenster/Faktoren und Aufnahmeentscheidungen.
Für jedes **ganze native Messdelta** wird zunächst die Prognoseenergie über
dessen vollständige Dauer integriert. Erst das daraus berechnete Prognosemittel
wird mit dem gemessenen Deltamittel verglichen; dieser Fehler zählt genau einmal
mit der vollständigen Messdauer. Prognosezellgrenzen erzeugen keine gemessenen
Teilwerte. Gegenläufige Fehler verschiedener tatsächlicher Messdeltas bleiben
in MAE/RMSE erhalten; fehlender Forecastsupport lässt das ganze Delta ungepaart.
Die gemeinsame Schnittmenge wird **über alle drei Arme je Originaldelta**
bestimmt. Eine Lücke in einem Arm entfernt nur dieses ganze Delta aus allen
drei Scores; gültige andere Deltas bleiben erhalten. Unter den ursprünglich
zulässigen Messblöcken entscheidet die tatsächlich gemeinsame Dauer, bei
Gleichstand der frühere gemeinsame Support, niemals der Fehlerwert. Ein großer
unprognostizierter Block verdeckt damit keinen kleineren vollständig gemeinsamen.
Auswahl, Vollständigkeit und Fehlzeit werden mit exakten Zeitdifferenzen
bestimmt; erst die ausgegebenen Sekunden werden in Dezimalwerte umgerechnet.
Forecastlücken zerlegen keine Messenergie und erfinden keine neue Messkontinuität;
verbleibende Inseln innerhalb desselben belegten Messblocks bleiben deskriptiv
nutzbar. Deckung, Randverluste und maximale Innenlücke der Primärmarkierung
werden auf diesem **verbleibenden** Support erneut geprüft.

`forecast_unpaired_deltas`, `forecast_unpaired_seconds`, `forecast_unpaired_kwh`
und `forecast_missing_by_arm` benennen die Forecastfehlmengen nach Messindex-
Entdoppelung, nur unter den bereits quellen-, konflikt- und plausibilitätsgeprüften
ganzen Deltas. Ein Delta mit Lücken in mehreren Armen zählt insgesamt einmal;
die Armzähler überlappen. `unselected_common_seconds` benennt gegebenenfalls
weitere gemeinsame Stücke außerhalb des nach bestehender Messblockpolitik
ausgewählten Blocks. Originalaufgabe und Plannenner bleiben unverändert.

Der native Producer serialisiert jeden MTG-Arm bereits ausschließlich für seine
Zielstufe; echte `ForecastPoint`-Originale tragen dafür `inverter_id`. Der Monitor
verlangt diese explizite gültige Kennung und filtert **vor** Kurvenprüfung und
Integration auf die Aufgabenstufe. Fremde Stufen dürfen weder überlappen noch
eine Ziellücke schließen; `foreign_arm_points` zählt die ausgeschlossenen Zellen.
Fehlende/untypisierte Kennungen und widersprüchliche explizite Metadaten-IDs
werden abgewiesen. Tabellen dürfen nur die Zielstufe führen. Fenster und
Aufnahmeentscheidungen bleiben unveränderte, vom Producer unter dem Arm
gespeicherte Einzelstufenmetadaten; ihnen werden keine fehlenden IDs erfunden.
Der separate mehrstufige `raw_result`-Checkpoint liefert keinen Armsupport.

Vor Bewertung wird die erwartete physische Identität mit der eingefrorenen
Forecastkonfiguration verglichen. Jedes verwendete Messdelta benötigt seine
originale `source_binding` mit `schema=1`, `energy_entity_id`, `config_sha256`
und `producer_sha256`, passend zur exakten Forecastkonfiguration und deren
`software.source_sha256`. Widersprüchliche oder fehlende Pins werden nicht
nachgetragen: die betroffenen ganzen Deltas bleiben ausgeschlossen, unabhängige
passende Stücke weiterhin nutzbar. `measurement_identity_counts` und
`measurement_identity_reasons` zeigen diese Fehlmengen nach Expansion, vor
Indexentdoppelung und nur für bis `as_of` verfügbare, das Ziel schneidende Rows.
Fehlende Plan-/Forecastidentität beziehungsweise ausschließlich unbekannte
Messbindungen bleiben als `unknown_*` ungepaart sichtbar; bekannte Widersprüche
als `contradictory_*`. Alte Pläne ohne erwarteten Fingerprint liefern deshalb
keine stillschweigend identitätsgeprüften Scores. Die Pins sind Byte-/Zuordnungs-
nachweise, keine physische Quellenzertifizierung oder neue Qualitätsfreigabe.

Jedes verfügbare, identitätsgebundene **ganze expandierte Messdelta** muss außerdem
die bekannte Ausgangskappe der Forecastkonfiguration einschließlich der bisherigen
110-%-Toleranz einhalten: `E_kWh <= output_cap_w * 1.1 * Dauer_s / 3600000`.
Das gilt für AC und DC, einzelne Zeilen ohne `measurement_parts` sowie jedes
Originalstück einer zusammengefassten Zeile. Ein plausibles Gesamtmittel kann
kein überhohes Teilstück verdecken. Überhohe Deltas werden vollständig ausgeschlossen,
niemals gekappt; `measurement_energy_rejections` und
`energy_above_bound_output_cap` weisen sie aus. Rohdaten bleiben unverändert.
Ursprüngliche Messkonflikte bleiben auch nach diesem Ausschluss wirksam, damit
eine ungültige Revision keinen älteren gültigen Wert rettet. Nichtendliche,
negative oder boolesche Energiewerte bleiben ungültige Eingaben ohne Scores.

Teilunterstützung heißt ausdrücklich `partial_support`, niemals vollständig.
Kurze Lücken entfernen weder den übrigen Tag noch dessen andere Origins;
Gewinne, Verluste und Gleichstände werden symmetrisch berichtet. Die primäre
Supportmarkierung verlangt mindestens 30 Minuten ursprüngliche Zieldauer,
≥92 % Support, höchstens 180 Sekunden je Rand und maximal 288 Sekunden je
innerer Einzellücke. Der gemeinsame Messindex entfernt erst später beobachtete
Stücke vor der Auswahl; die bestehende Blockbildung erzwingt die Innenlückengrenze.
`support_groups.complete`, `.primary` und `.partial` berichten getrennte Nenner,
symmetrische Vergleiche und Energie-MAE/RMSE/Bias sowie dauergewichtete Fehler
nativer Stückmittel. `complete` und `partial` zerlegen die gepaarten Aufgaben;
`primary` überlappt beide und darf nicht dazuaddiert werden. Aufgaben sind
gleichgewichtete deskriptive Expositionen, keine unabhängigen Zieltage.
Dies ist eine native Ganzdelta-Diagnose, keine zusätzliche Quellenzertifizierung.

Die zwei bedingten Offline-Morgenvergleiche sind ein praktischer Hinweis, keine
Live-Garantie. Der technische Start benötigt keine 30-Tage-Wartefrist; spätere
statistische Prognoseabnahme und der separate Satelliten-Nowcast-Nutzen bleiben
eigene Fragen. Gerade bei einer nächtlichen Aktivierung ist zunächst **keine
neue positive Schattenaufnahme** zu erwarten.
