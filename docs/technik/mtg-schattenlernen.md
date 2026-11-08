# MTG-Eingangskorrektur für getrenntes DC-Schattenlernen

Stand: 08.11.2026. Lokaler opt-in-Build 0.2.25 auf Basis 0.2.24, kein neuer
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

Für die neue DC-Aufnahme ist ausdrücklich **Ausgangsleistung in W** zu binden,
passend zur kumulativen DC-Ausgangsenergie in kWh. Ein PV-Eingangsleistungssensor
ist kein Ersatz. Der neue Pfad kann eine bereits vorhandene Ausgangsentität
verwenden, ohne den alten globalen `power_entity_id` umzubinden.

## 2. Einschalten und Rückweg

Im Standortdialog ist `mtg_shade` eine **separate Eintragsoption**, kein Feld
von `SiteConfig`. Standard `{}` bedeutet aus. Beispiel mit fiktiven Kennungen:

```json
{
  "enabled": true,
  "inverter_id": "dc",
  "power_entity_id": "sensor.dc_output_power",
  "satellite_path": "adaptive_solar_inputs/mtg-latest.json"
}
```

Es ist genau eine vorhandene DC-Stufe mit Energie- und lokaler GHI-Bindung
erforderlich. Der Pfad liegt relativ zum HA-Konfigurationsverzeichnis unter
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

Bei aktivierter Option verwendet die ausgewählte Stufe das MTG-Profil dauerhaft
nach dessen normalen Alters-/Freigaberegeln. Ein kurzfristiger Satellitenausfall
oder die Nacht löscht **kein gelerntes Profil**. Auf dieser Stufe sind im MVP
Residualmodell und Leistungs-Nowcast bewusst nicht auf die neue Schattenbaseline
übertragen. Der lokale GHI-Nowcast bleibt aktiv. Andere Stufen behalten ihren
bisherigen operativen Pfad. Diese Änderung der aktiven Baseline ist sichtbar,
nicht als reine Diagnose getarnt.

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
Atomic-/Readbackgates erhalten. Ein laufender Collector allein belegt noch
keine erfolgreiche Zustellung. Ein enger privater Adapter kann zusätzlich den
erwarteten kanonischen Zielroot fest binden. Keine allgemeine Symlinkerlaubnis,
kein Dockerzugriff oder Abschalten eines App-Schutzmodus als Ausweg.
Die HA-Leserprüfung erhält ihren vertrauten Root dagegen direkt aus
`hass.config.config_dir`, nicht aus der Mountansicht einer anderen App.

Fehlt dem Collectorhost bereits eingerichteter SSH-Zugang zu HA, **keinen neuen
Rootzugang erfinden**. Der reine Dateihelfer `scripts/relay_mtg_shade_input.py`
kann über zwei bestehende Zugänge die normalisierte Datei weiterreichen. Er
fragt weder Satelliten noch HA-States ab. Ein eigener Transportfehler ersetzt
den Erfolg explizit durch `handoff_transport_error`, mit `received_at=null` und
getrenntem tatsächlichen `observed_failure_at`; er erfindet keinen Satellitenempfang.
Die ursprünglichen Satellitenreceipts bleiben auch bei wiederholtem Transfer gleich.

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
Fensterstatus. Es bleibt wie `learning` vom normalen Recorder ausgeschlossen.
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
`inverter_id`; beispielsweise Morgen- und Resttagaufgaben zu vorher festgelegten
Origins. Neuester empfangener Forecast je Cutoff zählt, kein älterer Erfolgsersatz.

```bash
.venv/bin/python scripts/monitor_mtg_shade.py data/mtg-monitor-plan.json \
  --forecast-originals data/frozen-export/originals --source example_source \
  --measurements data/native-intervals.json --output artifacts/mtg-monitor.json
```

Der Messinput enthält `captured_at` und originale `intervals`; `observed_at`
und native `measurement_parts` bleiben erhalten. Gemeldet werden je Aufgabe
Abdeckung/Fehlzeit, ganze gemessene Energie, Energie-Bias, Leistungs-MAE/RMSE auf
nativen Stückmitteln, gefrorene Fenster/Faktoren und Aufnahmeentscheidungen.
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
