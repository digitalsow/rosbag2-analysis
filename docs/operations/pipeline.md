# Pipeline: Ergebnisse, Vorprüfung und Exitcodes

Implementierung: [`pipeline.py`](../../src/core/pipeline.py),
Ergebnisvertrag: [`pipeline_result.py`](../../src/core/pipeline_result.py).

![Pipeline-Überblick mit abhängigen Arbeitsschritten und Gesamtstatus: Erfolg Exit 0, Fehler 1, ungültige Konfiguration 2, Teilresultat 3 und Abbruch 130.](../assets/illustrations/pipeline-results.svg)

## Start und Ergebnis

Aufruf und optionale Flags stehen im [Schnellstart](../usage/quickstart.md).
`--json` schreibt die Zusammenfassung mit Schema `post_processing_result_v1`
auf stdout; Logs gehen auf stderr. Sie enthält Status, Schritte, Datenqualität,
Artefaktverweise und berechnete Skalare, keine Konfiguration oder Sensorpayloads.

| Gesamtstatus | Exitcode | Bedeutung |
| --- | --- | --- |
| `succeeded` | 0 | Alle angeforderten Schritte erfüllt |
| `failed` | 1 | Erforderlicher Schritt fehlgeschlagen oder wegen fehlender Voraussetzung übersprungen |
| `invalid_configuration` | 2 | Config oder Preconditions ungültig; keine normale Auftragsausführung |
| `partial` | 3 | Optionaler Schritt nicht erfüllt oder Ergebnis ausdrücklich unvollständig |
| `cancelled` | 130 | Vom Nutzer unterbrochen |

Jeder Schritt hat ID, Status, `required`, Fehlercode/-meldung, `quality` und
`artifacts`. Schrittstatus sind `succeeded`, `partial`, `failed`, `skipped` und
`cancelled`. Inaktive Schritte werden nicht ausgeführt. Ohne aktive Operationen
bleibt der Metadatenabruf.

Für Python-Aufrufer liefert `run_pipeline(...)` ein `PipelineResult`:
Sensor-Namespaces stehen in `extracted_data`, Kennwerte in `scalars` und
Vektoren in `vectors`. `to_dict()` serialisiert nur die Zusammenfassung.

Laufkennungen, Messgrößen und ihre Aussagegrenzen: [Diagnosemetriken](diagnostics.md).

## Erforderliche und optionale Schritte

Ein boolesches `true` aktiviert einen erforderlichen Schritt. Ein Mapping
erlaubt optionale Verarbeitung; diese Form gilt für Akquisition, Jobs und Plots:

```yaml
jobs:
  download_sonar_laz_tiles:
    enabled: true
    required: false
```

Ein optionaler Fehler führt zu `partial`/Exit 3. Ein erforderlicher Verbraucher
einer fehlgeschlagenen Datenquelle führt weiterhin zu `failed`/Exit 1.
Unabhängige Arbeit läuft weiter. Die Abhängigkeiten stehen in
[`workflow_contract.py`](../../src/core/workflow_contract.py).
Die Preconditions-Datei ergänzt statische Aktivierungsbedingungen; sie
definiert keine neue Ausführungsreihenfolge.

## Vorprüfung und Ressourcen

Vor HTTP-Aufrufen validiert die Pipeline Konfiguration, aktive Operationen,
Zeitfenster und Voraussetzungen gemäß der
[Konfigurationsreferenz](../usage/configuration.md). Serverseitige Bag- und
Exportpfade werden nicht auf dem Client auf Existenz geprüft.

Bei `--ui` lädt ein kurzlebiger Client die Metadaten für die Auswahl. Danach
wird die bearbeitete Datei erneut validiert und ein neuer Client für den finalen
Backend-/Cachekontext erzeugt. Ein `ui_helper`-Adapter bestätigt mit `True` oder
bricht mit `False` ab; Abbruch ergibt `cancelled`/Exit 130.

Die Pipeline schließt eigene Clients auch bei Fehlern und Ctrl+C. Ein explizit
übergebener Client bleibt im Besitz des Aufrufers. Lokaler Abbruch garantiert
keinen Abbruch laufender API-Exporte; es wird kein globaler Stop gesendet.
Details: [HTTP-Client](http-client.md).

## Datenqualität und Fehler

Fehlende Eingaben, ungültige Formate und Schreib-/Renderfehler erscheinen als
Fehlerschritte. Fehlende Kennwerte bleiben `null`/`None` und werden in
`quality.missing_metrics` benannt. Ein Teilresultat kann verwertbare Ausgaben
enthalten; eine vorhandene Datei allein belegt keinen erfolgreichen Auftrag.
GNSS-Berechnungen verwenden die Header-Zeit, bei Quellen ohne Header die
Aufnahmezeit. Sie zählen verworfene
Samples/zusammenhängende gültige Abschnitte. Sie überbrücken keine Datenlücken;
eine nur teilweise abgedeckte Strecke ergibt ausdrücklich `partial`/Exit 3.
Regeln und Zähler: [GPS-Auswertung](../usage/gps-route.md).

Leere Daten sind fachabhängig zu bewerten: Ein fehlender LiDAR-Index ist ein
Fehler, eine gültige leere Punktwolke dagegen ein zulässiger Frame. Der
Kamera-Viewer meldet fehlende Topics bei korrekt abgeschlossener Auswahl als
Teilresultat. Die jeweiligen Regeln und Zähler stehen in den Aufgabenanleitungen:

- [GPS und Routenkarte](../usage/gps-route.md): gültige Fixes und ausreichende Samples.
- [Excel](../usage/excel.md): Bag-Zuordnung, Abdeckung und sicheres Speichern.
- [Kamera](../usage/camera.md): Seitenvalidierung, Decoder und fehlende Frames.
- [LiDAR](../usage/lidar.md): Geometrie, Leerframes und Exportmanifeste.

Ausgabeorte und Überschreibverhalten: [Ergebnisse und Dateien](../usage/outputs.md).
Prüfbefehle und ihre Aussagegrenzen: [Repository-Validierung](repository-validation.md).
