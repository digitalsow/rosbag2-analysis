# Kompatibilität mit db3_rest_api {#kompatibilitat-mit-der-daten-api}

Der Standardablauf dieses Clients verwendet
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api), einen separat
gestarteten HTTP-Dienst zum Lesen von ROS-2-Bags in DB3 und MCAP. Er übernimmt
Storagezugriff, ROS-Decodierung und Datenexporte; dieser Client übernimmt
Auswertung und Darstellung. Die [Aufrufübersicht](http-client.md#genutzte-api-aufrufe)
ordnet die Endpunkte den Clientfunktionen zu.

Maßgeblich sind deren [OpenAPI-Vertrag](https://github.com/digitalsow/rosbag2-api/blob/main/docs/openapi.json)
und die tatsächlich gestartete Serverrevision. Die folgende Übersicht nennt
erwartete Fähigkeiten und Grenzen; sie ist keine pauschale Freigabe beliebiger
DB3-/MCAP-Dateien oder älterer Serverstände.

## Nummerierte Modulstände

Die konkrete kompatible Basis und das Vorgehen bei Versionswechseln stehen in
[Versionierung und Kompatibilität](../development/versioning.md).
`GET /health` liefert zusätzlich die API-Version; sie aktiviert keine
automatische Aushandlung.

## Fähigkeiten und Fallbacks

| Bereich | Erwarteter Vertrag | Kompatibilität und Grenze |
| --- | --- | --- |
| Health | `/health` mit JSON `status: ok` | Nur bei HTTP 404 wird `/metadata` als Legacy-Probe verwendet; keine Zusage freier Exportkapazität |
| Metadaten | Vier Mapping-Sektionen für Original-/Postprocessing-Metadaten und Zeitbereiche | Zeitbereiche als ISO-Strings; rohe ns-Zahlen sind hier nicht unterstützt, auch nicht bei MCAP |
| Tabellen | Parquet oder ZIP mit Parquet-Einträgen | Arrow-Attribute `rosbag_topic`/`rosbag_kind` erhalten Topic-Namen; Legacy-Dateinamen dienen als Fallback |
| Sensorkonfiguration | `/sensor_configuration`, Schema `1.0` | Bagbezogene Diagnose, Revision und zeitbezogene Transformationsmatrizen; kein Legacy-Profilfallback |
| Lokaler URDF-Override | POST auf `/sensor_configuration` und `/download_lidar_laz_tiles`, JSON `urdf_xml` | Erfordert den XML-POST-Vertrag; kein Fallback auf Serverpfade oder GET mit XML in der URL |
| LiDAR-Index | ZIP-/Parquet mit `bag_directory`, exakten ns und Split-/Ordinalreferenzen | Client begrenzt auf ein Bag und prüft die Quellen |
| LiDAR-Viewer | `POST /pointcloud_frames` mit exakten Referenzen | Begrenzte Pakete; Quellen und Referenzen prüfen statt Nachrichten anhand gerundeter Zeiten zu erraten |
| Geografischer Punktwolkenbezug | `POST /cloud_georeference` | Kartenbezug bei belegten Quellen; `estimated` oder `unavailable`, kein erfundener Ersatz bei fehlender Auflösung |
| Tabellenabruf | `/download_topic_data` mit `bag_directory`, je Topic nach exakter Aufnahmezeit sortiert | GNSS/IMU, Motoren und Wind verwenden `paths.rosbag_dir`; nachverarbeitete Odometrie verwendet optional `paths.post_process_rosbag_dir`. Kein Fallback auf sammlungsweite Suche; laufende API entsprechend aktualisieren |
| Kamera-Index DB3 | Exakte ns, Quellverzeichnis, Split, Topic, echte `message_id` | Nullable Integer erhält große IDs ohne Float-Rundung |
| Kamera-Index MCAP | Gleiche Quellreferenz, keine erfundene SQL-ID, `timestamp_ordinal` | `message_id` darf null sein; gleiche Zeitpunkte brauchen zusätzliche Eindeutigkeit |
| Kamera-Viewer | `POST /camera_frames`, Manifest `1.0`, gebundene Cursor | Begrenzte ZIP-Seiten ohne Gesamtindex; ns und DB3-IDs als Dezimalstrings. Kein automatischer Legacy-Fallback bei fehlendem Endpunkt |
| Bildpaket | `/fetch_images` mit vollständigen Referenzen und Exportbericht | Fehlende/mehrdeutige Referenzen sind Fehler; Bericht ist keine Bilddatei |
| PointCloud2 | Fields, Datentypen, Endianness, `count`, `row_step` | Decoder berücksichtigt Layout/Padding; konkrete Sensorprofile sind zusätzlich zu prüfen |
| Einzelwolke | `message_by_timestamp` mit `timestamp_ns`, Split, Ordinal und ggf. ID; Antwort mit Frame und Referenz | Viewer und Frame-CLI verwenden exakte Referenzen; Legacy-`get_PointCloud` bleibt ein Näherungsabruf |
| Leere LiDAR-Frames | Gültige PointCloud2 mit null Punkten | Reine Leerläufe liefern Warnung und Zähler. LAZ kann ein Manifest ohne Punktdateien liefern |
| LAZ | Entsprechender API-Export mit Bag-/Exportpfaden | Server muss die Pfade und benötigten ROS-/Exportabhängigkeiten besitzen |
| Belegung / Abbruch | HTTP 429 wird sichtbar zurückgegeben | Kein automatischer Retry, kein automatischer globaler Stop, keine Remote-Cancel-Garantie pro Auftrag |

GNSS-/Odometrie-Tabellen behalten die serverseitige Zeilenreihenfolge. Der Client
normalisiert weiterhin ältere textuelle Zeitspalten, sortiert und kopiert aber
nicht die gesamte Tabelle erneut. Exakte `bag_timestamp_ns` bleiben erhalten.
Der LiDAR-Index kommt als getrennte Topic-Tabellen; deren clientseitiges globales
Zusammenführen ist eine andere Aufgabe als die entfernte doppelte Tabellensortierung.

DB3 und MCAP unterscheiden sich vor allem bei der Identität einzelner
Nachrichten. Eine erfolgreiche Index-Decodierung beweist weder ein passendes
Kalibrierungsprofil noch die korrekte Bag-Zuordnung jedes weiteren API-Aufrufs.
Tabellen, Indizes, Kameraseiten und Punktwolkenabrufe verwenden eine explizite
Bag-/Quellidentität. Das UI-Label allein ersetzt diese Identität nicht. Die vier
Metadaten-Sektionen beschreiben dagegen den gesamten freigegebenen Bestand.

## Referenz und Prüfumfang

Maßgeblich ist der tatsächlich laufende API-Prozess. Die obige Tabelle nennt
benötigte Fähigkeiten; ein Checkout, Datum oder erfolgreicher Health-Request
weist sie nicht automatisch nach. Für den Kamera-Viewer muss der Service den
Seitenendpunkt anbieten, für lokale URDF-Overrides den XML-POST-Vertrag.
Die [Kamera-Anleitung](../usage/camera.md) und der API-
[Sensorvertrag](https://github.com/digitalsow/rosbag2-api/blob/main/docs/sensor-configuration.md)
beschreiben die jeweiligen Grenzen. Historische Basisrevisionen bleiben in
den datierten Arbeitsnachweisen unter `docs/reports/`.

Client-Regressionen unter `tests/test_rosbag_backend_client.py` und
`tests/test_api_formats_contract.py` prüfen Transportfehler, Parquet-/ZIP-/NPZ-
Formate, große nullable IDs, exakte Nanosekunden und Punktwolkenlayouts mit
lokalen Fixtures. Die API besitzt zusätzlich gemeinsame Roundtrip-Tests unter
`api/tests/test_client_roundtrip.py`. Deren aktueller Lauf muss auf API-Seite
separat erfolgen; lokale Clienttests belegen keinen nativen ROS-/Proxy-/Lastbetrieb.
`test_lidar_context.py`, `test_lidar_client.py` und `test_viewer_outcomes.py`
prüfen zusätzlich Epochengrenzen, variable Sensoranzahl, exakte Frame-Abrufe,
Leerläufe und Viewer-Cleanup mit isolierten Fixtures/Fakes. Die Kameratests
`test_camera_pages.py`, `test_camera.py` und `test_camera_viewer.py` prüfen
Seitenmanifest, Cursorfolge, Quellidentität, Decoder und Worker-Abbruch.

Prüfaufrufe stehen unter [Repository-Validierung](repository-validation.md).
Die technischen Felder erklärt die [Formatreferenz](api-formats.md).

## Nach einem API-Wechsel

1. Gestartete Serverrevision und benötigte Endpunkte mit der API-Dokumentation
   abgleichen; ein geänderter Checkout aktualisiert keinen laufenden Prozess.
2. Client erneut starten, damit die vier lokalen Metadaten-Dateien frisch
   abgefragt werden. Manuelles Löschen ist dafür nicht erforderlich.
3. Zuerst Metadaten prüfen, dann einen kleinen eigenen Auftrag mit den
   benötigten Sensorformaten ausführen und Quellidentität/Qualität kontrollieren.
4. Bei unerwarteten Formaten anhand der [Fehlersuche](../usage/troubleshooting.md)
   Client- und Servermeldungen abgleichen.

Eine automatische Versionsverhandlung ist nicht implementiert.
