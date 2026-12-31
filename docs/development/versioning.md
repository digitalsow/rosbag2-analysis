# Versionierung und Kompatibilität

`VERSION` in der Repositorywurzel ist die maßgebliche Modulversion. Sie ist
unabhängig von Nutzdaten-Schemas wie CameraManifest 1.0
oder `post_processing_result_v1`. Die erste nummerierte Basis ist **0.1.0**.

| db3_rest_api | post_processing_raw_data | Stand / Grundlage |
| --- | --- | --- |
| 0.1.2 | 0.2.0 | Offline mit Flask, SQLite und MCAP geprüft. Abruf von Kamerabildern und geordneten Punktwolken einschließlich leerer Frames. Keine native Serverabnahme. |
| 0.1.1 | 0.2.0 | Gemeinsame HTTP-Verträge, echte Headless-Worker und Browser-Fixtures geprüft; native Zielhostabnahme offen (20.11.2026). |
| 0.1.1 | 0.1.1 | Gemeinsame Offline-Vertrags- und DB3-/MCAP-Fixturetests bestanden (20.11.2026); Main-Kandidat, keine native Abnahme oder Veröffentlichung. |
| 0.1.0 | 0.1.0 | Kompatibel; Nutzerbestätigung vom 20.11.2026 für die aktuellen eigenständigen Module. Keine native Abnahme. |

Maschinenlesbarer Nachweis: [compatibility.json](../../compatibility.json).
Die Ausgangsrevisionen `476ef66` (API) und `cb0b1a5` (Client) bezeichnen die
übernommenen Quellen vor Einführung der Versionsdateien. Unverzeichnete
Kombinationen bleiben **ungeprüft**; gleiche Versionsnummern allein sind kein
Kompatibilitätsnachweis. Die Einträge behalten ihre historische Gültigkeit.

## Eine Version erhöhen

Die Repositories zählen unabhängig in `MAJOR.MINOR.PATCH` hoch. Für einen
zusammengehörigen ausgelieferten Änderungsstand genau einmal erhöhen: kompatible
Korrekturen mit Patch, neue kompatible Fähigkeiten mit Minor, inkompatible
HTTP-/Konfigurations-/Ergebnisverträge mit Major. Während 0.x neue inkompatible
Verträge ebenfalls ausdrücklich im Changelog kennzeichnen. Nummern nicht
zurücksetzen, wiederverwenden oder für einzelne Zwischencommits erhöhen.

Aus der Repositorywurzel:

```bash
python scripts/bump_version.py --part patch
```

`minor` und `major` setzen die nachfolgenden Felder auf null. Der Helper ändert
nur `VERSION`, erzeugt weder Commit noch Tag und schreibt keine neue
Kompatibilitätszusage. Danach Versionsangaben im README und [CHANGELOG.md](../../CHANGELOG.md) ergänzen,
benötigte Gegenstände und Vertragsänderungen prüfen und nur belegte Kombinationen
in `compatibility.json` beider Repositories ergänzen. Die Tabelle auf dieser
Seite entsprechend nachführen. Quell- und Hostprüfungen getrennt berichten.

Die API meldet ihre Version unter `GET /health` zusätzlich zu `status: ok`;
bei einer API-Versionsänderung auch `docs/openapi.json` (`info.version`)
aktualisieren und `python scripts/build_api_docs.py` ausführen. Der Client meldet
seine Version mit `python scripts/main.py --version` ohne HTTP-Zugriff und im
JSON-Ergebnis als `client_version`. Eine neue Checkoutversion aktualisiert keinen
laufenden API-Prozess. Es gibt keine automatische Versionsverhandlung.
