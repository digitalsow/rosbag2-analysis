---
translation_of: docs/development/getting-started.md
translation_source_sha256: 60587b16d38cbbc997fdca6e8a2c03469a8fd5f9db4b36c29de7b4d253beeb07
---

# Developer introduction and repository map {#entwickler-einstieg-und-repository-karte}

The standalone CLI and optional desktop dialogue use
`src.core.pipeline.run_pipeline`. The separate `db3_rest_api` server reads
ROS 2 recordings. This repository accesses it over HTTP through
`src/core/rosbag_backend_client.py`; it does not import server code. The
[request overview](../operations/http-client.en.md#genutzte-api-aufrufe) maps
endpoints to client functions. The client validates configuration, processes
retrieved data and determines results and status. Installation: [quickstart](../usage/quickstart.en.md).

## Responsibilities {#zustandigkeiten}

| Location | Responsibility and boundary |
| --- | --- |
| `scripts/main.py` | Compatible standalone CLI; uses the pipeline |
| `scripts/wiki.py` | Host an existing wiki locally; `--build` explicitly rebuilds first |
| `src/core/` | Configuration checks, transport, API formats, acquisition, pipeline and result contract |
| `src/exports/` | Excel/LAZ outputs; artifact lifecycles are not yet consistently isolated by run |
| `src/plots/`, `src/user_interface/` | Optional desktop visualisation and Tk configuration |
| `config/` | Tracked defaults and preconditions; no private session storage |
| `tests/` | Offline regressions with fixtures/fakes and temporary files |
| `tools/validate_repository.py`, `tools/validate_docs_site.py` | Read-only source preflight and validation of the built wiki, respectively |
| `mkdocs.yml`, `mkdocs-internal.yml`, `tools/build_docs.py`, `tools/docs_hooks.py` | Separate wikis, shared build and canonical sources |
| `docs/`, `docs-internal/` | Developer documentation and internal planning/research, respectively; work reports remain outside exports and search |
| `var/detectors/` | Local registration of custom detectors in the public export |
| `ros2_calib/` | Optional separate calibration checkout; not a mandatory submodule in main |
| `var/docs-site/` | Generated, ignored wiki; do not edit sources there |

The [pipeline guide](../operations/pipeline.en.md) explains status, cancellation
and dependencies; the [API contract](../operations/api-formats.en.md) describes
current formats. The [detector interface](../usage/camera.en.md#detector-plugin)
describes how to connect an operator-supplied detector in the public export.

## Analyse tables in batches {#tabellen-blockweise-auswerten}

Existing acquisition methods still return complete DataFrames. To analyse
large tables incrementally, use `client.iter_topic_batches()` instead. It
returns `(Archivname, DataFrame)` per batch; for unpackaged Parquet the
archive name is `None`.

```python
from contextlib import closing

with closing(client.iter_topic_batches(
    "/download_topic_data",
    params={"bag_directory": bag, "topics": topic,
            "start_date": start_utc, "end_date": end_utc},
    columns=["bag_timestamp_ns"],
    batch_size=65536,
    timeout=client.export_timeout_s,
)) as batches:
    for member, frame in batches:
        # Hier inkrementell auswerten, statt alle Blöcke zu sammeln.
        process(frame)
```

Column names must match the requested schema. Order, nullable integer
identities and topic metadata are preserved; no additional sorting occurs.
Projection reduces local decoding, not the ZIP content transferred by the
server. The HTTP body is first loaded into a bounded RAM/file spool; then each
Parquet archive member is read in batches. The iterator is therefore not a
live decoder running alongside the network download. On cancellation, always
call `close()`, for example through `closing`, to release the response and
temporary files.

Custom workers can use `worker_target()` from `src.core.observability` to
inherit run/step context. Each transport thread still needs its own session.
`measure("phase", topic=...)` adds local measurements to the current run
without creating another collector.

## Check and continue development {#prufen-und-weiterarbeiten}

[Repository validation](../operations/repository-validation.en.md) collects
preflight, regression tests and checks for documentation changes. The full
suite needs the runtime dependencies; it does not establish acceptance of
actual desktop windows or real ROS/DB3 jobs. Outstanding work is in the
internal refactor plan.

[AGENTS.md](../../AGENTS.md) contains instructions for LLMs and coding agents
with access to this repository.

Time series and PNG/HTML outputs do not automatically load Open3D. Only the
selected 3D LiDAR view requires this desktop dependency; if it is missing, the
selected view reports a visible error. No substitute point clouds are generated.
