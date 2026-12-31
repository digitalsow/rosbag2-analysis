# DB3-/MCAP-API-Formate

Diese Seite erklärt, wie der Client Antworten der ROSbag-Daten-API
`db3_rest_api` decodiert. Die [Kompatibilitätsübersicht](api-compatibility.md) benennt erwartete
Serverfähigkeiten und Prüfgrenzen. HTTP-Ressourcenbesitz und Timeouts bleiben im
[HTTP-Client](http-client.md) beschrieben; Pipeline-Ergebnisse in [pipeline.md](pipeline.md).

![Exakte Nachrichtenidentität über DB3 und MCAP: Bag, Split, Topic, Aufnahmezeit, Ordinal und nullable DB3-ID bleiben bis zum geprüften Einzelabruf erhalten.](../assets/illustrations/exact-message-references.svg)

## Parquet und Index

api_formats.parquet_frames versteht eine einzelne Parquet-Datei und ZIPs mit
Parquet-Einträgen. Der Client verwendet rosbag_topic und rosbag_kind aus den
Arrow-Schemametadaten für den Namespace und erhält damit Original-Topic-Namen,
auch mit Doppelunterstrichen. Alte Dateinamen bleiben als Fallback unterstützt.

get_lidar_timestamps liefert ein DataFrame aus dem Index-ZIP und ist auch der
Methodenname im LiDAR-Frame-CLI. get_camera_timestamps fragt unit=ns,
include_split=true und include_msg_id=true an; im Topic-Namespace liegt das
DataFrame unter index. Die Spalte message_id wird als Pandas Int64 eingelesen,
damit null-Werte keine int64-IDs in ungenaue float64-Werte verwandeln.

## Bildreferenzen

Indexzeilen tragen directory, split, topic, timestamp_ns und timestamp_ordinal.
Bei DB3 ist message_id die tatsächliche SQLite-ID; bei MCAP ist sie null.
normalize_image_items bewahrt die Referenz und wandelt MCAP-Zeilen ohne erfundene
SQL-ID in JSON um. timestamp_ns ist die exakte Aufnahmezeit; eine gerundete
ms-Anzeige darf sie nicht ersetzen. Gleiche MCAP-Zeiten benötigen ordinal, gleiche
Splitnamen in mehreren Bags directory. Floats mit verlorener ID-/ns-Präzision
werden abgelehnt.

fetch_images_bundle und download_camera_images_zip reichen
diese Quellidentität weiter. Der Kamera-ZIP-Job zählt export_report.json nicht
als Bild. Der Bericht ordnet die tatsächlichen Dateien ihren Referenzen zu.
Ungültige, fehlende oder mehrdeutige Referenzen liefern einen Fehler statt eines
Ersatzbilds oder eines unvollständigen erfolgreichen Bundles.

`get_camera_index` begrenzt `/topic_index` zusätzlich auf `bag_directory` und
die explizite Mehrkamera-Auswahl. Es gibt keine Namenspräferenz für links/rechts.
`get_camera_frame` prüft `export_report.json` auf Vollständigkeit und Übereinstimmung
mit der Einzelreferenz, bevor die dort angegebene Bilddatei decodiert wird.
Diese bisherigen Methoden bleiben für Index-/Exportaufrufe erhalten.

Der Kamera-Viewer nutzt `POST /camera_frames` mit Manifest `1.0`, ohne
vorherigen Index. ZIP-Größe, Manifest, Einträge, CRC, Seitenauswahl und physische
Reihenfolge werden geprüft. Zeitstempel und DB3-IDs dieses Endpunkts sind
Dezimalstrings; der Client konvertiert sie direkt in Python-Ganzzahlen. Die
Ganzzahlverträge der bisherigen Endpunkte bleiben unverändert. Eine Folge von
Seiten muss dieselbe Quellsignatur und dasselbe Splitinventar besitzen; Cursor
bleiben opaque und gelten nur für diese Auswahl. Raw-Image-NPZ berücksichtigt
Encoding, Endianness und Zeilenpadding. Vorschau und Stream teilen den Decoder;
[Nutzungsweg und unterstützte Formate](../usage/camera.md).

## Punktwolken

structured_pointcloud berücksichtigt Endianness, Field.count und row_step-Padding.
`get_pointcloud_frame` verwendet diesen Layoutdecoder und übermittelt
`timestamp_ns`, Split, Ordinal und gegebenenfalls DB3-ID. Antwortreferenz und
Aufnahmezeit werden geprüft. Der Viewer und die Frame-CLI verwenden diesen
exakten Weg. Die Legacy-Methode `get_PointCloud` bleibt für alte Aufrufer eine
Suche innerhalb ±1 Sekunde mit Mikrosekunden-Eingabe.

Leere Clouds werden als `(0, 3)` akzeptiert; gültiges Zeilenpadding ist möglich.
Ungültige Layouts oder widersprüchliche Leerkennzeichen bleiben Fehler.
Der LiDAR-Index fordert `bag_directory`, `unit=ns` und Quellreferenzen an.
Er ist von der Geometriediagnose getrennt. Seine `sensor_selection`-Attribute
erhalten Bag und Aufnahmezeitfenster für den späteren Geometrieabruf durch den
Viewer; ein reiner Index-/Raw-Frame-Abruf fordert keine Sensorkonfiguration an.

`/sensor_configuration` muss Schema `1.0` liefern. Der Client verwendet die
aufgelösten Matrizen je beobachtetem Frame und Konfigurationsepoche, ausgewählt
nach exakter Aufnahmezeit. Es gilt `p_target = R * p_source + t`, Meter und
homogene 4×4-Matrizen. URDF-/TF-Parsing und Override-Priorität gehören der API;
unaufgelöste Epochen werden nicht durch ältere erfolgreiche Matrizen ersetzt.
Der [LiDAR-Nutzungsweg](../usage/lidar.md) erklärt Auswahl und Overrides.

Ohne Override bleibt `GET /sensor_configuration` nutzbar. Mit lokaler URDF sendet
der Client `POST /sensor_configuration` und `POST /download_lidar_laz_tiles` mit
`{"urdf_xml": "vollständiges XML"}` als JSON-Body. Alle Auswahl-/Exportoptionen
bleiben Query-Parameter. `urdf_path` wurde entfernt. Das Antwortfeld `override`
enthält `source="request"`, SHA256, XML und Kanten, ohne Dateipfad. Der Client liest
die Datei einmal pro Clientinstanz; Diagnose und Export erhalten dieselbe Kopie.

## Prüfen

Prüfaufrufe stehen zentral unter
[Repository-Validierung](repository-validation.md#entwicklungsprufungen).

test_api_formats_contract.py prüft große nullable IDs, exakte ns, organisierte
Big-endian-Wolken und den MCAP-Kamera-ZIP-Job. Im API-Repository prüft
api/tests/test_client_roundtrip.py echte Flask-Services, DB3/MCAP, CDR, PNG,
Index-Parquet und diesen Client gemeinsam. Diese lokalen Tests ersetzen keinen
nativen ROS-, TCP-/Proxy- oder Lasttest. Nach API-Änderungen Server neu starten und Metadaten
aktualisieren; Client-Cache-Refresh bleibt im bestehenden Startablauf.
