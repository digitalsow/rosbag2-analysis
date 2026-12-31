---
translation_of: docs/operations/api-compatibility.md
translation_source_sha256: 10ca08a6433a874da0c8421a53379dd9b99502ba6906ed30dbaf8c10acbbf546
---

# Compatibility with db3_rest_api {#kompatibilitat-mit-der-daten-api}

This client's standard workflow uses
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api), a separately
started HTTP service for reading ROS 2 bags in DB3 and MCAP. It handles storage
access, ROS decoding and data exports; this client handles analysis and display.
The [request overview](http-client.en.md#genutzte-api-aufrufe) maps endpoints to
client functions.

Its [OpenAPI contract](https://github.com/digitalsow/rosbag2-api/blob/main/docs/openapi.json)
and the server revision actually running are authoritative. The overview below
lists expected capabilities and limits; it is not blanket approval of arbitrary
DB3/MCAP files or older server versions.

## Numbered module versions {#nummerierte-modulstande}

The specific compatible baseline and procedure for version changes are under
[versioning and compatibility](../development/versioning.en.md).
`GET /health` additionally returns the API version; this does not enable
automatic negotiation.

## Capabilities and fallbacks {#fahigkeiten-und-fallbacks}

| Area | Expected contract | Compatibility and limit |
| --- | --- | --- |
| Health | `/health` with JSON `status: ok` | Only HTTP 404 triggers `/metadata` as a legacy probe; no guarantee of free export capacity |
| Metadata | Four mapping sections for original/postprocessing metadata and time ranges | Time ranges as ISO strings; raw ns numbers are not supported here, including with MCAP |
| Tables | Parquet or ZIP with Parquet entries | Arrow attributes `rosbag_topic`/`rosbag_kind` preserve topic names; legacy filenames serve as fallback |
| Sensor configuration | `/sensor_configuration`, schema `1.0` | Bag-specific diagnostics, revision and time-dependent transformation matrices; no legacy profile fallback |
| Local URDF override | POST to `/sensor_configuration` and `/download_lidar_laz_tiles`, JSON `urdf_xml` | Requires the XML POST contract; no fallback to server paths or GET with XML in the URL |
| LiDAR index | ZIP/Parquet with `bag_directory`, exact ns and split/ordinal references | Client restricts retrieval to one bag and validates sources |
| LiDAR viewer | `POST /pointcloud_frames` with exact references | Bounded batches; verify sources and references rather than guessing messages from rounded times |
| Geographic point-cloud placement | `POST /cloud_georeference` | Placement from supported recorded sources; `estimated` or `unavailable`, without inventing a substitute when unresolved |
| Table retrieval | `/download_topic_data` with `bag_directory`, sorted by exact recording time per topic | GNSS/IMU, motors and wind use `paths.rosbag_dir`; postprocessed odometry optionally uses `paths.post_process_rosbag_dir`. No fallback to collection-wide searches; update the running API accordingly |
| Camera index DB3 | Exact ns, source directory, split, topic, real `message_id` | Nullable integers preserve large IDs without float rounding |
| Camera index MCAP | Same source reference, no invented SQL ID, `timestamp_ordinal` | `message_id` may be null; equal times need additional disambiguation |
| Camera viewer | `POST /camera_frames`, manifest `1.0`, bound cursors | Bounded ZIP pages without a complete index; ns and DB3 IDs as decimal strings. No automatic legacy fallback if the endpoint is missing |
| Image bundle | `/fetch_images` with complete references and export report | Missing/ambiguous references are errors; the report is not an image file |
| PointCloud2 | Fields, data types, endianness, `count`, `row_step` | Decoder respects layout/padding; specific sensor profiles need additional checks |
| Single point cloud | `message_by_timestamp` with `timestamp_ns`, split, ordinal and optional ID; response with frame and reference | Viewer and frame CLI use exact references; legacy `get_PointCloud` remains an approximate retrieval |
| Empty LiDAR frames | Valid PointCloud2 with zero points | Empty-only runs provide a warning and counters. LAZ may return a manifest without point files |
| LAZ | Corresponding API export with bag/export paths | Server must have the paths and necessary ROS/export dependencies |
| Busy / cancellation | HTTP 429 is explicitly surfaced | No automatic retry, no automatic global stop, no per-job remote cancellation guarantee |

GNSS/odometry tables preserve server-side row order. The client still normalises
older textual time columns, but does not sort and copy the whole table again.
Exact `bag_timestamp_ns` values are preserved. The LiDAR index arrives as
separate topic tables; their client-side global merge is a different task from
the removed duplicate table sorting.

DB3 and MCAP differ primarily in individual message identity. Successful index
decoding establishes neither a suitable calibration profile nor correct bag
assignment for every subsequent API call. Tables, indexes, camera pages and
point cloud retrieval use explicit bag/source identity. The UI label alone
does not replace this identity. The four metadata sections instead describe
the entire permitted collection.

## Reference and scope of checks {#referenz-und-prufumfang}

The API process actually running is authoritative. The table above lists
required capabilities; a checkout, date or successful health request does not
automatically establish them. For the camera viewer, the service must offer
the page endpoint; local URDF overrides require the XML POST contract.
The [camera guide](../usage/camera.en.md) and API
[sensor contract](https://github.com/digitalsow/rosbag2-api/blob/main/docs/sensor-configuration.md)
describe the respective boundaries. Historical baseline revisions remain in
dated work reports under `docs/reports/`.

Client regressions under `tests/test_rosbag_backend_client.py` and
`tests/test_api_formats_contract.py` check transport errors, Parquet/ZIP/NPZ
formats, large nullable IDs, exact nanoseconds and point cloud layouts using
local fixtures. The API additionally has shared round-trip tests under
`api/tests/test_client_roundtrip.py`. Their current execution must be performed
separately on the API side; local client tests do not establish native
ROS/proxy/load operation.
`test_lidar_context.py`, `test_lidar_client.py` and `test_viewer_outcomes.py`
additionally check epoch boundaries, variable sensor counts, exact frame
retrieval, empty-only runs and viewer cleanup with isolated fixtures/fakes.
Camera tests `test_camera_pages.py`, `test_camera.py` and
`test_camera_viewer.py` check page manifests, cursor sequences, source identity,
decoders and worker cancellation.

Check commands are under [repository validation](repository-validation.en.md).
The [format reference](api-formats.en.md) explains technical fields.

## After an API change {#nach-einem-api-wechsel}

1. Compare the running server revision and required endpoints with API
   documentation; a changed checkout does not update a running process.
2. Restart the client so that the four local metadata files are retrieved
   afresh. Manual deletion is not required for this.
3. Check metadata first, then run a small job of your own with the required
   sensor formats and inspect source identity/quality.
4. For unexpected formats, compare client and server messages using
   [troubleshooting](../usage/troubleshooting.en.md).

Automatic version negotiation is not implemented.
