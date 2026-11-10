# MTG-R4: lokale Diagnose der zwei Reviewauditfehler

Stand: 10.11.2026. **R4 bleibt `blocked_series`; kein neuer externer Review und
keine Serienabnahme.** Die lokale Untersuchung betrifft ausschließlich die
vorhandenen Tooling- und Selection-Originale. Die sieben bereits auditierten
Teilprüfungen und zehn im Serienbericht erfassten Findings werden hier weder
neu bewertet noch durch die Diagnose aufgehoben.

## Gebundener Gegenstand

Die Originalserie bindet Commit
`f8c9cd331c878a93b8b685f29e195e776885ace2`, Grok 4.7/high und CLI
`1.0.70 (f50904eaee6c)`. Der unveränderte Serienmanifesthash lautet
`67bc10e057d558f20b9750f10ba7858b77446accbb6b783ec70ad3e16e3e1298`.
Beide untersuchten Aufrufe sind `partition`/`single`, keine Vollkontextprüfung
des gesamten Repositories. Geprüft wurden die Manifest-/Inventarbindung,
Auswahl, Originalbyteoffsets und Payload-/Prompt-/Ausgabehashes sowie die
gebundenen CLI-Bytes und Read-only-/No-tools-/Modell-/Effortargumente.
Die eingefrorenen öffentlichen Inventarbytes wurden gegen den genannten
Git-Commit geprüft, nicht mit später geänderten Tests gleichgesetzt.

## Ursachen aus minimalen nativen Metadaten

| Teil | Lokaler Befund | Erhaltene Ablehnung |
| --- | --- | --- |
| `tooling` | CLI-Exit 1, leere Standardausgabe. Standardfehler meldet HTTP **500 Internal Server Error**, Backend **„at capacity“**; interne Dienstkennungen bleiben ausgeblendet. Native `retry_state`-Meldungen: 59-mal `type=retrying`, einmal `type=failed`, jeweils `error_type=api`. Abschluss: `stop_reason=error`, kein erfolgreicher Modell-/Turnzählernachweis. | Kein gültiger Reviewabschluss; der native Audit lehnt außerdem den unbekannten Retrytyp ab. |
| `selection-interfaces` | CLI-Exit 0, leerer Standardfehler. Genau eine native Meldung mit `type=retrying`, `attempt=1`, `max_retries=15`, `error_type=http`, Grund **`reqwest error stream: Transport error: error decoding response body`**. Danach `end_turn`, `modelCalls=1`, `numTurns=1`. | Der erfolgreiche spätere Abschluss heilt das unbekannte Laufzeitereignis nicht. |

Die Tooling-Belege zeigen einen Kapazitäts-/Serverfehler, keinen belegten
Quota-, Credential- oder Invalid-model-Fehler. Der Selection-Beleg benennt
einen Fehler beim Dekodieren des Responsebodys; eine tiefergehende Netzwerk-
oder Serverursache lässt sich daraus nicht sicher bestimmen. Es wurden weder
Credentials noch globale Konfigurationen geöffnet oder geändert, und keine
vollständigen Fehler-/Promptlogs ausgegeben.

In beiden Originalstreams lautet die konkrete unbekannte Kombination
`method="_x.ai/session/update"`, `sessionUpdate="retry_state"`.
Ihr erstes Auftreten ist jeweils Ereignisindex 2 (nullbasiert), **nach**
`current_mode_update(plan)` und den vollständigen Benutzerbytes, vor dem ersten
Assistentenoutput. Das sind keine lesenden Startmetadaten, sondern ausdrücklich
gemeldete Laufzeitfehler beziehungsweise Wiederholungen der ursprünglichen CLI.
Die native Summary meldet in beiden Fällen das angeforderte Modell und High;
diese Identität allein genügt nicht zur Kontextabnahme.

## Entscheidung und Regressionen

`scripts/review.py` bleibt unverändert. Insbesondere wird `retry_state` weder
ignoriert noch als optionales Startsignal zugelassen. Die bestehende
[Fail-closed-Regel](validierung.md#4-lokale-prüfung-und-review) für unbekannte
Ereignisse bleibt maßgeblich; Modellaufruf-, Promptbyte-, Compaction-, Tool-,
Hintergrundaufgaben- und Turnabschlussgates bleiben unverändert.

Die beiden **exakten ursprünglichen** nativen Streams wurden mit ihren
ursprünglichen Promptbytes lokal erneut an `audit_context` übergeben. Beide
werden weiterhin mit `Context audit has an unknown event type or method`
abgewiesen. Es wurden keine Ereignisse entfernt oder umgeschrieben, keine
Originalreceipts nachträglich akzeptiert und keine fehlenden Belege ergänzt.
Alle 140 Dateien der R4-Ablage sowie beide gelesenen nativen Updates-/Summarypaare
blieben bytegleich. Der zusätzliche lokale Metadatenbeleg liegt separat unter
`artifacts/mtg-r4-reviewaudit-local.json`; dieser Bericht ist auch ohne Zugriff
auf private Originale verständlich.

Die ergänzten synthetischen Tests in `tests/test_review_transport.py` verlangen:

- Ablehnung der drei Retryformen HTTP/Response-Dekodierung, API-Retry und
  API-Fehlschlag, jeweils vor Benutzerbytes, nach Benutzerbytes, nach Output und
  nach Abschluss. Ohne das eingefügte Retryereignis besteht derselbe vollständige
  High-/Modell-/Prompt-/Endantwortaudit; der Retry ist somit die Ablehnungsursache.
- Ein vollständiger lokaler Fake-CLI-Aufruf im gebundenen Partitionsscope bleibt
  bei CLI-Fehlschlag oder nativem Retry `failed`, ohne `review.json` oder
  akzeptierten Kontextaudit. Genau ein Versionsaufruf und ein Reviewaufruf,
  keine automatische Wiederholung; Auswahl, Serienhash und Quellbytes bleiben
  gebunden.

Gezielte Prüfung: **293 Transporttests bestanden, keine Skips**; Ruff für den
Reviewhelfer und die Transporttests erfolgreich. Dies ist keine Forecast-/HA-
Laufzeitprüfung und keine neue externe Abnahme.

## Unveränderte Handlungsgrenzen

Die Diagnose startete **keinen** externen Aufruf und keine automatische
Wiederholung, änderte keine CLI-/Provider-/Credentialkonfiguration und berührte
weder Serienoriginale noch Serientreiber. Die beobachteten Retries gehören zum
historischen R4-Lauf, nicht zu diesem lokalen Nachaudit. Ein künftiger R5-Lauf
ist gesonderte Arbeit nach Prüfung durch den übergeordneten Bearbeiter.
Die dauerhafte Grok-Transferfreigabe gilt ausschließlich für öffentliche
Projektquellen; private Daten bleiben ausgeschlossen. Sie erlaubt weder das
Umdeuten von R4 noch produktive HA-Änderungen.
