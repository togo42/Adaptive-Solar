# MTG-Provenienz eingefrorener Tagesprognosen

Stand: 10.11.2026; lokaler Build 0.2.25, keine produktive oder empirische Abnahme.
Dieser Nachtrag ergänzt die [Tagesbeginnkurve](day-start-curve.md) und den
[MTG-Vertrag](mtg-schattenlernen.md). Physische `SiteConfig`-Fingerprints,
RAW-Trainingsarchive und die Form gespeicherter Tagessummen bleiben unverändert.

## Issuegebundene Metadaten

Ein neu eingefrorener vollständiger Tageswert besitzt in seiner bestehenden
`daily_snapshot_provenance` zusätzlich `mtg_shade` mit genau folgenden Feldern:

| Feld | Vertrag |
| --- | --- |
| `schema` | Ganzzahl `1`, kein Bool |
| `enabled` | Tatsächliche boolesche Eintragsoption des Ausgabelaufs |
| `inverter_id` | Gewählte AC- oder DC-Ausgangsstufe; ausgeschaltet `null` |
| `active_phase` | `output_mtg`, `original_raw_error_fallback` oder ausgeschaltet `disabled` |
| `model_source_sha256` | SHA256 des eingefrorenen MTG-Modellursprungs; ausgeschaltet `null` |
| `binding_sha256` | Separate MTG-Bindung an Schattenkonfiguration, Ausgangssensor, Quellenpfad und Modellvertrag; ausgeschaltet `null` |

Die Phase stammt aus dem tatsächlich veröffentlichten Stufenstatus, nicht aus
einer erfolgreichen Satellitenaufnahme oder RAW-Fitfreigabe. Eine aktivierte
Option mit unerwartetem MTG-Rechenfehler erhält ausdrücklich die RAW-Fehlerphase.
Prüfbare historische Modellhashes werden erhalten; der Leser ersetzt sie nicht
durch heutige Konstanten. Keine privaten Quellenkennungen/-pfade stehen in diesem
Metadatenblock. Der ursprüngliche `site_identity` bindet die Stufenkennung und
ihren AC-/DC-Ausgangstyp; `source_site` erhält deren tatsächliche Messgrenze und
Ausgangskappe. Jeder Eintrag bewahrt seine eigene Provenienz und Tabellen.
Strings an einem gemeinsam gemessenen Ausgang erhalten keine erfundenen
Einzelprofile. Hashes sind Bindungen, keine Quellenqualifikation.

Die separate Kurve, ursprüngliche Ausgabezeit, Energie und Provenienz werden
gemeinsam gespeichert und validiert. Ein fehlender oder erst nach Tagesbeginn
verfügbarer Forecast erzeugt weiterhin **keinen** Tageswert. Beide DST-Wechsel
behalten 23 beziehungsweise 25 echte Stunden. Bereits historische Tageswerte
werden nicht aus einem neuen MTG-Lauf nachgefüllt oder umgerechnet.

## Alte Werte und Vergleiche

Alte Metadaten ohne `mtg_shade` bleiben lesbar und byteinhaltlich unverändert;
sie werden ausdrücklich als `pre_mtg_unmarked` interpretiert. Das bezeichnet
einen unmarkierten Altvertrag, keinen nachträglich bewiesenen RAW-Ausgabelauf.
Weder aktuelle Option noch aktuelles Modell ergänzt rückwirkend einen Marker.
Eine explizit deaktivierte neue Ausgabe ist daher von einem unmarkierten
Altwert ebenso unterscheidbar wie von einer aktiven MTG-Ausgabe.

Der Tag-0-Sensor zeigt das Original in `forecast_provenance` und die
Modellidentität in `forecast_model_identity`. `forecast_configuration_changed`
vergleicht jetzt sowohl den physischen Vollfingerprint als auch diese
Modellidentität mit dem aktuellen Ausgabelauf. Ein bloßer MTG-Schalter-, Phasen-
oder Bindungswechsel bleibt damit sichtbar, obwohl `SiteConfig` gleich bleibt.
Vergleichsconsumer müssen die vollständige Modellidentität einschließlich
Markervorhandensein binden; unmarkierte und markierte Originale sind **nicht**
dasselbe Modell. Ein identischer Tagesertrag beweist keine Modellgleichheit.
Dies erweitert keinen Vollreplayer und erteilt keine Prognosegütefreigabe.

## Expliziter Restore

Der Administratorservice `restore_day_start_forecast` akzeptiert zusätzlich
optional `source_provenance`: die **vollständige ursprüngliche**
`forecast_provenance`, zusammen mit unverändertem `snapshot` und `source_site`.
Alle ursprünglichen Konfigurations-/Identitäts-/Capfelder müssen zum mitgegebenen
Standort passen; MTG-Struktur, vorhandene AC-/DC-Ausgangsstufe, Phasen und
Hashformate werden geprüft.
Nur der Herkunftstyp wird zu `operator_restore`. Die Metadaten belegen dabei
keine unabhängig verifizierte physische Quelle; es bleibt ein expliziter Import.

Ohne `source_provenance` bleibt der alte Aufruf lesbar und erzeugt ausschließlich
unmarkierte Altprovenienz, niemals Metadaten aus heutigen Optionen. Für ein
markiertes MTG-Original ist daher dessen ursprüngliche Provenienz mitzugeben;
fehlt sie, darf der Consumer keinen MTG-Modellvergleich behaupten. Bestehende
Tageswerte dürfen weiterhin nicht ersetzt werden, Diskreadback bleibt Pflicht.

Die nativen Regressionen in `tests/test_mtg_store_provenance_regressions.py`
prüfen Storebyteerhalt über Setup/Delay/Close, Bindungswechsel und Off/On-Restore,
RAW-Fit-/Anwendungstrennung, markierte und alte Metadaten, Operatorrestore,
DST-Energien und fehlende/späte Tagesausgaben. Tests sind keine produktive Abnahme.
