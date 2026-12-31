# HTTP-Client: Konfiguration, Fehler und Lebenszyklus

[`RosbagBackendClient`](../../src/core/rosbag_backend_client.py) ist die
Transportschicht dieses Repositories zur
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api). Diese separate
ROSbag-Daten-API liest DB3-/MCAP-Aufzeichnungen auf dem Server. Der Client
verwendet eine Requests-Session an `backend.base_url`, decodiert die Antworten
und gibt seine HTTP-Ressourcen frei. Konstruktion prüft nur lokal;
sie sendet weder Probe noch Abbruch.

![HTTP-Lebenszyklus: lokal prüfen, Session und Request, Response immer schließen und den eigenen Client freigeben; Timeouts messen Verbindung und Leseinaktivität.](../assets/illustrations/http-client-lifecycle.svg)

## Genutzte API-Aufrufe

Nach dem Metadatenabruf bestimmen die aktivierten Datenabfragen, Viewer und
Exportjobs, welche weiteren Endpunkte von `db3_rest_api` verwendet werden:

| API-Aufruf | Verwendung im Client |
| --- | --- |
| `GET /health` | `ping()` prüft den Dienst. Die Versionsangabe ersetzt keine Vertragsprüfung. |
| `GET /message_by_timestamp` | Einzelabruf mit exakter Referenz oder zeitliche Näherung im älteren `get_PointCloud`. Für die Studie sind Split, ganzzahlige Nanosekunden und Ordinal entscheidend. |
| `GET /metadata` | **Bags, Topics und Zeiträume auswählen:** Metadaten und Zeitbereiche für Original-/Ergebnisaufnahmen lokal als Snapshot speichern und Auswahlfelder füllen |
| `GET /download_topic_data` | **GNSS/IMU, Motoren, Wind und Odometrie auswerten:** Topic-Tabellen als Parquet/ZIP laden, in DataFrames decodieren und lokal berechnen oder plotten |
| `POST /camera_frames` | **Kamera-Vorschau und Stream:** ZIP-Seiten mit Manifest und Bildern lesen, Cursor fortsetzen und Bilder lokal anzeigen |
| `GET /topic_index`, `POST /pointcloud_frames` | **LiDAR-Viewer:** Exakte Nachrichtenreferenzen ermitteln, ausgewählte Punktwolken paketweise laden und lokal darstellen |
| `GET /sensor_configuration`, `POST /sensor_configuration`, `POST /cloud_georeference` | **Sensorframes und Kartenbezug:** Serverseitige Geometriediagnose und Transformationen verwenden; fehlende Auflösung bleibt sichtbar |
| `POST /fetch_images` | Bilder als ZIP mit Exportbericht speichern. Numerische JSON-Zeitwerte vor einer Rundung durch JavaScript schützen. |
| `POST /force_quit` | Explizite globale Administration außerhalb der Auswertung. Kein automatischer Aufruf durch die Abrufskripte. |
| `GET /download_sonar_laz_tiles`, `GET /download_lidar_laz_tiles`, `GET /download_kiss_local_map_laz_tiles` | **LAZ-Export:** Sonar-, LiDAR- oder KISS-Punktwolken auf dem API-Rechner exportieren lassen, ZIP herunterladen und lokal ablegen |

Bei einem lokalen URDF-Override verwendet der LiDAR-Export stattdessen
`POST /download_lidar_laz_tiles` mit `urdf_xml`. Auswahlparameter enthalten
serverseitige Bag-Pfade, Topics und Zeitfenster; `paths.cache_dir` und die
Downloadziele bleiben lokale Clientpfade. Die API erzeugt die angeforderten
Datenexporte; Kennwerte, Excel-Dateien, Karten und Viewer erzeugt dieser Client.

Vollständige Parameter und Schemas definiert der
[OpenAPI-Vertrag der db3_rest_api](https://github.com/digitalsow/rosbag2-api/blob/main/docs/openapi.json).
Die [Kompatibilitätsübersicht](api-compatibility.md) erklärt, welche dieser
Fähigkeiten der laufende Server für den gewählten Ablauf bereitstellen muss.

## Timeouts

Optionale Werte unter `backend.http`:

```yaml
backend:
  base_url: http://localhost:5000
  http:
    connect_timeout_s: 5
    request_timeout_s: 300
    metadata_timeout_s: 300
    export_timeout_s: 1800
```

Verbindung: 5 s; allgemeine Abrufe: 300 s; Metadaten: 300 s; Exporte: 1800 s.
Health und administrativer Stop verwenden das kurze Konstruktor-Lesebudget
`timeout_s` (Default 5 s). Werte müssen endlich und positiv sein; unbekannte
HTTP-Schlüssel werden abgelehnt. `timeout=None` verwendet endliche Defaults.
Interne Overrides setzen das Lese- oder als Zweiertupel beide Budgets.

Timeouts messen Verbindung/Leseinaktivität, keine Gesamtdauer. Ein Abbruch
belegt keinen Stopp der Serverarbeit. Automatische Retries und Redirects sind
deaktiviert, da auch GET Exporte auslösen kann. Download-URLs müssen dieselbe
Origin verwenden; `base_url` darf keine Credentials, Query oder Fragmente enthalten.

## Fehlervertrag

`RosbagApiError` ist ein `RuntimeError` mit `code`, `method`, `endpoint`,
`status_code`, `retry_after` und Lauf-/Anfragekennungen.

| Code | Bedeutung |
| --- | --- |
| `busy` | HTTP 429; kein automatischer Stop/Retry |
| `http_error` | Andere HTTP-Fehler, einschließlich Redirects |
| `timeout`, `connection_error`, `request_error` | Transportfehler; Serverzustand gegebenenfalls unbekannt |
| `invalid_response` | Ungültige Antwortstruktur/JSON oder Content-Length |
| `client_closed` | Zugriff nach `close()` |
| `download_limit`, `incomplete_download` | Größenlimit bzw. abweichende tatsächliche Downloadlänge |

Kameraseiten übernehmen zusätzlich bekannte API-Codes wie `camera_source_changed`;
unbekannte Codes bleiben `http_error`. Das gilt nicht pauschal für ältere Routen.
Fehlerdetails lesen höchstens 512 Bodybytes und zeigen höchstens 300 Zeichen;
administrative Tokens werden redigiert. `__cause__` erhält die Requests-Ursache.
Datei-/ZIP-/Parquet-/NPZ-Decodefehler behalten ihre ursprünglichen Exceptions.
Gesamtstatus und Teilresultate: [Pipeline](pipeline.md).

## Lebenszyklus und Probe

```python
from src.core.rosbag_backend_client import RosbagApiError, RosbagBackendClient

with RosbagBackendClient(cfg) as client:
    try:
        metadata, ranges, post_metadata, post_ranges = client.fetch_metadata()
    except RosbagApiError as error:
        if error.code == "busy":
            print("API belegt; später erneut versuchen")
        else:
            raise
```

Der Kontext schließt die Session auch bei Exceptions/Ctrl+C; alternativ
`close()` in `finally`. Schließen ist idempotent, Wiederverwendung danach
unzulässig. Responses werden auch bei Streamingfehlern geschlossen.
Pro Thread einen eigenen Client verwenden.

`ping()` prüft `/health` auf `status="ok"`; nur HTTP 404 löst den Legacy-
Fallback auf vierteilige `/metadata` aus. Dieser kann Bags scannen und an Busy
scheitern. Andere Fehler liefern False. Die Probe belegt keine freie Kapazität
und schreibt keinen Cache. Die CLI nutzt ihren ohnehin nötigen Metadatenabruf.

`force_quit(silent=False, token=None)` ist explizite, **globale** Administration
ohne Job-/Besitzgarantie; normale Methoden rufen sie nie auf. Tokenkonfiguration:
[Backend](../usage/configuration.md#backend). Secrets nicht versionieren.
`silent=True` liefert bei Backendfehlern False und loggt nur Code/Status.

## Testumgebung und verbleibende Grenzen

[Repository-Validierung](repository-validation.md) bündelt Einrichtung und
Prüfaufrufe. Lokale HTTP-/Format-Fixtures ersetzen native API-/ROS-Prüfungen nicht.
Unterstützte Formate: [DB3/MCAP](api-formats.md).

## Laufzuordnung und Phasenmessungen

Jeder Lauf hat eine `run_id`; Requests senden `X-Run-ID` und
`X-Client-Request-ID`. Ein gültiger `X-Request-ID` (höchstens 128 Zeichen,
Buchstaben/Ziffern/`._:-`) wird `api_request_id`, andernfalls bleibt sie unbekannt.
Logs enthalten Methode, Pfad, IDs, Status, Bytezahl und Abschlusszustand;
keine Parameter, Cursor, Bodies oder Authentifizierungsheader.

| Phase | Messgrenze |
| --- | --- |
| `http.headers` | Aufruf bis Response-Header, einschließlich Servervorbereitung |
| `http.download` | Body-Lesezeiten ohne Verarbeitung zwischen Chunks |
| `http.first_body_observed` | Aufruf bis erster konsumierter Bodychunk; keine Netzwerk-TTFB |
| `http.bytes` | Konsumierte, gegebenenfalls durch Requests dekomprimierte Bytes |
| `json.decode`, `parquet.decode`, `camera.decode`, `pointcloud.decode` | Lokale Decodierung |

`closed_early` bestätigt keinen Exportabschluss. Gepufferte Antworten erhalten
keine erfundene Netzwerkmessung. Aggregation: [Diagnosemetriken](diagnostics.md).

## Große Downloads und Ergebnisdateien

Tabellen/Indizes und Parquet-ZIP-Einträge puffern bis 8 MiB im RAM, danach
im Temp-Dateisystem. Parquet wird in 65.536-Zeilen-Blöcken gelesen; vollständige
DataFrames brauchen dennoch den gesamten Tabellenspeicher.
[Blockiterator](../development/getting-started.md#tabellen-blockweise-auswerten).

`backend.http.max_download_bytes` begrenzt Downloads und die Summe entpackter
ZIP-Einträge auf standardmäßig 8589934592 Bytes (8 GiB), erhöhbar als positive
Ganzzahl. Genügend Temp-/Ausgabeplatz vorsehen. Bei Content-Encoding wird der
dekodierte Body begrenzt und nicht gegen die komprimierte Content-Length geprüft.
Responses und Spools werden bei Fehler/Abbruch geschlossen.

ZIP-Dateiexporte werden neben dem Ziel gestaged; Traversal, Symlinks und doppelte
Archivpfade werden abgelehnt. ZIP und Extraktion werden gemeinsam ausgetauscht;
bei Austauschfehler wird der alte Stand wiederhergestellt. Eine bleibende
`.zip.lock` verhindert parallele Veröffentlichung. Harte Prozessabbrüche können
Staging-Reste oder einen unterbrochenen Austausch hinterlassen.
Metadaten verwenden einen eigenen [Snapshotvertrag](../usage/outputs.md#metadaten-snapshots).
