---
translation_of: docs/operations/api-formats.md
translation_source_sha256: c8cc03bf6dfbc62f2a71cb5dcff4c82f3a737fe10f4b716812b0c4c072d8c00c
---

# DB3/MCAP API formats {#db3-mcap-api-formate}

This page explains how the client decodes responses from the ROSbag data API
`db3_rest_api`. The [compatibility overview](api-compatibility.en.md) lists expected server
capabilities and validation boundaries. HTTP resource ownership and timeouts
are described in the [HTTP client](http-client.en.md); pipeline results in
[pipeline.md](pipeline.en.md).

![Exact message identity across DB3 and MCAP: bag, split, topic, recording time, ordinal and nullable DB3 ID are preserved through verified individual retrieval.](../assets/illustrations/exact-message-references.svg)

## Parquet and index {#parquet-und-index}

api_formats.parquet_frames understands a single Parquet file and ZIPs with
Parquet entries. The client uses rosbag_topic and rosbag_kind from Arrow schema
metadata for the namespace, preserving original topic names, including double
underscores. Old filenames remain supported as a fallback.

get_lidar_timestamps returns a DataFrame from the index ZIP and is also the
method name in the LiDAR frame CLI. get_camera_timestamps requests unit=ns,
include_split=true and include_msg_id=true; the DataFrame is stored under index
in the topic namespace. The message_id column is read as Pandas Int64 so that
null values do not turn int64 IDs into imprecise float64 values.

## Image references {#bildreferenzen}

Index rows carry directory, split, topic, timestamp_ns and timestamp_ordinal.
For DB3, message_id is the actual SQLite ID; for MCAP, it is null.
normalize_image_items preserves the reference and converts MCAP rows to JSON
without inventing a SQL ID. timestamp_ns is the exact recording time; a rounded
ms display must not replace it. Equal MCAP times require ordinal, and equal
split names in multiple bags require directory. Floats that have lost ID/ns
precision are rejected.

fetch_images_bundle and download_camera_images_zip pass this source identity
on. The camera ZIP job does not count export_report.json as an image. The report
maps actual files to their references. Invalid, missing or ambiguous references
produce an error instead of a substitute image or an incomplete successful
bundle.

`get_camera_index` additionally restricts `/topic_index` to `bag_directory`
and the explicit multi-camera selection. There is no left/right name
preference. `get_camera_frame` checks `export_report.json` for completeness and
agreement with the individual reference before decoding the image file named
there. These existing methods remain available for index/export calls.

The camera viewer uses `POST /camera_frames` with manifest `1.0`, without a
prior index. ZIP size, manifest, entries, CRC, page selection and physical order
are checked. Timestamps and DB3 IDs for this endpoint are decimal strings;
the client converts them directly to Python integers. The integer contracts
of existing endpoints remain unchanged. A page sequence must have the same
source signature and split inventory; cursors remain opaque and apply only
to that selection. Raw-Image-NPZ respects encoding, endianness and row padding.
Preview and stream share the decoder;
[usage and supported formats](../usage/camera.en.md).

## Point clouds {#punktwolken}

structured_pointcloud respects endianness, Field.count and row_step padding.
`get_pointcloud_frame` uses this layout decoder and sends `timestamp_ns`, split,
ordinal and, where applicable, DB3 ID. The response reference and recording
time are verified. The viewer and frame CLI use this exact route. For old
callers, the legacy `get_PointCloud` method remains a search within ±1 second
using microsecond input.

Empty clouds are accepted as `(0, 3)`; valid row padding is possible. Invalid
layouts or contradictory empty flags remain errors. The LiDAR index requests
`bag_directory`, `unit=ns` and source references. It is separate from geometry
diagnostics. Its `sensor_selection` attributes preserve the bag and recording
time window for later geometry retrieval by the viewer; an index-only/raw-frame
retrieval does not request sensor configuration.

`/sensor_configuration` must return schema `1.0`. The client uses resolved
matrices for each observed frame and configuration epoch, selected by exact
recording time. The convention is `p_target = R * p_source + t`, metres and
homogeneous 4×4 matrices. URDF/TF parsing and override precedence belong to the
API; unresolved epochs are not replaced with older successful matrices.
The [LiDAR workflow](../usage/lidar.en.md) explains selection and overrides.

Without an override, `GET /sensor_configuration` remains usable. With a local
URDF, the client sends `POST /sensor_configuration` and
`POST /download_lidar_laz_tiles` with `{"urdf_xml": "vollständiges XML"}` as
the JSON body. All selection/export options remain query parameters.
`urdf_path` has been removed. The response field `override` contains
`source="request"`, SHA256, XML and edges, without a file path. The client reads
the file once per client instance; diagnostics and export receive the same copy.

## Checks {#prufen}

Check commands are collected centrally under
[repository validation](repository-validation.en.md#entwicklungsprufungen).

test_api_formats_contract.py checks large nullable IDs, exact ns, organised
big-endian clouds and the MCAP camera ZIP job. In the API repository,
api/tests/test_client_roundtrip.py checks real Flask services, DB3/MCAP, CDR,
PNG, index Parquet and this client together. These local tests do not replace
a native ROS, TCP/proxy or load test. After API changes, restart the server
and refresh metadata; client cache refresh remains part of existing startup.
