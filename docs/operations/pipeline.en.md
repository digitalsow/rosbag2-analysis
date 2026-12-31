---
translation_of: docs/operations/pipeline.md
translation_source_sha256: b881f5d67fd76abf33fe8f37eeb12731909b875e3fa591538af3d8c4394c0ba6
---

# Pipeline: results, preflight and exit codes {#pipeline-ergebnisse-vorprufung-und-exitcodes}

Implementation: [`pipeline.py`](../../src/core/pipeline.py),
result contract: [`pipeline_result.py`](../../src/core/pipeline_result.py).

![Pipeline overview with dependent steps and overall status: success exit 0, failure 1, invalid configuration 2, partial result 3 and cancellation 130.](../assets/illustrations/pipeline-results.svg)

## Start and result {#start-und-ergebnis}

Invocation and optional flags are described in the [quickstart](../usage/quickstart.en.md).
`--json` writes the summary using schema `post_processing_result_v1` to stdout;
logs go to stderr. It contains status, steps, data quality, artifact references
and calculated scalars, not configuration or sensor payloads.

| Overall status | Exit code | Meaning |
| --- | --- | --- |
| `succeeded` | 0 | All requested steps completed |
| `failed` | 1 | Required step failed or was skipped because a prerequisite was missing |
| `invalid_configuration` | 2 | Invalid configuration or preconditions; no normal job execution |
| `partial` | 3 | Optional step not completed or result explicitly incomplete |
| `cancelled` | 130 | Interrupted by the user |

Each step has an ID, status, `required`, error code/message, `quality` and
`artifacts`. Step statuses are `succeeded`, `partial`, `failed`, `skipped` and
`cancelled`. Inactive steps are not executed. With no active operations,
metadata retrieval remains.

For Python callers, `run_pipeline(...)` returns a `PipelineResult`: sensor
namespaces are in `extracted_data`, metrics in `scalars` and vectors in
`vectors`. `to_dict()` serialises only the summary.

Run identifiers, measurements and their limits of interpretation:
[diagnostic metrics](diagnostics.en.md).

## Required and optional steps {#erforderliche-und-optionale-schritte}

A boolean `true` enables a required step. A mapping allows optional processing;
this form applies to acquisition, jobs and plots:

```yaml
jobs:
  download_sonar_laz_tiles:
    enabled: true
    required: false
```

An optional failure produces `partial`/exit 3. A required consumer of a failed
data source still produces `failed`/exit 1. Independent work continues.
Dependencies are defined in [`workflow_contract.py`](../../src/core/workflow_contract.py).
The preconditions file adds static activation conditions; it does not define
a new execution order.

## Preflight and resources {#vorprufung-und-ressourcen}

Before HTTP calls, the pipeline validates configuration, active operations,
time windows and prerequisites according to the
[configuration reference](../usage/configuration.en.md). Server-side bag and export
paths are not checked for existence on the client.

With `--ui`, a short-lived client loads metadata for selection. Afterwards,
the edited file is validated again and a new client is created for the final
backend/cache context. A `ui_helper` adapter confirms with `True` or cancels
with `False`; cancellation produces `cancelled`/exit 130.

The pipeline closes its own clients on errors and Ctrl+C too. An explicitly
supplied client remains owned by the caller. Local cancellation does not
guarantee cancellation of running API exports; no global stop is sent.
Details: [HTTP client](http-client.en.md).

## Data quality and errors {#datenqualitat-und-fehler}

Missing inputs, invalid formats and write/render errors appear as failed
steps. Missing metrics remain `null`/`None` and are named in
`quality.missing_metrics`. A partial result can contain useful outputs; a file
existing alone does not establish a successful job. GNSS calculations use
header time or, for streams without headers, recording time. They count
rejected samples and contiguous valid sections.
They do not bridge data gaps; a partially covered route explicitly produces
`partial`/exit 3. Rules and counters: [GPS analysis](../usage/gps-route.en.md).

Empty data must be evaluated according to its domain: a missing LiDAR index
is an error, whereas a valid empty point cloud is an acceptable frame. The
camera viewer reports missing topics as a partial result after a correctly
completed selection. The respective rules and counters are in the task guides:

- [GPS and route map](../usage/gps-route.en.md): valid fixes and sufficient samples.
- [Excel](../usage/excel.en.md): bag assignment, coverage and safe saving.
- [Camera](../usage/camera.en.md): page validation, decoders and missing frames.
- [LiDAR](../usage/lidar.en.md): geometry, empty frames and export manifests.

Output locations and overwrite behaviour: [results and files](../usage/outputs.en.md).
Check commands and their evidential limits: [repository validation](repository-validation.en.md).
