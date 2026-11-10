# R5-Physikgegenprüfung mit echter pvlib

Stand: 10.11.2026, Physikbasis `81c1504`; keine Modelländerung oder neue
R5-Serienabnahme. Die drei Physikbefunde sind **widerlegt (`refuted`)**:

| R5-Teil / AS-001 | Gegenbeweis mit manifestgebundener pvlib 0.16.1 |
|---|---|
| tests-1: negativer oder bei 90° nichtendlicher IAM | `pvlib.iam.ashrae` setzt `abs(AOI)>=90°` und negative Formelwerte bereits auf null. |
| tests-2: negatives direktes Hay-Davies-POA bei rückseitiger Sonne | `get_total_irradiance → poa_components` begrenzt direktes POA auf mindestens null; Hay-Davies begrenzt außerdem AOI-Projektion und Diffuskomponenten. |
| documentation: negativer IAM verzerrt P0/P1 und Schattenlernen | Die echte Stringkette erhält Diffusleistung; nichtpositiver P1-P0-Kontrast wird mit `low_beam` vor einer Tabellenänderung abgewiesen. |

`beam_component` begrenzt ebenfalls auf null, ist aber nicht der direkte
Aufrufpfad von `get_total_irradiance`. Ein zusätzlicher Clip in
[`physics.py`](../../custom_components/adaptive_solar/core/physics.py) ist für
diese Befunde nicht erforderlich; die Datei bleibt unverändert.

## Thermischer Unterschied statt falscher Monotonieannahme

[Faiman verwendet Strahlung vor IAM](../technik/physics-learning-options.md#kompatible-physikparameter).
Bei streifendem Einfall und IAM=0 kann direkter Einfall daher weiter erwärmen,
ohne zusätzliche zelleffektive Strahlung beizutragen: P1 kann geringfügig unter
P0 liegen. Das ist kein negativer IAM und keine ausgelöschte Diffusstrahlung.
Bei rückseitiger Fläche und direkt=0 gilt im geprüften Fall dagegen P0=P1.
Die Lernentscheidung sperrt nichtpositiven Kontrast als `low_beam`;
`compute_beam_shade_factor` weist P1<=P0 auch direkt zurück.

## Öffentlicher reproduzierbarer Verhaltensnachweis

[`test_mtg_r5_physics_regressions.py`](../../tests/test_mtg_r5_physics_regressions.py)
prüft echte pvlib-Aufrufe mit dem Manifestpin, b0=0,05/0,2 und positiven wie
negativen AOI bis 100°, einschließlich 90°. Synthetische Wetterdaten und echte
Sonnenpositionen prüfen rückseitiges POA sowie die vollständige Stringkette.
Beim Lerngate wird allein der Referenzanbieter durch die zuvor echt berechneten
P0/P1 ersetzt; pvlib, Sonnenposition, Wärme und Leistung werden nicht gemockt.
NaN/Inf werden an der vorhandenen Endlichkeitsgrenze als `PhysicsUnavailable`
geprüft, zusätzlich NaN aus einem echten IAM-Aufruf. Das ist keine Behauptung,
dass gültige Wetterdaten regulär Inf erzeugen.

Aus einer nach [Entwicklungsanleitung](entwicklung.md#1-prüfumgebung-reproduzieren)
installierten Umgebung, im Repositorywurzelverzeichnis:

```bash
PYTHONPATH=. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -B -m pytest \
  -c /dev/null --noconftest -p no:cacheprovider -q \
  tests/test_mtg_r5_physics_regressions.py
```

Tatsächlich ausgeführt am 10.11.2026 mit Python 3.14.4 und pvlib 0.16.1:
**25 bestanden, keine übersprungenen Tests**. Ruff für die neue Testdatei:
**erfolgreich**. Der Nachweisumfang umfasst ausschließlich diese neue Testdatei
und dieses Dokument; Physikquellen und bestehende Tests wurden nicht geändert.

Dieser fokussierte synchrone Lauf deaktiviert HA-Plugin und Conftest; er wählt
keinen nativen HA-Test ab und zählt keinen solchen als bestanden. Er prüft
Rechenverhalten, keine native HA-Laufzeit, Prognosegüte, Quellenqualifizierung
oder produktive Lernfreigabe. Bestehende R5-Originalurteile bleiben unverändert;
ein separater gebundener Nachreview bleibt erforderlich.
