---
translation_of: docs/usage/camera.md
translation_source_sha256: a20f21db37c1b4d8350f6a6f37f984dcdab8a1219aec18e090ccecdd530e0bfb
---

# Camera viewer, stream and image export {#kamera-viewer-stream-und-bildexport}

Set up the ROSbag data API `db3_rest_api`, original bag and recording window
using the [quickstart](quickstart.en.md). The API reads images from the server
bag; this client decodes and displays them. Its
[camera-page contract](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/camera-frames.en.md)
describes manifests, page limits and cursors.
The viewer accepts freely named `sensor_msgs/msg/Image` and
`sensor_msgs/msg/CompressedImage` topics through `POST /camera_frames`, contract
**1.0**. The running API process must provide this endpoint.

![Camera data flow: bag-specific topic selection preferring compressed images, requests with exact source references, bounded prefetch and separate decoding, multicamera preview or stream.](../assets/illustrations/camera-playback-flow.svg)

## Configure the camera viewer {#kamera-viewer-einstellen}

Select the bag's image topics in the configuration dialog or set `camera.topics`
explicitly. Automatic selection prefers `/compressed` over its raw counterpart
and excludes `/zstd` and LiDAR/sonar/radar image topics. Other image topics remain
manually selectable. Custom selections persist per bag within the dialog;
reopening restores automatic selection.

```yaml
camera:
  topics: [/vessel/front/image/compressed, /vessel/aft/image]
  mode: stream
  max_fps: 10
  source_rate: null  # alle Frames; alternativ {count: 10, unit: s}
  prefetch_pages: 2
  page_max_frames: 128
  page_max_bytes: 16777216
  window_seconds: 30
aquisition:
  fetch_camera_timestamps: true
plots:
  show_camera_viewer: true
```

`first_frame` finds the first image per topic; `stream` reads all selected images.
Ranges and defaults are in the [configuration reference](configuration.en.md#kamera-topics-und-wiedergabe).
`source_rate` reduces transferred images per topic and **recording time**;
`max_fps` only limits redraws. Skipped display changes are counted.
See [source rate](source-rate.en.md).

Each tile shows its topic's latest image and exact UTC recording time. Cameras
are not synchronized. Missing topics are conclusive in
`quality.topics_without_frames` only after the entire selection completes
(`partial`); early closure leaves absence unknown. The viewer saves no images
and remains open after playback until closed.

## LiDAR overlay {#lidar-overlay}

Enable both sensor acquisitions and the camera viewer. The
[overlay guide](camera-lidar-overlay.en.md) covers calibration, header-time matching
and **Plot matches only**.

## Performance, image formats and closing {#leistung-bildformate-und-schlieen}

The client reads bounded ZIP pages in successive time windows (default 30 s).
Inclusive windows join at `end_ns + 1`; each new window starts without a cursor.
`first_frame` searches across windows until every topic is found or the selection ends.

For `camera_source_limit` with “Window covers more than … MCAP chunks”, an
unstarted window is halved up to eight times per branch. Smaller page limits
do not reduce catalog construction. Other errors do not split windows;
identical HTTP requests are not retried automatically.

Manifest, ZIP/CRC, selection, ordering and source references are checked before
acceptance. All pages retain the same source signature and split inventory.
Cursors remain opaque and advance only after verified acceptance. A new run
starts without a cursor. Transport/decoder failures end the run; there is no
silent legacy fallback. For 404 on `/camera_frames`, check the API address and
the server revision actually running.

Transport and decoding run separately. At most `prefetch_pages` encoded pages
wait, one is consumed and one loaded; the pixel queue holds two events.
Receive copies, pixels, rendering and overlay buffers add memory: queue bounds
are not a total RAM limit. Playback uses available throughput without guaranteed
original speed. Closing prevents new requests; an active request may continue
until timeout. No global API stop is sent.

| Format | Desktop decoder |
| --- | --- |
| CompressedImage | Original JPEG/PNG; no Zstd |
| Raw-Image-NPZ | RGB/BGR/RGBA/BGRA8, Mono8/16 (`8UC1`/`16UC1`), Bayer-RGGB/BGGR/GRBG/GBRG8; stride and endianness apply |
| Other raw encodings | `unsupported_encoding`, even if the API can transport them |

Mono16 uses fixed full-range 8-bit display. Sensor names never cause grayscale
images to be interpreted as Bayer. `quality` reports `pages_read`, `windows_read`,
`window_splits`, `source_signature`, `frames_received`, `frames_displayed` and
`frames_skipped_for_display`. Complete playback satisfies received = displayed + skipped.

## Download images as ZIP {#bilder-als-zip-laden}

Disable unused jobs/plots in the local configuration and add:

```yaml
jobs:
  download_camera_images_zip:
    enabled: true
    max_items: 20
```

```bash
python scripts/main.py --config var/config.local.yaml --json
```

Each `camera.topics` entry produces a raw-image bundle with exact references.
Only configurations without an explicit selection use the historical left/right
selection; no additional camera-index acquisition is needed.
`artifacts.bundles` reports `zip_path`, `file_count`, `complete` per topic.
Missing images produce partial results, or no success when all are absent.
`export_report.json` maps files to sources and is not counted as an image.
ZIPs are not extracted automatically. Paths and collisions: [outputs](outputs.en.md).

## Connect your own detector in the public export {#detector-plugin}

`rosbag2-analysis` includes the interface, display and processing of detection
results. It excludes the project's detector, model weights and training data.
Detection defaults to `enabled: false` and `model: none`. The camera viewer
works without a model or calibration. Calibration files and the calibration
procedure are reserved for a separate publication.

### Connect a Python package {#eigenes-python-paket-anbinden}

Use only trusted packages. They run local Python code and receive the images.
Add the following entry to your own package's `pyproject.toml` and install
the package in the same Python environment as the viewer.

```toml
[project.entry-points."rosbag2_analysis.detectors"]
my_detector = "my_detector:create"
```

The `create` function in `my_detector/__init__.py` passes the registered model
ID and the verified weight file as a `pathlib.Path` to your own `Detector`
class. Without a file, `weights` is `None`. Each camera reader creates one
instance and reuses it across frames.

```python
from my_detector.backend import Detector

def create(*, model_id, weights):
    return Detector(model_id=model_id, weights=weights)
```

Implement `predict(rgb, *, confidence)` in your class. `rgb` is a copy of the
original image content as a `uint8` RGB array of shape `(H, W, 3)`. Return a
list of up to 100 detections. An empty list `[]` means there were no detections.
The following example illustrates the result format.

```json
[{"class_id": 2, "class_name": "example", "confidence": 0.9, "xyxy": [10, 20, 90, 60]}]
```

`class_id` is a nonnegative integer and `class_name` a nonempty string of up
to 128 characters. `confidence` ranges from 0 to 1. `xyxy` gives the left,
top, right and bottom edges in original image pixels. Undo any internal
resizing before returning. The viewer clips boxes to the image and drops
empty boxes and detections below the threshold. Labels are drawn after any
LiDAR overlay. Loading and prediction failures are reported as errors.

### Register local weights {#gewichte-lokal-zuordnen}

Create `var/detectors/models.json` relative to the export root. Copy your
own `local.bin` into the same directory and replace `<sha256>` with its
64-character lowercase SHA-256 digest. If there is no separate weight file,
remove both `file` and `sha256`.

```json
{
  "harbor": {
    "provider": "my_detector",
    "label": "Harbor",
    "file": "local.bin",
    "sha256": "<sha256>"
  }
}
```

`provider` must match exactly one installed entry point. `label` is optional.
For model IDs and provider names use 1 to 96 characters from `A-Z`, `a-z`,
`0-9`, `_`, `-` and `.`, starting with a letter or digit. `none` is reserved.
Only a local filename without directories is accepted. The adapter never
downloads weights. Git ignores `var/`. Check the registry from the export root.

```bash
python -c "from src.core.camera_detection import model_catalog; print(model_catalog())"
```

`available` reports whether the provider and file are present. The checksum
is verified and the package loaded only when detection starts.

### Enable in the viewer {#im-viewer-aktivieren}

Merge these keys into your local configuration and adjust the camera topic to
your recording. Restart the UI after registration and select the model ID
`harbor`. Configuration only selects a registered ID. The package and weights
stay local.

```yaml
aquisition:
  fetch_camera_timestamps: true
plots:
  show_camera_viewer: true
camera:
  topics: [/camera/image_raw]
  lidar_overlay: false
  detection: {enabled: true, model: harbor, confidence: 0.25}
```

The threshold must be greater than 0 and at most 1. For each frame `detection`
contains the model ID, `model_sha256`, the coordinate space
`original_image_pixels` and `detections`. The summary counts frames and
detections. Set `enabled: false` to disable detection again. The offline test
`tests/test_public_camera_detection.py` checks the integration with synthetic data.

## Identity and limits of source references {#identitat-und-grenzen-der-quellreferenzen}

Keep bag, split, topic, exact recording nanoseconds and ordinal. DB3 may also
provide a real `message_id`; MCAP has no SQL ID. Never derive identity from
float or display times. See [formats](../operations/api-formats.en.md) and
[troubleshooting](troubleshooting.en.md).
