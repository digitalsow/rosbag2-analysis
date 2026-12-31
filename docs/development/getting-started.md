# Entwickler-Einstieg und Repository-Karte

Die Standalone-CLI und der optionale Desktopdialog verwenden
`src.core.pipeline.run_pipeline`. Der separate Server `db3_rest_api` liest die
ROS-2-Aufzeichnung. Dieses Repository greift über
`src/core/rosbag_backend_client.py` per HTTP darauf zu; es importiert keinen
Servercode. Die [Aufrufübersicht](../operations/http-client.md#genutzte-api-aufrufe)
zeigt die Endpunkte je Clientfunktion. Der Client prüft Konfiguration,
verarbeitet die abgerufenen Daten und bestimmt Ergebnisse und Status. Installation: [Schnellstart](../usage/quickstart.md).

## Zuständigkeiten

| Ort | Verantwortung und Grenze |
| --- | --- |
| `scripts/main.py` | Kompatible Standalone-CLI; benutzt die Pipeline |
| `scripts/wiki.py` | Vorhandenes Wiki lokal hosten; `--build` baut ausdrücklich vorher neu |
| `src/core/` | Configprüfung, Transport, API-Formate, Akquisition, Pipeline und Ergebnisvertrag |
| `src/exports/` | Excel-/LAZ-Ausgaben; Artefaktlebenszyklus noch nicht durchgängig laufisoliert |
| `src/plots/`, `src/user_interface/` | Optionale Desktopdarstellung und Tk-Konfiguration |
| `config/` | Tracked Defaults und Preconditions; keine private Sessionablage |
| `tests/` | Offline-Regressionen mit Fixtures/Fakes und temporären Dateien |
| `tools/validate_repository.py`, `tools/validate_docs_site.py` | Lesender Quell-Preflight bzw. Prüfung des gebauten Wikis |
| `mkdocs.yml`, `mkdocs-internal.yml`, `tools/build_docs.py`, `tools/docs_hooks.py` | Getrennte Wikis, gemeinsamer Build und kanonische Quellen |
| `docs/`, `docs-internal/` | Developer-Dokumentation bzw. interne Planung und Forschung; Arbeitsberichte bleiben außerhalb von Export und Suche |
| `var/detectors/` | Lokale Registrierung eigener Detektoren im Veröffentlichungsexport |
| `ros2_calib/` | Optionaler separater Kalibrierungscheckout; in main kein verpflichtendes Submodul |
| `var/docs-site/` | Erzeugtes, ignoriertes Wiki; keine Quelltexte dort bearbeiten |

Die [Pipeline-Anleitung](../operations/pipeline.md) erklärt Status, Abbruch
und Abhängigkeiten; der [API-Vertrag](../operations/api-formats.md) die aktuellen
Formate. Die [Detektorschnittstelle](../usage/camera.md#detector-plugin) erklärt,
wie du eine eigene Objekterkennung im Veröffentlichungsexport einbindest.

## Tabellen blockweise auswerten

Bestehende Akquisitionsmethoden liefern weiterhin vollständige DataFrames.
Wer große Tabellen inkrementell auswertet, kann stattdessen
`client.iter_topic_batches()` verwenden. Es liefert `(Archivname, DataFrame)`
pro Block; bei unverpacktem Parquet ist der Archivname `None`.

```python
from contextlib import closing

with closing(client.iter_topic_batches(
    "/download_topic_data",
    params={"bag_directory": bag, "topics": topic,
            "start_date": start_utc, "end_date": end_utc},
    columns=["bag_timestamp_ns"],
    batch_size=65536,
    timeout=client.export_timeout_s,
)) as batches:
    for member, frame in batches:
        # Hier inkrementell auswerten, statt alle Blöcke zu sammeln.
        process(frame)
```

Spaltennamen müssen zum angefragten Schema passen. Reihenfolge,
nullable Integeridentitäten und Topicmetadaten bleiben erhalten; es erfolgt
keine zusätzliche Sortierung. Die Projektion reduziert das lokale Decodieren,
nicht den vom Server übertragenen ZIP-Inhalt. Der HTTP-Body wird zunächst in
einen begrenzten RAM-/Datei-Spool geladen; danach wird jeweils ein
Parquet-Archiveintrag blockweise gelesen. Der Iterator ist somit kein
Live-Decoder parallel zum Netzwerkdownload. Bei Abbruch immer `close()`
aufrufen, etwa durch `closing`, damit Response und temporäre Dateien freikommen.

Eigene Worker können `worker_target()` aus `src.core.observability` benutzen,
um Lauf-/Schritt-Kontext zu übernehmen. Eine eigene Session pro Transportthread
bleibt erforderlich. `measure("phase", topic=...)` ergänzt lokale Messungen
im aktuellen Lauf, ohne einen neuen Collector anzulegen.

## Prüfen und weiterarbeiten

Die [Repository-Validierung](../operations/repository-validation.md) bündelt
Preflight, Regressionstests und Prüfungen für Dokumentationsänderungen.
Die vollständige Suite benötigt die Runtime-Abhängigkeiten; native Fenster und
echte ROS-/DB3-Aufträge werden dadurch nicht abgenommen.
Offene Arbeiten stehen im internen Refactor-Plan.

[AGENTS.md](../../AGENTS.md) enthält die Arbeitsanweisungen für LLMs und
Coding-Agenten mit Zugriff auf dieses Repository.


Zeitreihen und PNG-/HTML-Ausgaben laden Open3D nicht automatisch. Erst die
gewählte 3D-LiDAR-Ansicht benötigt diese Desktop-Abhängigkeit; fehlt sie, bleibt
dies ein sichtbarer Fehler der gewählten Ansicht. Es werden keine Ersatzwolken erzeugt.
