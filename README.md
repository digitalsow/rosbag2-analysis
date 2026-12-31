# rosbag2-analysis

ROS-free HTTP analysis client: GNSS routes, tables, camera frames and point clouds. CLI, optional Tk desktop and headless pipeline share the core.

This is the restricted public-export profile. Module version: see VERSION.
Source files and exact original revision: PUBLICATION_EXPORT.json.
Review local-change state before declaring a release. Git history is not copied.

## Start

Use CPython 3.10–3.12. Install `python -m pip install -r requirements.txt` for desktop,
or `python -m pip install -r requirements-headless.txt` for the CPU/headless client.
Use a separate environment for each OpenCV variant. Run `python scripts/main.py --version`.
Copy config/config.yaml to a local configuration, set API URL, recording identity,
UTC window and selected operations. Run `python scripts/main.py --config config.local.yaml --json`.
The API is a separate service; bag paths refer to that service, cache/output paths are local.
Run from the repository root while legacy relative local paths remain in use.

## Included and excluded

API/analysis code, offline tests, public developer guides and original license
notices are included. Internal planning, training, weights, private data,
research images, meshes/shapefiles and experiment-specific calibration files
are excluded. Object detection is disabled by default. The wiki explains
how to [connect your own detector and optional weights](docs/usage/camera.en.md#detector-plugin).
The project's inference implementation is excluded. Camera/LiDAR overlay
requires your own approved calibration. The calibration procedure is reserved
for a separate publication.

The A-SWARM add-on `addons/local_model_ship` is excluded; its cleanup and
reintegration are deferred until after publication. Boris Kluge uses the shared
topic-table mapping and does not require that add-on. Model profiles and
references remain in the shared code, but model-specific adapters and plots
are outside this export. The earlier cluster validation covered an older
export; the current candidate requires its own runtime check.

## Documentation and checks

Build public DE/EN documentation: `python tools/build_docs.py`.
Serve an explicit fresh build: `python scripts/wiki.py --build`.
The public profile contains no internal wiki. The guides describe the wider
upstream implementation too; the exclusions above take precedence for this
candidate. Native ROS/Open3D and scientific checks remain separate.

Original copyright and licenses are preserved: [LICENSE](LICENSE),
[third-party scope](THIRD_PARTY.md), [citation](CITATION.md).
[Source code on GitHub](https://github.com/digitalsow/rosbag2-analysis)

**Submitted manuscript** · *Multisensor Data Post-Processing for Maritime Robotics on Inland Waterways*. The [reproduction guide](docs/research/reproducibility.en.md) maps experiments to scripts, tests and separately required data.

For offline tests, run `python -m pip install -r requirements-test.txt` after installing the headless profile, then `python -m pytest -m "not integration"`. Both exports retain the runtime names `db3_rest_api` and `post_processing_raw_data`.
