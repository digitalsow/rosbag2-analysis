# LiDAR anzeigen und exportieren

Die ROSbag-Daten-API `db3_rest_api`, Bag und Zeitfenster gemäß
[Schnellstart](quickstart.md) einrichten. Die API liest PointCloud2-Nachrichten
und liefert Geometriediagnosen; dieser Client decodiert, transformiert und
zeigt die Wolken an. Die API-Anleitung zum
[Punktwolkenabruf](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/pointcloud-frames.md)
erklärt die Framepakete.
Der laufende Server benötigt Sensorkonfiguration **1.0**, bagbezogenen Index
und `POST /pointcloud_frames`. Ein Checkout-Update aktualisiert keinen API-Prozess.

![LiDAR-Geometrie: exakte Sensorframes, API-Auflösung der URDF-/TF-Konfiguration, zeitabhängige Transformation in einen gemeinsamen Zielframe für Viewer und LAZ.](../assets/illustrations/lidar-geometry-flow.svg)

## Sensoren und Geometrie der Aufnahme

`lidar.point_topics` wählt PointCloud2-Topics ausdrücklich; ohne Auswahl gelten
Kandidaten mit `lidar` im Namen. Diese Namenskonvention klassifiziert keine
beliebigen Punktwolken als LiDAR. Der reine Index benötigt keine Geometrie;
Discovery verwendet geladene Bag-Metadaten. Erst der Viewer lädt die vollständige,
möglicherweise aufwendige `/sensor_configuration` für Topics und Zeitfenster.

```yaml
lidar:
  point_topics: []
  target_frame: null
  urdf_file: null
```

Die API löst aufgezeichnete URDF-/TF-Ketten zur **exakten Aufnahmezeit** auf;
der Client verwendet ihre Matrizen. `target_frame: null` verlangt eine eindeutige
Wurzel. Fehlende, widersprüchliche oder dynamische Ketten bleiben Fehler, ohne
geratene Transformation und ohne `map.datasource`-Fallback.

Für ältere Boris-Kluge-Aufnahmen mit fehlerhaften XML-Kommentaren
`urdf_file: null` beibehalten. Die aktualisierte API korrigiert die bekannten
Kommentare beim Lesen im Speicher. Die Warnung `recorded_urdf_comment_repaired`
nennt die Prüfsumme des unveränderten Originals. Die aufgezeichneten
Transformationen werden weiterhin geprüft. Bei `invalid_recorded_urdf`
die laufende API-Version und den gemeldeten Parserfehler prüfen.

Für eine bewusste Korrektur eine lokale UTF-8-URDF (maximal 2 MiB) angeben:

```yaml
lidar:
  point_topics: [/scanner_a/cloud, /scanner_b/cloud]
  target_frame: base_link
  urdf_file: ./config/preconditions/corrected.urdf
```

Der einmal gelesene XML-Inhalt wird als `urdf_xml` im POST-Body an Diagnose
und Export gesendet; kein Dateipfad wird übertragen. Der Override ersetzt den
**gesamten** statischen Graphen. Ein Zielframe ergänzt keine fehlenden Sensor-
Verbindungen. Remappings: `robot_description_topics`, `tf_static_topics`.
Alte `lidar.urdf_path`/`paths.urdf_path` entfernen. `urdf_file: null` verwendet
die Aufnahme. Die mitgelieferte `config/preconditions/rosbag_20260512_094234.urdf`
ist aufnahmespezifisch und kein physischer Kalibrierungsnachweis.

Beim erstmals gewählten anderen Bag leert der Dialog Geometrie-Overrides;
Zurückwechseln stellt die Auswahl wieder her. Bei YAML-Nutzung die Bag-Zuordnung
selbst prüfen. Details: [Konfiguration](configuration.md#lidar-konfiguration),
[API-Sensorvertrag](https://github.com/digitalsow/rosbag2-api/blob/main/docs/sensor-configuration.md).

## Desktop-Viewer

Open3D und eine Desktop-/Grafikumgebung bereitstellen,
`aquisition.fetch_lidar_timestamps: true` und `plots.show_lidar_viewer: true` setzen:

```bash
python scripts/main.py --config var/config.local.yaml --json
```

```yaml
lidar:
  batch_max_frames: 8
  batch_max_bytes: 33554432
  prefetch_batches: 2
  source_rate: null  # alternativ {count: 2, unit: min}
```

Defaults wie gezeigt; Bereiche: 1–32 Frames, 4096–67108864 Byte je ganzem ZIP,
1–4 Vorlade-Batches. Die [Quellrate](source-rate.md) reduziert bereits den Index
je Topic und Aufnahmezeit; sie gilt auch für NPY und Overlaykandidaten, nicht
für LAZ-Tiles. Die Anzeige läuft mit verfügbarem Durchsatz.

Batchabrufe verwenden exakte Bag-/Split-/ns-/Ordinalreferenzen und prüfen ZIP,
CRC, Reihenfolge und Quellenbindung. `pointcloud_source_changed` beendet den Lauf.
Nur bei `pointcloud_batch_too_large` wird die abgewiesene Gruppe halbiert;
ein zu großer Einzelframe bleibt ein Fehler. Kein stiller Einzelabruf-Fallback.
Höchstens `prefetch_batches` Batches warten, einer wird gelesen und einer geladen.
Empfangskopien, decodierte Punkte und letzte Wolken kommen hinzu; kein Gesamt-RAM-Limit.

Der Viewer zeigt je Topic die letzte Wolke im gemeinsamen Zielframe samt exakter
UTC-Aufnahmezeit und Punktzahl. Er akkumuliert und synchronisiert Sensoren nicht.
Leere Frames löschen die alte Geometrie ihres Topics; fehlende Indexeinträge
bedeuten dagegen unbekannte Punktzahl. Nichtendliche XYZ werden verworfen und gezählt.
Reine Leerläufe warnen mit `all_frames_empty`, ohne Fehler-Exitcode.

Die Anzeige bündelt auf höchstens 30 Szenenupdates/s; alle ausgewählten Frames
werden trotzdem verarbeitet. `quality.render` nennt `scene_updates`,
`rendered_sensor_updates`, `frames_coalesced`; `lidar.render_update` misst lokale
Aufrufe, keinen abgeschlossenen GPU-Render. `quality` enthält außerdem Framezähler
je Topic, Konfigurationsrevision und Bag-ID. Indexlogs zählen Referenzen, keine Punkte.
Schließen beendet neue Abrufe; laufende HTTP-Arbeit kann bis zum Timeout dauern.
Fehler schließen das Fenster, reguläres Wiedergabeende hält es offen. Kein globaler Stop.

## LAZ-Tiles laden

`jobs.download_lidar_laz_tiles: true` aktivieren. `paths.rosbag_dir` und
`paths.lidar_export_dir` sind API-Pfade, `paths.local_lidar_out_dir` das Clientziel.
Die gleichen Geometrieoptionen wie im Viewer gelten.
Das aktuelle ZIP-Manifest ist maßgeblich: ausschließlich leere Frames können
erfolgreich nur `metadata.json` ohne Punktdateien liefern. Alte Dateien im
Entpackordner belegen keine neuen Tiles; `stats.files_written` prüfen.
Sonar-/KISS-Optionen und Zielpfade: [Ausgaben](outputs.md), [Konfiguration](configuration.md).

## Frames als NPY und CSV exportieren

```bash
python scripts/export_lidar_frames.py --config var/config.local.yaml --topic /scanner_a/cloud --out-dir var/lidar-frames --max-frames 20
```

`--max-frames 0` wählt alle Frames; positive Limits verteilen die Auswahl über
den Index. NPY enthält **rohe Sensor-XYZ**, ohne Viewertransformation, auch
leere Arrays `(0, 3)`. CSV erhält Split, exakte ns, Ordinal, Frame-ID, Punktzahl
und Pfad; JSON enthält Leerzähler. Der Einstieg verwendet nicht den vollständigen
Pipeline-Ergebnisvertrag. Wiederholungen können Dateien überschreiben und alte
zusätzliche Frames zurücklassen; eigene Ausgabeziele verwenden.
