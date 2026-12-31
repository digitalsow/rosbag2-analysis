# Python-Einstiege der Analyse

Diese Einstiege gelten für einen Checkout mit den dokumentierten Laufzeitabhängigkeiten.
Aufrufe aus dem Repository-Root ausführen, damit `src` importierbar ist. Das
Repository verspricht derzeit kein separat paketiertes, stabiles SDK für alle
internen Helfer. Clientcommit und passende [HTTP-API-Fähigkeiten](../operations/api-compatibility.md)
festhalten. [English](python-api.en.md).

## Gemeinsame Pipeline ausführen

```python
import json
from src.core.configuration import read_yaml
from src.core.pipeline import run_pipeline

cfg = read_yaml("var/config.local.yaml")
result = run_pipeline(cfg)
print(json.dumps(result.to_dict(), ensure_ascii=False))
raise SystemExit(result.exit_code)
```

Das Beispiel führt die in der vollständigen Konfiguration gewählten Operationen
aus; es ist kein Offline-Beispiel. Aktive Datenabfragen benötigen eine laufende
API. `read_yaml(path)` liest ein UTF-8-YAML-Mapping und wirft bei ungültigen
Eingaben `ConfigError`. `validate_config(cfg, *, allow_camera_selection=False)`
prüft das Schema. `run_pipeline` validiert die Konfiguration vor Metadaten- und
Netzwerkzugriffen.

```python
run_pipeline(cfg, client=None, args=None, *,
             client_factory=None, ui_helper=None, plot_runner=None)
```

Der Aufruf liefert `PipelineResult` und wartet nie auf stdin. Standardmäßig
öffnet er keinen Desktop-Konfigurationsdialog; die CLI-Interaktion gehört zu
`scripts/main.py`. Injizierbare Abhängigkeiten unterstützen Hosts und Tests.
Übergebene Clients bleiben im Besitz des Aufrufers; die Pipeline schließt ihre
selbst erzeugten Clients immer. Nach einer UI-Änderung werden Konfiguration und
Client neu aufgebaut, einschließlich geänderter API- und Cacheeinstellungen.

`PipelineResult.to_dict()` verwendet das Schema `post_processing_result_v1`:
Clientversion, Laufkennung, Status, Exitcode, Schrittergebnisse, Skalare und
Metriken. Sensortabellen im Arbeitsspeicher werden nicht vollständig serialisiert.
Alle gewählten Schritte und Qualitätsangaben prüfen; Artefakte können auch nach
einem unvollständigen oder fehlgeschlagenen Lauf vorhanden sein.

| Status | Exitcode |
| --- | --- |
| `succeeded` | 0 |
| `failed` | 1 |
| `invalid_configuration` | 2 |
| `partial` | 3 |
| `cancelled` | 130 |

Voraussetzungen und erforderliche beziehungsweise optionale Schritte beschreibt
der [Pipeline-Vertrag](../operations/pipeline.md), Dateiorte die Seite
[Ergebnisse](../usage/outputs.md).

## HTTP-Daten direkt lesen

`RosbagBackendClient(cfg, timeout_s=5.0)` ist in
`src.core.rosbag_backend_client` definiert und unterstützt Kontextverwaltung:

```python
from src.core.rosbag_backend_client import RosbagBackendClient

with RosbagBackendClient(cfg) as client:
    client.load_or_fetch_time_ranges()
```

Für vollständige Analysen die Pipeline verwenden. Für eigene Datenleser stehen
folgende Methoden bereit:

| Methode | Vertrag |
| --- | --- |
| `get_lidar_timestamps(start, stop, *, topics=None, bag_directory=None)` | Bagbezogener Index mit unveränderten exakten Quellreferenzen |
| `get_camera_index(start_utc, end_utc, topics)` | Explizite Kamera-Topics und konfigurierte Aufnahmeidentität |
| `get_camera_page(selection)` | Eine begrenzte Kamera-ZIP-Seite; geprüfter Request und Manifest, kein impliziter Legacy-Fallback |
| `get_camera_frame(reference)` | Ein Bild anhand seiner vollständigen Quellreferenz |
| `get_pointcloud_batch(references, *, max_bytes=33554432, source_signature=None)` | Begrenzter Punktwolkenbatch mit Quellbindung |
| `iter_pointcloud_frames(references, *, stop=None, on_wait=None, prebuffer=False)` | Frame-Iteration anhand der ursprünglichen Referenzen |
| `camera_reader()` | Neuer Client nur für Frames mit eigener Session; der Aufrufer muss ihn schließen |
| `close()` | Eigene HTTP-Ressourcen freigeben |

Exakte Bag-/Split-/Topic-/Zeitstempel-/Ordinal-/ID-Felder aus API-Antworten
übernehmen; Identitäten nie aus gerundeten Anzeigezeiten konstruieren.
Aufnahmezeit und Headerzeit unterscheiden sich. Nanosekunden und nullable
DB3-IDs nicht über Gleitkommazahlen umwandeln.

`RosbagApiError` beschreibt HTTP- und Transportfehler mit stabilem `code`,
Methode, Endpunkt sowie gegebenenfalls HTTP-Status, Wiederholungsverzögerung und
Korrelationskennungen. `OperationError` beschreibt lokale Format- und
Verarbeitungsfehler. Requests haben endliche Verbindungs- und
Leseinaktivitätslimits; das sind keine Fristen für die gesamte Laufzeit.
Es gibt keine automatischen HTTP-Wiederholungen, Weiterleitungen oder globalen
Serverstopps. Siehe [HTTP-Ressourcen und Fehler](../operations/http-client.md)
und [Reproduktionsprotokoll](../research/reproducibility.md).
