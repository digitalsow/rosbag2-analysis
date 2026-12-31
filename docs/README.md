# Postprocessing: Entwicklerdokumentation

`post_processing_raw_data` ist eine Standalone-Anwendung zur Auswertung
aufgezeichneter Sensordaten: Kennwerte, Tabellen, Karten sowie Kamera- und
Punktwolkenansichten. CLI und optionaler Desktopdialog verwenden denselben Analysekern.

## Verwendete Daten-API

Der Standardablauf verwendet den separat betriebenen Dienst
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api). Er liest
ROS-2-Aufzeichnungen (Bags) in den Speicherformaten SQLite/DB3 und MCAP und
stellt ausgewählte Daten über HTTP bereit. Mit **API** ist in diesem Wiki
dieser Dienst gemeint.

| Wo? | Aufgabe |
| --- | --- |
| `db3_rest_api` auf dem Rechner mit Bag-Zugriff | ROS-Nachrichten lesen, Zeitfenster und Topics auswählen, Metadaten, Tabellen, Bilder und Punktwolken liefern |
| Dieser Client auf dem Auswertungsrechner | HTTP-Antworten decodieren, Daten prüfen und auswerten, Ergebnisse speichern oder darstellen |

So benötigt der Auswertungsrechner weder ROS noch eine lokale Kopie der Bags.
Der Client erwartet die konkreten Endpunkte und Antwortformate von `db3_rest_api`.
Der Dienst muss vor dem Analyselauf erreichbar sein; seine Adresse wird als
`backend.base_url` konfiguriert. Bag-Pfade bezeichnen Dateien auf dem API-Rechner.
Einrichtung: [Schnellstart](usage/quickstart.md); die
[Zuordnung von Clientfunktionen zu API-Aufrufen](operations/http-client.md#genutzte-api-aufrufe)
erklärt den Datenfluss.

| Vorhaben | Einstieg |
| --- | --- |
| Erste Analyse ausführen | [Schnellstart](usage/quickstart.md), danach [Konfiguration](usage/configuration.md) |
| Konkrete Daten auswerten | [GPS](usage/gps-route.md), [Excel](usage/excel.md), [Kamera](usage/camera.md), [LiDAR](usage/lidar.md), [Kameraoverlay](usage/camera-lidar-overlay.md) |
| Dateien und Fehler verstehen | [Ergebnisse](usage/outputs.md), [Fehlersuche](usage/troubleshooting.md), [Exitcodes](operations/pipeline.md) |
| Code ändern | [Repository-Karte](development/getting-started.md), [Validierung und Tests](operations/repository-validation.md) |
| Verträge nachschlagen | [HTTP-Client](operations/http-client.md), [Formate](operations/api-formats.md), [Kompatibilität](development/versioning.md) |
| Ergebnisse reproduzieren | [Reproduktionsprotokoll](research/reproducibility.md) |

Planung, ADRs, Veröffentlichung und Forschungswerkzeuge
liegen im internen Wiki. Die Dokumentation wird mit `python scripts/wiki.py --build`
gebaut und lokal bereitgestellt: Developer-Wiki unter `/`, internes Wiki unter
`/internal/`. [Wikis bauen und pflegen](operations/documentation-site.md).

[Englische Fassung](README.en.md). Lizenz, Zitation und Beiträge stehen im
Repository-README. Eine Quellintegration oder lokale Fixtureprüfung belegt keine
native Zielhostabnahme und keine wissenschaftliche Validierung.
