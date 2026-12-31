---
translation_of: docs/operations/http-client.md
translation_source_sha256: fbb92badb51b65b730c7fe4a332e6cea7c2cefbb0e300ad09beea8ea847fc5b2
---

# HTTP client: configuration, errors and lifecycle {#http-client-konfiguration-fehler-und-lebenszyklus}

[`RosbagBackendClient`](../../src/core/rosbag_backend_client.py) is this
repository's transport layer for
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api), a separate
ROSbag data API that reads DB3/MCAP recordings on the server. The client uses
a Requests session at `backend.base_url`, decodes responses and releases its
HTTP resources. Construction validates locally and sends neither a probe nor cancellation.

![HTTP lifecycle: validate locally, session and request, always close the response and release the owned client; timeouts measure connection and read inactivity.](../assets/illustrations/http-client-lifecycle.svg)

## API requests used by this client {#genutzte-api-aufrufe}

After metadata retrieval, the enabled data requests, viewers and export jobs
determine which additional `db3_rest_api` endpoints are used:

| API request | Client use |
| --- | --- |
| `GET /health` | `ping()` checks service availability. Verify the contract separately from the reported version. |
| `GET /message_by_timestamp` | Fetch one exact reference or use the legacy nearest-time `get_PointCloud`. The study retains the split, integer nanoseconds and ordinal. |
| `GET /metadata` | **Select bags, topics and time ranges:** Save metadata and time ranges for original/result recordings as a local snapshot and populate selection fields |
| `GET /download_topic_data` | **Analyse GNSS/IMU, motors, wind and odometry:** Retrieve topic tables as Parquet/ZIP, decode to DataFrames and calculate or plot locally |
| `POST /camera_frames` | **Camera previews and streams:** Read ZIP pages with manifests and images, continue cursors and display images locally |
| `GET /topic_index`, `POST /pointcloud_frames` | **LiDAR viewer:** Obtain exact message references, retrieve selected point clouds in batches and display locally |
| `GET /sensor_configuration`, `POST /sensor_configuration`, `POST /cloud_georeference` | **Sensor frames and geographic placement:** Use server-side geometry diagnostics and transforms; unresolved geometry remains explicit |
| `POST /fetch_images` | Save images and a report as ZIP. Guard numeric JSON timestamps against JavaScript rounding. |
| `POST /force_quit` | Explicit global administration outside analysis. Retrieval scripts never call it automatically. |
| `GET /download_sonar_laz_tiles`, `GET /download_lidar_laz_tiles`, `GET /download_kiss_local_map_laz_tiles` | **LAZ export:** Have sonar, LiDAR or KISS point clouds exported on the API machine, download the ZIP and save it locally |

For a local URDF override, LiDAR export instead uses
`POST /download_lidar_laz_tiles` with `urdf_xml`. Selection parameters contain
server-side bag paths, topics and time windows; `paths.cache_dir` and download
destinations remain local client paths. The API produces the requested data
exports; this client produces metrics, Excel files, maps and viewers.

The [db3_rest_api OpenAPI contract](https://github.com/digitalsow/rosbag2-api/blob/main/docs/openapi.json)
defines complete parameters and schemas. The
[compatibility overview](api-compatibility.en.md) explains which of these
capabilities the running server must supply for the selected workflow.

## Timeouts {#timeouts}

Optional `backend.http` values:

```yaml
backend:
  base_url: http://localhost:5000
  http:
    connect_timeout_s: 5
    request_timeout_s: 300
    metadata_timeout_s: 300
    export_timeout_s: 1800
```

Connection: 5 s; general requests: 300 s; metadata: 300 s; exports: 1800 s.
Health and administrative stop use the short constructor read budget `timeout_s`
(default 5 s). Values must be finite and positive; unknown HTTP keys are rejected.
`timeout=None` uses finite defaults. Internal overrides set the read budget or,
as a two-item tuple, both budgets.

Timeouts measure connection/read inactivity, not total duration. Disconnection
does not establish that server work stopped. Automatic retries and redirects
are disabled because GET may trigger exports. Download URLs must share the
configured origin; `base_url` accepts no credentials, query or fragment.

## Error contract {#fehlervertrag}

`RosbagApiError` is a `RuntimeError` carrying `code`, `method`, `endpoint`,
`status_code`, `retry_after` and run/request identifiers.

| Code | Meaning |
| --- | --- |
| `busy` | HTTP 429; no automatic stop/retry |
| `http_error` | Other HTTP errors, including redirects |
| `timeout`, `connection_error`, `request_error` | Transport failure; server state may be unknown |
| `invalid_response` | Invalid response structure/JSON or Content-Length |
| `client_closed` | Access after `close()` |
| `download_limit`, `incomplete_download` | Size limit or mismatched actual download length |

Camera pages additionally retain known API codes such as `camera_source_changed`;
unknown codes remain `http_error`. This is not generalized to older routes.
Error details read at most 512 body bytes and display at most 300 characters;
administrative tokens are redacted. `__cause__` preserves the Requests cause.
File/ZIP/Parquet/NPZ decoding failures retain their original exceptions.
Overall status and partial results: [pipeline](pipeline.en.md).

## Lifecycle and probe {#lebenszyklus-und-probe}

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

The context closes the session on exceptions/Ctrl+C; alternatively use `close()`
in `finally`. Closing is idempotent; reuse afterwards is invalid. Responses close
even after streaming errors. Use a separate client per thread.

`ping()` checks `/health` for `status="ok"`; only HTTP 404 triggers the legacy
four-section `/metadata` fallback. This can scan bags and fail while busy. Other
errors return False. The probe neither establishes free capacity nor writes a
cache. The CLI uses its already required metadata request.

`force_quit(silent=False, token=None)` is explicit **global** administration
without job/ownership guarantees; normal methods never call it. Token setup:
[backend](../usage/configuration.en.md#backend). Never version secrets.
`silent=True` returns False on backend failures and logs only code/status.

## Test environment and remaining limits {#testumgebung-und-verbleibende-grenzen}

[Repository validation](repository-validation.en.md) owns setup and check commands.
Local HTTP/format fixtures do not replace native API/ROS checks. Supported
formats: [DB3/MCAP](api-formats.en.md).

## Run correlation and phase measurements {#laufzuordnung-und-phasenmessungen}

Each run has a `run_id`; requests send `X-Run-ID` and `X-Client-Request-ID`.
A valid `X-Request-ID` (at most 128 characters, letters/digits/`._:-`) becomes
`api_request_id`; otherwise it remains unknown. Logs contain method, path, IDs,
status, bytes and completion state, without parameters, cursors, bodies or
authentication headers.

| Phase | Boundary |
| --- | --- |
| `http.headers` | Call to response headers, including server preparation |
| `http.download` | Body-read time excluding processing between chunks |
| `http.first_body_observed` | Call to first consumed body chunk; not network TTFB |
| `http.bytes` | Consumed bytes, potentially decompressed by Requests |
| `json.decode`, `parquet.decode`, `camera.decode`, `pointcloud.decode` | Local decoding |

`closed_early` does not confirm export completion. Buffered responses receive no
invented network timing. Aggregation: [diagnostic metrics](diagnostics.en.md).

## Large downloads and result files {#groe-downloads-und-ergebnisdateien}

Tables/indexes and Parquet ZIP entries buffer up to 8 MiB in RAM, then spool to
temporary storage. Parquet is read in 65,536-row blocks; complete DataFrames
still require memory for the whole table.
[Block iterator](../development/getting-started.en.md#tabellen-blockweise-auswerten).

`backend.http.max_download_bytes` limits downloads and total uncompressed ZIP
entries to 8589934592 bytes (8 GiB) by default, configurable as a positive
integer. Provide enough temporary/output space. With Content-Encoding, decoded
body size is bounded without comparison to compressed Content-Length.
Responses and spools close on failure/cancellation.

ZIP file exports stage beside their destination; traversal, symlinks and duplicate
archive paths are rejected. ZIP and extraction are exchanged together; exchange
failure restores the previous state. A persistent `.zip.lock` prevents concurrent
publication. Hard process termination can leave staging files or an interrupted
exchange. Metadata has a separate [snapshot contract](../usage/outputs.en.md#metadaten-snapshots).
