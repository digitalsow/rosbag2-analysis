---
translation_of: docs/usage/troubleshooting.md
translation_source_sha256: 5f490f18e9a735c5dc4b7349b45b21977d33ffa3d2cd34cd37c34dbf4eb7bc4f
---

# Troubleshooting {#fehlersuche}

With `--json`, step code, message, `quality` and `artifacts` are available
as structured data; logs go to stderr. Check the failed step first. A later
`dependency_failed` is often the consequence of an earlier request or
calculation error. The overall status/exit-code table is in the
[pipeline reference](../operations/pipeline.en.md#start-und-ergebnis).

| Symptom / code | Check the cause | Next step |
| --- | --- | --- |
| `invalid_config`, exit 2 | YAML types, duplicate keys, known operations, ISO time windows and preconditions | Compare with the [configuration reference](configuration.en.md); use strings for times and actual Boolean values |
| `connection_error` | API process, `backend.base_url`, published port and network access | Confirm the address with the API operator; a remote port bound only locally is not automatically reachable from the client |
| `timeout` | Connection/read inactivity, long-running API export | Check the appropriate HTTP budget; establish server state before starting an export again |
| `busy`, HTTP 429 | Other work occupies the API | Wait and respect `retry_after` where supplied; do not globally stop another user's job |
| `http_error`, HTML instead of data | Wrong port/path, proxy, redirect or server error | Check `endpoint` and `status_code`; consult API logs, and do not use the wiki address as the data API |
| Invalid metadata / numeric time range | API does not return the expected four-part contract, or returns ns numbers instead of ISO strings | Check the supported server version and affected bag; have the outdated API process restarted |
| `missing_metadata` | `paths.rosbag_dir` does not match a discovered bag path | Use the full API path from `metadata.json`; check that the API can read the bag |
| `no_data` | Empty time window, missing fixes, empty topic or empty image bundle | Compare time basis and topic metadata; choose a window within the recording |
| `missing_columns`, `invalid_data` | Data does not match the sensor profile or has invalid times/content | Check actual columns and topic types; do not rename solely to suppress the error |
| `insufficient_data`, `invalid_time_order` | Too few GNSS samples or recording times that do not strictly increase | Select at least two valid samples; investigate duplicate/decreasing times at the data source |
| `invalid_camera_topic` / missing `camera.topics` | No explicit image selection, or selection does not match the current bag | Select Image/CompressedImage topics for the viewer; check again after changing bags |
| 404 at `/camera_frames` | Running API process lacks the page endpoint, or wrong API address | Check API version/address and update the service; the viewer does not fall back to individual requests |
| Camera cursor / source change (400/409) | Cursor expired, selection or bag files changed | Start the viewer run again without its old cursor; keep the recording unchanged during retrieval |
| Camera limit (413) | An individual image exceeds the byte budget, or a server resource limit is reached | Check the message, increase `camera.page_max_bytes` within the allowed range or reduce time/topic selection |
| `camera_source_limit`: “Window covers more than … MCAP chunks” | Too many overlapping MCAP chunks in the requested time window; page limits do not shrink this catalog | The viewer automatically uses 30-second windows and subdivides further within bounds for exactly this error. If the limit persists, reduce `camera.window_seconds` or check the source; see [camera](camera.en.md) |
| Camera format (415) | Unsupported compressed image payload | Select a supported JPEG/PNG topic or appropriate raw topic; MCAP chunk compression is independent |
| `unsupported_encoding` | Raw camera image uses an unsupported encoding | Compare image type and encoding with the [camera guide](camera.en.md) |
| `missing_identity` / image-reference error | Directory, split, exact ns time or DB3 ID missing or ambiguous | Use the original index; do not use rounded times or invented MCAP IDs |
| `write_failed` | Excel destination locked, wrong template, ambiguous assignment or missing table structure | Close the workbook and check path/worksheets/headers; read the writer's detailed message |
| `render_unavailable` | Desktop/graphics environment cannot open a window | Check Open3D/graphics installation or use a file export; `--no-wait` does not replace graphics installation |
| `point_topics_required` | Unclassified PointCloud2 topics without the LiDAR naming convention | Explicitly select required topics in the UI or under `lidar.point_topics` |
| `missing_transform`, `missing_frame_id`, `target_frame_required` | Recorded frame chain missing or ambiguous | Check target frame and API diagnostics; optionally supply a valid URDF override |
| `dynamic_transform_not_supported` | Required chain contains a moving joint | API currently supports only static resolution; do not use a guessed replacement transform |
| `all_frames_empty` warning | All read LiDAR frames contain zero points | Valid run, not an error; review the recording and selected window on domain grounds if necessary |
