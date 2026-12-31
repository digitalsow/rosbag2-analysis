---
translation_of: docs/research/reproducibility.md
translation_source_sha256: 71023f7e11a5da5067da520be966dd5e1548daf1bef02b07b42b4eb8ee8cf6c5
---

# Reproducing an analysis with post_processing_raw_data {#auswertung-mit-post_processing_raw_data-reproduzieren}

A public source tree supports inspectability. Reproducing a numerical result also
requires the matching input data, environment, configuration and acceptance
criterion. No open, native maritime benchmark is claimed solely from synthetic
tests or the presence of a repository.

## Experiments in the submitted post-processing manuscript {#versuche-des-eingereichten-post-processing-manuskripts}

*Multisensor Data Post-Processing for Maritime Robotics on Inland Waterways*
describes `post_processing_raw_data` 0.2.0 (export `rosbag2-analysis`).
It retrieves data from `db3_rest_api` 0.1.2 (export `rosbag2-api`).
The following replays use the submission inputs offline.

Use the client root, the headless and test dependencies, and assertions enabled
(without `-O`). `python -m pytest tests` covers timestamps, inventory coverage,
GNSS motion and sensor pairing with synthetic examples. These next commands
require separate access to the project inputs.

```bash
python -m scripts.paper.repetitions SURVEY EARLY REPEATS_CSV
python -m scripts.paper.inventory BOOK REPEATS_CSV RUN
python -m scripts.paper.storage RUN COUNTS_JSON LAYOUTS_JSON --indices SURVEY
python -m scripts.paper.trial RUN SURVEY RAW B06_PARQUET B29_PARQUET WORLD BOXES_CSV
python -m scripts.paper.plots RUN --world WORLD
python -m scripts.paper.overlay RAW R03_YAML
```

- **Tables I and II.** `SURVEY` contains `survey.json`, topic indices,
  configurations and stern positions. `EARLY` contains the remaining Parquet files.
  `BOOK` is the trial inventory workbook in the study layout. Choose new paths
  for `REPEATS_CSV` and `RUN`. B identifiers refer to directories. Of 34 directories
  with 47 MCAP files, 32 have verified sizes and 31 have usable stern tracks.
  Keep active, listed but empty, and unlisted channels separate.
- **Distance and storage.** `scripts.fetch_survey` and `scripts.boris_survey`
  retrieve inputs and assemble tables. Within each segment retain the first valid
  fix of each occupied UTC second and the last fix. Invalid fixes, file boundaries
  and gaps over one second separate segments. This differs from `gnss.sample_every`.
  `COUNTS_JSON` and `LAYOUTS_JSON` stand for `camera_inventory.json` and
  `payload_meta.json`. The 24 samples at 10, 50 and 90 percent support an
  estimate of 12.09 GB/min of RGB payload. The on-disk share is unknown.
  `python -m scripts.paper.camera_samples SURVEY NEW_DIR` obtains channel counts
  and selects 24 references offline. Only `--base-url URL` requests the actual
  image messages and saves their layouts and digests. Image data stay in memory.
- **Figs. 1 and 4.** `RAW` contains archived responses. `WORLD` supplies the map
  datum and water polygons. The map uses three scans and a course estimated from
  the stern track over ±5 s. `B06_PARQUET` and `B29_PARQUET` contain stern positions
  for the coast-down trial and canal passage. The 5,623 positions yield 5,622 speeds.
  The filter flags 729 values before interpolation at 50 Hz and quadratic
  Savitzky-Golay filtering with 151 samples.
- **Figs. 2 and 3.** The public profile excludes the vessel model, photograph,
  training data, weights, project detector and calibration procedure and files.
  The [detector interface](../usage/camera.en.md#detector-plugin) accepts your
  own predictions. `BOXES_CSV` contains existing
  detections for 28 images from 14 windows. The four additional pairs use mutually
  nearest header times within 25 ms for the starboard camera and forward LiDAR.
  `R03_YAML` provides the matching calibration. The geometry check verifies 3,807
  projected points independently of inference. LiDAR time minus camera time gives
  +1.86 ms on the header clock and +183.88 ms on the recording clock.

Optional workbook generation needs the initial workbook with its original tables,
Node.js with `@oai/artifact-tool` for `scripts/survey_workbook.mjs` and lxml for
`scripts.assemble_survey`. `scripts.verify_survey` checks the assembled workbook.
The workbook and the Node library are supplied separately by the operator.

### Cross-check against the API study {#abgleich-mit-der-api-studie}

```bash
python -m scripts.check_boris_retrieval RAW SURVEY
python -m scripts.check_boris_pairing RAW
python -m scripts.check_boris_integrity verify RAW SURVEY BASELINE --anchors ANCHORS_JSON
python -m scripts.check_boris_browser RAW TIMES_HTML
python -m scripts.check_boris_selection RAW SELECTION_HTML
```

`BASELINE` and `ANCHORS_JSON` identify the separately saved baseline and trusted
digests. Create a fresh baseline with
`python -m scripts.check_boris_integrity freeze RAW SURVEY NEW_BASELINE`.
Keep HTML outputs local, especially `SELECTION_HTML` which includes sensor data.
The 133 JPEGs and 17 scans test retrieval. For same-side pairing, 77 of 97 images
have a unique nearest scan and scans on either side on both time axes.
Changing the time axis changes 25 assignments. Fig. 3 uses a different rule.
See the [API guide](https://github.com/digitalsow/rosbag2-api/blob/main/docs/research/reproducibility.en.md)
for storage checks and loopback benchmarking.

## Record the software and environment {#software-und-umgebung-erfassen}

Run the standalone, standard-library-only collector **with the interpreter used
for the experiment**, in each repository's root:

```bash
python -B tools/capture_environment.py --output var/reproduction/run-001 --python-runtimes --feature analysis --feature docs --feature tests
```

For the API use `--feature api --feature tests --feature schema-validation`
instead of `--feature analysis`. Optional profiles are `desktop`, `yolo`, `laz`
and `mcap-compression`; repeat `--feature` for the features actually used.
`--feature` records installed dependency metadata; it neither installs nor
enables a feature. `--python-runtimes` imports numeric/image libraries without
opening viewers, loading weights or running inference. It records actual import
versions and hashes, including OpenCV/Arrow native binaries where available.

The new output directory contains `environment.json` (`research-environment.v1`)
and `python-packages.txt`. Existing observations are never overwritten. The
record includes the interpreter, OS/CPU architecture, all visible Python package
versions, selected and missing optional dependencies, commit/dirty state,
requirement/source hashes and decoder provenance. Direct-source URLs and paths,
environment-variable values, hostnames, GPU serials and credentials are omitted.
Direct/editable dependencies and conflicting package metadata remain explicit;
they are not turned into apparently portable pins.

### Native ROS and model hardware {#native-ros-umgebung-und-modellhardware}

On the actual API runtime, after sourcing ROS Jazzy and the generated interfaces:

```bash
source /opt/ros/jazzy/setup.bash
source /opt/rosbag-interfaces/setup.bash
python3 -B tools/capture_environment.py --output var/reproduction/api-run-001 --feature api --python-runtimes --ros --images var/reproduction/images.json
```

`--ros` records the sourced distribution, installed package.xml versions/hashes
for readers, SQLite3/MCAP plugins and message packages, registered readers and
available Debian ROS package versions. The checked source schemas and exact
`imp_bridge` / `anemometer_msg` commits come from `interfaces/provenance.json`;
changed schema hashes stop collection. Loading a reader is not a native bag test.
An installed package.xml alone does not establish a binary's source commit.
Native tests and the image/build provenance supply separate evidence.

For GPU/model results, collect in the same container/device allocation used for
the result, adding `--feature yolo --gpu`. This explicitly imports PyTorch and
queries `nvidia-smi`: GPU names/VRAM, driver, Torch/CUDA/HIP/cuDNN versions,
visible CUDA devices, compute capability and deterministic-algorithm setting.
No training or model inference is started. Also retain the experiment's model
hash, device selection, precision, seeds and numerical acceptance criterion.
The optional YOLO requirements select CPU wheels; GPU training uses a
separate environment and needs its own record.

### Bind image metadata to running containers {#image-nachweise-mit-laufenden-containern-verbinden}

The collector never contacts a container engine. On the Linux host already
running the experiment, replace the example names below with the actual
containers. This reads only image identity fields, without container environment
variables, mounts, logs, starts, builds or pulls:

```bash
mkdir -p var/reproduction
python3 - var/reproduction/images.json api=my_running_api <<'PY'
import json, subprocess, sys
from pathlib import Path
items = []
fmt = '{"image_id":{{json .Id}},"repo_digests":{{json .RepoDigests}},"os":{{json .Os}},"architecture":{{json .Architecture}}}'
for selection in sys.argv[2:]:
    role, container = selection.split('=', 1)
    image_id = json.loads(subprocess.check_output([
        'docker', 'inspect', '--type', 'container', '--format', '{{json .Image}}', container]))
    item = json.loads(subprocess.check_output(['docker', 'image', 'inspect', '--format', fmt, image_id]))
    items.append(dict(item, role=role, container_image_id=image_id))
with Path(sys.argv[1]).open('x', encoding='utf-8') as stream:
    json.dump(items, stream, indent=2)
PY
```

Pass the resulting file through `--images` when collecting inside each runtime.
The helper checks matching container/image IDs and immutable `repository@sha256`
digests. A local image ID without RepoDigests is recorded but is not a pullable
registry release. Dockerfile `FROM` references are declarations; the actual base
digests used by a build require its build provenance. Resolving a floating tag
later does not recover the base used earlier. Archive the matching build record
or image separately; this collector does not invent missing digests.

### Checked local baseline and remaining evidence {#geprufter-lokaler-stand-und-ausstehende-nachweise}

`reproducibility/windows-cpu-offline/` holds the collected environment,
package snapshot and `evidence.json` with the actual selected test commands,
JUnit counts and hashes. The local baseline is CPython 3.12.16 on Windows 11
AMD64. Imported versions include NumPy 1.26.4, pandas 3.0.1, PyArrow 16.1.0,
SciPy 1.13.1, OpenCV 4.10.0 and PyYAML 6.0.3. Source/decoder hashes bind the record
to the observed checkout, including its dirty state.

This interpreter inherits system packages and has conflicting NumPy/PyYAML
metadata. The API check additionally exposes the pre-existing isolated schema
validation packages. These are **offline synthetic contract checks**, with ROS
shims and mocked detections where applicable. Desktop viewers, actual YOLO/GPU
inference, native Jazzy/DB3/MCAP execution, cluster image digests and a fresh
installation have not been validated. Installed metadata is not an environment
lockfile and does not supersede the requirements of a different runtime/profile.

Collection always sets `validation.status=not_run`; matching test/experiment
evidence is separate. REL-06 remains open for the real Linux/ROS/model runtime
and a reconstructed fresh environment. Keep the API/client pair, environment
record and the result evidence together.

## Record inputs and methods {#eingaben-und-methoden-erfassen}

| Item | Required record |
| --- | --- |
| Recording | Stable experiment ID, all split names/storage formats and SHA-256 values; access conditions and redistribution rights |
| Selection | Exact UTC/offset start and end, topics and configuration; distinguish bag recording time from sensor header time |
| Sampling | GNSS mode/stride and camera/LiDAR source rate with origin; keep the original selection, counts and exclusions |
| Geometry | Source frame, target frame, URDF/transform revision, units and calibration file hash; do not infer missing calibration |
| Detection | Model ID, checkpoint SHA-256, runtime version, class mapping and confidence threshold; training/evaluation split identities and random seeds where relevant |
| Result | Invocation, exit status, step/quality report, counts, output manifest/hashes and numerical acceptance tolerances |

The API's `stat-v1` source signature binds an observed source inventory; it is
not a cryptographic content hash of a recording. Compute data hashes separately
when immutable scientific provenance is required. Keep nanoseconds/large IDs
as integer values or decimal strings; avoid floating-point conversions.

## Repeat and compare {#wiederholen-und-vergleichen}

Run a small legally accessible example before the complete experiment. Reuse
recorded configuration and input identities, not an unreviewed UI draft or a
moving branch. Evaluate exact IDs/counts and numerical tolerances. HTML IDs,
rendering metadata or hardware-dependent figures can differ without changing
the underlying values; define what is expected to be byte-identical.

For GNSS, document gaps, rejected fixes and any thinning. For camera/LiDAR,
time pairing does not itself establish a spatial calibration. YOLO confidence
is a model score, not independently established measurement accuracy. A changed
sampling rate, calibration or checkpoint is a changed experimental condition.

## Share a reproduction bundle {#reproduktionspaket-bereitstellen}

Provide sanitized configuration, code identifiers, environment record, input
manifest/access statement, expected outputs and relevant quality evidence.
Keep actual credentials, private host paths and unrelated metadata caches out
of the public bundle. Data can have access restrictions while code is open;
state the restriction and the reproducible subset honestly. Use the actual
software release identifiers in the paper; see the publication plan.
