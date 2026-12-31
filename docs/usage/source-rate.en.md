---
translation_of: docs/usage/source-rate.md
translation_source_sha256: 8b0d34c046b36b0b0daf75631de5968b27e04579afb3ecaeb2d04b17f286bc32
---

# How many camera and LiDAR frames are loaded? {#wie-viele-kamera-und-lidar-frames-werden-geladen}

The ROSbag data API `db3_rest_api` selects frames from the server bag for this
client. The API's [source-rate guide](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/source-rate.en.md)
describes the selection grid; this page covers the client's settings.

In both sensor sections of the configuration dialog, source rate is
**above the tabs**, even when **Transport / Puffer** is open. For LiDAR, set
**Quellrate: Punktwolken je**; for camera, **Quellrate: Bilder je**. Leave the
number field empty to load all frames. Otherwise select a positive integer
count and the unit `s`, `min` or `h`:

| Input | Selection per topic and recording time |
| --- | --- |
| Empty | All frames, including equal timestamps |
| `10 / s` | Ten images/point clouds per second |
| `2 / min` | Two frames per minute, equivalent to 1/30 FPS |
| `3 / min` | Three point clouds/images per minute of recording time and topic |
| `1 / h` | One frame per hour |

The count may range from 1 to 1000000000. The rate applies independently to
each selected topic. It creates neither additional frames nor substitute
data. For LiDAR, `aquisition.fetch_lidar_timestamps` must be enabled; source
rate can be set for data selection even without an enabled LiDAR viewer.
Camera and LiDAR selection are configured separately:

```yaml
camera:
  source_rate: {count: 10, unit: s}
  max_fps: 10
lidar:
  source_rate: {count: 2, unit: min}
```

`source_rate: null` or omission means all frames. Starting at the selected
beginning, the API divides recording time into equal intervals and retains
the first original frame in each occupied interval per topic. Empty intervals
are not filled. This is not a minimum-spacing rule between frames across
interval boundaries. References, recording times, split and ordinal remain
unchanged; when a rate is active, equal ns retain only the first physical
frame within the respective interval. Without a rate, duplicates are
retained too. Camera cursors and subwindows use the same fixed grid origin.

The camera API selects before reading and packaging payloads. For LiDAR,
`/topic_index` filters references server-side before batch requests; the
client checks its acknowledgement in Parquet metadata. An older API must not
silently ignore the requested rate: abort and update the API if unsupported.
MCAP may still need to read entire compressed chunks, so I/O time does not
necessarily decrease in proportion to the frame count.

Both viewers show selected frames **as quickly as possible**. Two frames per
minute of recording time do not mean a 30-second display wait.
`Max. Neuzeichnungen/s` still limits only the shared camera display;
intermediate display frames may be skipped and counted. “Erster Frame”
remains the actual first camera image per topic. Overlay matching uses the
candidates remaining after applying both source rates.

The former playback speed and adaptive LiDAR slowdown have been removed.
Old `playback_rate`/`adaptive_playback` entries are ignored for existing
configurations and removed when saving in the dialog; they are not converted
to a source rate. Prefetch and batch/page bounds remain separate resource
limits under **Transport / Puffer**.

**Survey overview in Waterway Studio.** In time-window mode, set the camera
source rate to `10` per `min`. Each camera contributes one image per populated
six-second interval with its original recording time. The overview groups
images in the same interval even if their timestamps differ. It leaves gaps
empty. Two cameras over 96 minutes yield up to 1,920 images. Frame, storage
and runtime limits still apply.

Studio disables match-only filtering when sampling a camera stream. Images
without a matching cloud remain visible in their original form. Leave LiDAR
sampling unrestricted for more matches. Projection still requires matching
header times within 25 ms by default.

For R03 and E14, Studio checks the recording profile, topic pair, recorded
URDF, sensor frames and image size (640 × 480) against the calibration
recording from 9 September 2026. A missing or ambiguous reference or different
geometry disables the overlay. Regular camera playback remains available.

## The API rejects the new fields {#api-lehnt-die-neuen-felder-ab}

HTTP 400 with `Expected camera selection JSON; unknown or missing fields`
for a source-rate request indicates an incompatible running API version.
The client reports `unsupported_api` with an update hint; it does not repeat
the request without the configured rate.

Update the API checkout on the Docker host and stop the running API process.
Then restart it inside the container shell:

```bash
cd /ws/api
python3 create_app.py
```

The existing Compose setup mounts `./api` at `/ws/api`. For this Python code
change, restarting the process after updating the files is sufficient; an
image rebuild is not required. Updating only the documentation service does
not update the running Python process.
