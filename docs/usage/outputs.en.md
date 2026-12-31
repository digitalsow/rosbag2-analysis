---
translation_of: docs/usage/outputs.md
translation_source_sha256: 9670f4b72ca00ffc644e8d00554c29f5116d3fe60c7e7c81a051f27a3c3c2afe
---

# Results, files and repeat runs {#ergebnisse-dateien-und-wiederholungslaufe}

The standalone CLI uses separately configured output destinations. Relative
paths start at the working directory; run normal analyses from the repository root.

![Three output paths: JSON on stdout, files in individually configured destinations and interactive plot/viewer windows without a general automatic file export.](../assets/illustrations/output-destinations.svg)

| Output | Location / format | Repetition and limit |
| --- | --- | --- |
| Pipeline summary | `--json` on stdout; schema `post_processing_result_v1` | No automatic file; contains status, steps, quality, artifact references and scalars |
| Metadata | `paths.cache_dir/metadata-current.json` points to `metadata-snapshots/<generation>/` with four JSON sections | Refresh validates all sections and activates the generation by atomically replacing the pointer |
| Acquired data | `paths.extracted_data_store`, otherwise `paths.cache_dir/extracted_data_all.sqlite3` | SQLite with Parquet tables and JSON selection parameters per `time_window.bagfolder_name`. A transaction replaces the current bag and preserves all other bags. |
| Excel | `paths.excel_path`, otherwise `./Versuchsuebersicht.xlsx` | Updates the existing workbook; a temporary file followed by replacement protects the original on save failure |
| Camera ZIP | `<Elternordner von cache_dir>/images/<topic_slug>/<YYYYMMDDTHHMMSSZ>/images_bundle.zip` | Raw image bundle plus API report; not automatically extracted; directory time has only second resolution |
| Sonar LAZ | `local_sonar_out_dir/sonar_laz_tiles.zip`, extracted under `sonar_laz_tiles/` | Same destination name on repeat runs |
| LiDAR LAZ | `local_lidar_out_dir/lidar_laz_tiles.zip`, extracted under `lidar_laz_tiles/` | Same destination name on repeat runs |
| KISS LAZ | `local_kiss_out_dir/kiss_local_map_laz_tiles.zip`, extracted under `kiss_local_map_laz_tiles/` | Same destination name on repeat runs |
| LiDAR frames | `--out-dir/npy/frame_000000.npy`, etc., `--out-dir/timestamps.csv` | Reused frame names and CSV are overwritten; additional old frames may remain |
| Maps / time series / viewers | Plotly, Matplotlib or Open3D display | Plot switches do not provide a general automatic HTML/PNG/point-cloud file export |
| Wiki | `var/docs-site/` | An explicit build replaces the previous complete version; generated files remain ignored |

The camera `topic_slug` is derived from the topic without leading or trailing
slashes; internal `/` are replaced by `__`. With `cache_dir: ./var/cache`,
a camera ZIP therefore resides under `./var/images/…`.

## Read and save JSON results {#json-ergebnisse-lesen-und-speichern}

```bash
python scripts/main.py --config var/config.local.yaml --json > var/result.json
```

`var/` must already exist. Logs remain on stderr. Redirection creates a summary
and replaces the same-named file on repeat runs; this is not yet a complete
manifest for reproducing a run. Older Windows PowerShell versions may encode
redirected text differently from UTF-8; account for the shell encoding when
reading it later.

First check overall status and exit code, then each requested step.
`artifacts` lists successfully determined output locations and, where
applicable, counters. In-memory tables and sensor payloads are not serialized
in full. A partial result may contain usable files; a file alone does not
establish a fully successful job. Missing metrics are `null`.
Details: [pipeline reference](../operations/pipeline.en.md).

## Metadata snapshots {#metadaten-snapshots}

A refresh validates the four metadata/time-range mappings with bag association
and exact time bounds, then activates them together through `metadata-current.json`.
Client, pipeline and dialog bind one generation per operation. Write/validation
failure retains the previous active generation but still fails the refresh.
`metadata-rejected.json` may contain rejected data and is not a cache.

Custom readers call `read_snapshot(cache_dir)` from `src.core.metadata_cache`
once, then use `snapshot.path("metadata.json")` etc. Flat legacy files apply
only without a pointer. A corrupt pointer/missing generation returns
`invalid_metadata_cache`, without silent fallback. Old generations are not
automatically deleted; clean only without active readers. Atomic exchange
prevents mixed sections, not hardware/filesystem failures.

## Preserve files and avoid collisions {#dateien-erhalten-und-kollisionen-vermeiden}

After successful acquisition, `data_store.save` runs before calculations/plots.
Failure is optional `partial`/exit 3; independent steps continue. Metadata-only
runs write no data store. Replace old pickle caches by reacquiring into a new
SQLite file.

Use workbook copies for Excel and separate cache/output paths for concurrent
standalone runs. Camera jobs for the same topic within one second can collide;
direct camera-write failures may leave partial files. LAZ uses
[staging](../operations/http-client.en.md#groe-downloads-und-ergebnisdateien).
Existing files do not establish new success. Open consolidation:
refactor plan.

For the offline GNSS study, see [GPS and route maps](gps-route.en.md).
