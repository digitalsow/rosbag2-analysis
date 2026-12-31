---
translation_of: docs/usage/lidar.md
translation_source_sha256: 1d52842a096b9f202329ad809e91e84dc9e5c2fe284f4c17709efd45e76f710e
---

# Display and export LiDAR {#lidar-anzeigen-und-exportieren}

Set up the ROSbag data API `db3_rest_api`, bag and time window using the
[quickstart](quickstart.en.md). The API reads PointCloud2 messages and provides
geometry diagnostics; this client decodes, transforms and displays the clouds.
The API's [point-cloud retrieval guide](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/pointcloud-frames.en.md)
explains frame batches.
The running server needs sensor configuration **1.0**, a bag-scoped index and
`POST /pointcloud_frames`. Updating a checkout does not update an API process.

![LiDAR geometry: exact sensor frames, API resolution of URDF/TF configuration, time-dependent transformation to a shared target frame for viewer and LAZ.](../assets/illustrations/lidar-geometry-flow.svg)

## Sensors and recording geometry {#sensoren-und-geometrie-der-aufnahme}

`lidar.point_topics` explicitly selects PointCloud2 topics; without a selection,
candidates must contain `lidar` in their name. This naming convention does not
classify arbitrary clouds as LiDAR. The time index needs no geometry; discovery
uses loaded bag metadata. Only the viewer loads the full, potentially expensive
`/sensor_configuration` for the topics and window.

```yaml
lidar:
  point_topics: []
  target_frame: null
  urdf_file: null
```

The API resolves recorded URDF/TF chains at **exact recording time**; the client
uses its matrices. `target_frame: null` requires a unique root. Missing,
conflicting or dynamic chains remain errors, without guessed transforms or
`map.datasource` fallback.

For older Boris Kluge recordings with malformed XML comments, keep
`urdf_file: null`. The updated API corrects the known comments in memory while
reading. The `recorded_urdf_comment_repaired` warning identifies the unchanged
original by its hash. Recorded transforms still undergo validation.
If `invalid_recorded_urdf` persists, check the running API version and the
reported parser error.

For an explicit correction, provide a local UTF-8 URDF (maximum 2 MiB):

```yaml
lidar:
  point_topics: [/scanner_a/cloud, /scanner_b/cloud]
  target_frame: base_link
  urdf_file: ./config/preconditions/corrected.urdf
```

The XML is read once and sent as `urdf_xml` in the POST body to diagnosis and
export; no file path is transferred. The override replaces the **entire** static
graph. Setting a target frame does not add missing sensor connections.
Remappings: `robot_description_topics`, `tf_static_topics`. Remove old
`lidar.urdf_path`/`paths.urdf_path`. `urdf_file: null` uses the recording.
The supplied `config/preconditions/rosbag_20260512_094234.urdf` is recording-specific
and is not physical calibration evidence.

The dialog clears geometry overrides on first selecting another bag and restores
them when switching back. With YAML, verify the bag association yourself.
See [configuration](configuration.en.md#lidar-konfiguration) and the
[API sensor contract](https://github.com/digitalsow/rosbag2-api/blob/main/docs/sensor-configuration.en.md).

## Desktop viewer {#desktop-viewer}

Provide Open3D and a desktop/graphics environment; set
`aquisition.fetch_lidar_timestamps: true` and `plots.show_lidar_viewer: true`:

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

Defaults are shown above; ranges: 1–32 frames, 4096–67108864 bytes per complete
ZIP, 1–4 prefetched batches. [Source rate](source-rate.en.md) reduces the index per
topic and recording time; it also applies to NPY and overlay candidates, not
LAZ tiles. Display uses available throughput.

Batches use exact bag/split/ns/ordinal references and verify ZIP, CRC, ordering
and source binding. `pointcloud_source_changed` ends the run. Only
`pointcloud_batch_too_large` halves the rejected group; an oversized single frame
remains an error. No silent single-frame fallback. At most `prefetch_batches`
batches wait, one is consumed and one loaded. Receive copies, decoded points and
last clouds add memory; this is not a total RAM limit.

Each topic displays its latest cloud in the common target frame with exact UTC
recording time and point count. Sensors are neither accumulated nor synchronized.
Empty frames clear their topic's old geometry; missing index entries instead
mean unknown point count. Nonfinite XYZ are discarded and counted. All-empty
runs warn with `all_frames_empty` without an error exit code.

Display coalesces to at most 30 scene updates/s; every selected frame is still
processed. `quality.render` reports `scene_updates`, `rendered_sensor_updates`,
`frames_coalesced`; `lidar.render_update` measures local calls, not completed GPU
rendering. `quality` also contains per-topic frame counts, configuration revision
and bag ID. Index logs count references, not points. Closing prevents new
requests; active HTTP work may continue until timeout. Errors close the window;
normal playback completion keeps it open. No global stop.

## Download LAZ tiles {#laz-tiles-laden}

Enable `jobs.download_lidar_laz_tiles: true`. `paths.rosbag_dir` and
`paths.lidar_export_dir` are API paths; `paths.local_lidar_out_dir` is the client
destination. The viewer's geometry options also apply here.
Use the current ZIP manifest: all-empty frames may successfully produce only
`metadata.json` without point files. Old extracted files do not prove new tiles
were written; check `stats.files_written`. Sonar/KISS settings and destinations:
[outputs](outputs.en.md), [configuration](configuration.en.md).

## Export frames as NPY and CSV {#frames-als-npy-und-csv-exportieren}

```bash
python scripts/export_lidar_frames.py --config var/config.local.yaml --topic /scanner_a/cloud --out-dir var/lidar-frames --max-frames 20
```

`--max-frames 0` selects all frames; positive limits spread selection over the
index. NPY contains **raw sensor XYZ**, without viewer transforms, including
empty `(0, 3)` arrays. CSV retains split, exact ns, ordinal, frame ID, point count
and path; JSON contains empty-frame counts. This entry point does not use the
complete pipeline result contract. Repeated runs may overwrite files and leave
extra old frames; use separate destinations.
