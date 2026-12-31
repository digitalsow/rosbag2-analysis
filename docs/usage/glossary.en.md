---
translation_of: docs/usage/glossary.md
translation_source_sha256: 50f60d80b289d4aeee02dbb9c345688c2c011183141d029a02fe70657a001a67
---

# Glossary {#glossar}

| Term | Meaning in this repository |
| --- | --- |
| Bag / Rosbag | Recorded ROS 2 data with topic messages and recording times; may span multiple files |
| Data API / `db3_rest_api` | Separate HTTP service that reads ROS 2 bags on the server and supplies this client with metadata, tables, images and point clouds; see [responsibilities](../README.en.md#verwendete-daten-api) |
| DB3 | SQLite-based Rosbag storage; message IDs belong to the respective database |
| MCAP | Alternative Rosbag storage; has no SQLite message ID |
| Split | Part-file of a bag; a filename alone does not identify it globally |
| Topic | Named message channel, such as a GNSS or camera stream |
| Metadata | Bag/topic information and time ranges requested from the API and stored locally |
| Recording time | Time at which a message was stored in the bag; often nanoseconds since the Unix epoch |
| Header time | Sensor/message time from `header.stamp`; may differ from recording time |
| UTC / ns | Time-zone reference and nanoseconds, respectively; do not transport exact ns through imprecise floating-point values |
| Time window | Selection from start to end on a defined time basis; the raw API filters inclusively |
| Original / postprocessing | Recorded source data and bag data generated from it, respectively; separate time windows and metadata |
| Index | Table of message references; does not automatically include image/point-cloud payloads |
| Ordinal | `timestamp_ordinal` counts earlier messages at the same recording time in the same split and topic, starting at zero. It survives page boundaries. |
| GNSS / GPS | Satellite positioning; switch names historically use `gps` |
| Fix | GNSS solution marked as valid; coordinates alone do not guarantee a valid fix |
| Odometry | Estimated motion/pose; comparison requires compatible time and coordinate references |
| URDF | Robot description including sensor positions; used API-side in LAZ export |
| Parquet / Arrow | Tabular storage format and its associated type/metadata representation |
| NPZ / NPY | NumPy container and individual array, respectively; an NPZ sensor payload and an XYZ NPY export are different formats |
| LAZ | Compressed point-cloud file; the client downloads corresponding API exports as ZIP |
| Acquisition | Requesting the required data; the YAML section is named `aquisition` for compatibility |
| Job | Here, an export/write step; not yet a persistent background job with a queue |
| Required / optional | Controls evaluation of failed steps; optional does not mean invisible |
| Partial result / `partial` | At least one requested result is incomplete; other results may be usable |
| Artifact | Generated file or a reference to it; not every internal table is saved automatically as a file |
| Cache | Locally stored API metadata; currently requested anew on each refresh |
| Headless | Execution without interactive desktop display; complete package/import separation is still planned |
| Standalone | Use of this repository with the data API, using its own CLI and optional desktop dialogue |
| ADR | Versioned rationale for an architectural decision; numbering is repository-local |
