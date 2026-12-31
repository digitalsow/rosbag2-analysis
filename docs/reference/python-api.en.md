---
translation_of: docs/reference/python-api.md
translation_source_sha256: e37f42d794824086ee3cc4c0993709d8f43569ad9e0ab0ccfde069a693755705
---

# Python analysis entry points {#python-einstiege-der-analyse}

Use these entry points from a checkout with the documented runtime dependencies.
Run from the repository root so `src` is importable; this repository does not
currently promise a separately packaged, stable SDK for every internal helper.
Pin the client commit and matching [HTTP API capability set](../operations/api-compatibility.en.md).
[Deutsch](/reference/python-api/).

## Run the common pipeline {#gemeinsame-pipeline-ausfuhren}

```python
import json
from src.core.configuration import read_yaml
from src.core.pipeline import run_pipeline

cfg = read_yaml("var/config.local.yaml")
result = run_pipeline(cfg)
print(json.dumps(result.to_dict(), ensure_ascii=False))
raise SystemExit(result.exit_code)
```

This performs the operations selected in your complete configuration; it is not
an offline example. The API must be running for selected acquisition steps.
`read_yaml(path)` reads a UTF-8 YAML mapping and raises `ConfigError` for invalid
input. `validate_config(cfg, *, allow_camera_selection=False)` validates the
schema. `run_pipeline` validates configuration before metadata/network work.

```python
run_pipeline(cfg, client=None, args=None, *,
             client_factory=None, ui_helper=None, plot_runner=None)
```

It returns `PipelineResult` and never waits on stdin. The default call does not
open the desktop configuration helper. CLI interaction belongs to `scripts/main.py`.
Dependency injection supports hosts and tests; supplied clients remain caller-owned.
Clients created by the pipeline are always closed. A UI edit triggers revalidation
and client recreation, including changed API/cache settings.

`PipelineResult.to_dict()` uses schema `post_processing_result_v1`: client version,
run ID, status, exit code, step outcomes, scalar results and metrics. In-memory
sensor tables are not fully serialized. Inspect all selected steps and quality
information; artifacts may exist after a partial or failed run.

| Status | Exit code |
| --- | --- |
| `succeeded` | 0 |
| `failed` | 1 |
| `invalid_configuration` | 2 |
| `partial` | 3 |
| `cancelled` | 130 |

See the [pipeline contract](../operations/pipeline.en.md) for prerequisite and
required/optional step semantics, and [outputs](../usage/outputs.en.md) for file locations.

## Read HTTP data directly {#http-daten-direkt-lesen}

`RosbagBackendClient(cfg, timeout_s=5.0)` is defined in
`src.core.rosbag_backend_client` and supports context management:

```python
from src.core.rosbag_backend_client import RosbagBackendClient

with RosbagBackendClient(cfg) as client:
    client.load_or_fetch_time_ranges()
```

Prefer the pipeline for complete analyses. For custom readers:

| Method | Contract |
| --- | --- |
| `get_lidar_timestamps(start, stop, *, topics=None, bag_directory=None)` | Bag-scoped index, preserving exact source references |
| `get_camera_index(start_utc, end_utc, topics)` | Explicit camera topics and configured recording identity |
| `get_camera_page(selection)` | One bounded camera ZIP page; validated request/manifest, no implicit legacy fallback |
| `get_camera_frame(reference)` | One image using its complete source reference |
| `get_pointcloud_batch(references, *, max_bytes=33554432, source_signature=None)` | Bounded point-cloud batch with source binding |
| `iter_pointcloud_frames(references, *, stop=None, on_wait=None, prebuffer=False)` | Frame iteration using original references |
| `camera_reader()` | A new frame-only client with a separate Session; caller must close it |
| `close()` | Release owned HTTP resources |

Copy exact bag/split/topic/timestamp/ordinal/ID fields from API results; never
construct identities from rounded display times. Recording and header time are
distinct. Keep nanoseconds and nullable DB3 IDs out of floating-point conversions.

`RosbagApiError` describes HTTP/transport failures with a stable `code`, method,
endpoint and, where available, HTTP status, retry delay and correlation IDs.
`OperationError` covers local format/operation failures. Requests have finite
connect/read inactivity timeouts; these are not total wall-clock deadlines.
There is no automatic HTTP retry, redirect following or global server stop.
See [HTTP resource/error handling](../operations/http-client.en.md) and the
[reproduction record](../research/reproducibility.en.md).
