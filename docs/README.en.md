---
translation_of: docs/README.md
translation_source_sha256: 557eac044f4057ba7cb5f8fa52dff7e1a9432b478a115b2cd1b81c2b04d4686b
---

# Postprocessing: developer documentation {#postprocessing-entwicklerdokumentation}

`post_processing_raw_data` is a standalone application for analysing recorded
sensor data: metrics, tables, maps, camera and point cloud views. The CLI and
optional desktop dialogue use the same analysis core.

## Data API used by this client {#verwendete-daten-api}

The standard workflow uses the separately operated
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api) service. It
reads ROS 2 recordings (bags) stored as SQLite/DB3 or MCAP and exposes selected
data over HTTP. In this wiki, **API** refers to that service.

| Where? | Responsibility |
| --- | --- |
| `db3_rest_api` on the machine with bag access | Read ROS messages, select time windows and topics, provide metadata, tables, images and point clouds |
| This client on the analysis machine | Decode HTTP responses, check and analyse data, save or display results |

The analysis machine therefore needs neither ROS nor a local copy of the bags.
The client expects the specific endpoints and response formats of `db3_rest_api`.
That service must be reachable before an analysis run; configure its address as
`backend.base_url`. Bag paths refer to files on the API machine. Setup:
[quickstart](usage/quickstart.en.md); the
[mapping of client functions to API requests](operations/http-client.en.md#genutzte-api-aufrufe)
explains the data flow.

| Goal | Start here |
| --- | --- |
| Run a first analysis | [Quickstart](usage/quickstart.en.md), then [configuration](usage/configuration.en.md) |
| Analyse specific data | [GPS](usage/gps-route.en.md), [Excel](usage/excel.en.md), [camera](usage/camera.en.md), [LiDAR](usage/lidar.en.md), [camera overlay](usage/camera-lidar-overlay.en.md) |
| Understand files and errors | [Results](usage/outputs.en.md), [troubleshooting](usage/troubleshooting.en.md), [exit codes](operations/pipeline.en.md) |
| Change code | [Repository map](development/getting-started.en.md), [validation and tests](operations/repository-validation.en.md) |
| Look up contracts | [HTTP client](operations/http-client.en.md), [formats](operations/api-formats.en.md), [compatibility](development/versioning.en.md) |
| Reproduce results | [Reproduction protocol](research/reproducibility.en.md) |

Planning, ADRs, publication and research tools
are in the internal wiki. Build and serve the documentation locally with
`python scripts/wiki.py --build`: the developer wiki is at `/`, the internal
wiki at `/internal/`. [Build and maintain the wikis](operations/documentation-site.en.md).

[Deutsch](/). Licensing, citation and contributions are described in the
repository README. Source integration or a local fixture check does not establish
native target-host acceptance or scientific validation.
