# Ergebnisse, Dateien und Wiederholungsläufe

Die Standalone-CLI verwendet getrennt konfigurierte Ausgabeziele. Relative
Pfade gelten ab dem Arbeitsverzeichnis; normale Läufe aus dem Repositoryroot starten.

![Drei Ergebniswege: JSON auf stdout, Dateien in einzeln konfigurierten Zielen und interaktive Plot-/Viewer-Fenster ohne allgemeinen automatischen Datei-Export.](../assets/illustrations/output-destinations.svg)

| Ausgabe | Ort / Format | Wiederholung und Grenze |
| --- | --- | --- |
| Pipeline-Zusammenfassung | `--json` auf stdout; Schema `post_processing_result_v1` | Keine automatische Datei; enthält Status, Schritte, Qualität, Artefaktverweise und Skalare |
| Metadaten | `paths.cache_dir/metadata-current.json` verweist auf `metadata-snapshots/<generation>/` mit vier JSON-Sektionen | Refresh validiert alle Sektionen und aktiviert die Generation durch einen atomaren Zeigeraustausch |
| Akquirierte Daten | `paths.extracted_data_store`, sonst `paths.cache_dir/extracted_data_all.sqlite3` | SQLite mit Parquet-Tabellen und JSON-Auswahlparametern je `time_window.bagfolder_name`. Eine Transaktion ersetzt den aktuellen Bag und erhält alle anderen Bags. |
| Excel | `paths.excel_path`, sonst `./Versuchsuebersicht.xlsx` | Bestehende Arbeitsmappe wird aktualisiert; temporäre Datei plus Austausch schützt das Original bei Speicherfehlern |
| Kamera-ZIP | `<Elternordner von cache_dir>/images/<topic_slug>/<YYYYMMDDTHHMMSSZ>/images_bundle.zip` | Rohbildpaket plus API-Bericht; nicht automatisch entpackt; Ordnerzeit hat nur Sekundenauflösung |
| Sonar-LAZ | `local_sonar_out_dir/sonar_laz_tiles.zip`, entpackt unter `sonar_laz_tiles/` | Gleicher Zielname bei Wiederholung |
| LiDAR-LAZ | `local_lidar_out_dir/lidar_laz_tiles.zip`, entpackt unter `lidar_laz_tiles/` | Gleicher Zielname bei Wiederholung |
| KISS-LAZ | `local_kiss_out_dir/kiss_local_map_laz_tiles.zip`, entpackt unter `kiss_local_map_laz_tiles/` | Gleicher Zielname bei Wiederholung |
| LiDAR-Frames | `--out-dir/npy/frame_000000.npy` usw., `--out-dir/timestamps.csv` | Wiederverwendete Frame-Namen und CSV werden überschrieben; alte zusätzliche Frames bleiben möglich |
| Karten / Zeitreihen / Viewer | Plotly-, Matplotlib- oder Open3D-Darstellung | Kein allgemeiner automatischer HTML-/PNG-/Pointcloud-Dateiexport durch die Plot-Schalter |
| Wiki | `var/docs-site/` | Expliziter Build ersetzt den vorherigen vollständigen Stand; erzeugte Dateien bleiben ignoriert |

Der Kamera-`topic_slug` entsteht aus dem Topic ohne äußere Schrägstriche;
innere `/` werden durch `__` ersetzt. Bei `cache_dir: ./var/cache` liegt ein
Kamera-ZIP somit unter `./var/images/…`.

## JSON-Ergebnisse lesen und speichern

```bash
python scripts/main.py --config var/config.local.yaml --json > var/result.json
```

`var/` muss vorher vorhanden sein. Logs bleiben auf stderr. Die Umleitung legt
eine Zusammenfassung an und ersetzt bei Wiederholung die gleichnamige Datei;
sie ist noch kein vollständiges Manifest zur Reproduktion eines Laufs.
Bei älterer Windows PowerShell kann die Umleitung Text anders als UTF-8
kodieren; beim nachfolgenden Lesen die verwendete Shellkodierung berücksichtigen.

Zuerst Gesamtstatus und Exitcode prüfen, dann jeden angeforderten Schritt.
`artifacts` nennt erfolgreich ermittelte Ausgabeorte und ggf. Zähler. Tabellen
und Sensorpayloads im Arbeitsspeicher werden nicht vollständig serialisiert.
Ein Teilresultat kann brauchbare Dateien besitzen; eine Datei allein belegt
keinen vollständig erfolgreichen Auftrag. Fehlende Kennwerte sind `null`.
Details stehen in der [Pipeline-Referenz](../operations/pipeline.md).

## Metadaten-Snapshots

Ein Refresh validiert die vier Metadaten-/Zeitbereichs-Mappings mit Bagzuordnung
und exakten Zeitgrenzen und aktiviert sie gemeinsam über `metadata-current.json`.
Client, Pipeline und Dialog binden je Operation eine Generation.
Bei Schreib-/Validierungsfehler bleibt die vorige aktiv; der Refresh scheitert
trotzdem. `metadata-rejected.json` kann abgewiesene Daten enthalten und ist kein Cache.

Eigene Leser verwenden einmal `read_snapshot(cache_dir)` aus
`src.core.metadata_cache`, dann `snapshot.path("metadata.json")` usw.
Flache Legacydateien gelten nur ohne Zeiger. Ein kaputter Zeiger/fehlender
Generationsbestand ergibt `invalid_metadata_cache`, ohne stillen Rückfall.
Alte Generationen werden nicht automatisch gelöscht. Erst ohne aktive Leser
bereinigen. Atomarer Austausch verhindert gemischte Sektionen, schützt aber
nicht vor Hardware-/Dateisystemausfällen.

## Dateien erhalten und Kollisionen vermeiden

Nach erfolgreicher Akquisition speichert `data_store.save` vor Berechnungen/Plots.
Fehlschlag wird optional als `partial`/Exit 3 gemeldet; unabhängige Schritte
laufen weiter. Reine Metadatenläufe schreiben keinen Datenspeicher.
Alte Pickle-Caches durch erneute Akquisition in eine neue SQLite-Datei ersetzen.

Für Excel eigene Arbeitskopien, für parallele Standalone-Läufe getrennte
Cache-/Ausgabeziele verwenden. Kameraaufträge desselben Topics in derselben
Sekunde können kollidieren; direkte Kameraschreibfehler können Teildateien
hinterlassen. LAZ verwendet [Staging](../operations/http-client.md#groe-downloads-und-ergebnisdateien).
Vorhandene Dateien belegen keinen neuen Erfolg. Offene Vereinheitlichung:
Refactor-Plan.

Die Anleitung zur lokalen GNSS-Auswertung steht unter [GPS und Routenkarte](gps-route.md).
