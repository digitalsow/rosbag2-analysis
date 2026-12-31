---
translation_of: docs/usage/configuration.md
translation_source_sha256: 4c08ad9c24035679396168c557a7cfa320055c1c6ac9ef4a8045ce09f17bc2e4
---

# Configuration reference {#konfigurationsreferenz}

The CLI reads `config/config.yaml` by default; `--config <pfad>` selects
another file. The [quickstart](quickstart.en.md) explains how to make a local
copy. There is currently no general environment overlay or automatic merging
of multiple configuration files. The spelling **`aquisition`** is part of the
existing YAML contract.

![Path contexts in the YAML configuration: cache, Excel and downloads reside on the client; bags and export roots on the API side.](../assets/illustrations/configuration-contexts.svg)

## Recording profiles and automatic assignment {#aufnahmeprofile-und-automatische-zuordnung}

The commented `config/profiles/base.yaml` defines sensor roles and adapters.
`boris_kluge.yaml` and `a_swarm_model.yaml` supply sources for Boris Kluge and
the 1:10 A-SWARM model ship. Profile YAML resolves relative to the package; this does
not add general overlays to run configurations.

```yaml
recording_profile: auto  # auto | boris_kluge | a_swarm_model
profile_assignments:
  /recordings/my_model_trial/rosbag: a_swarm_model
```

An explicit profile ID takes precedence over assignments to exact API recordings;
automatic detection from topic names, ROS types and message counts follows.
Filenames do not decide. When several profiles match, or none do, resolution
stops before acquisition with a selection message. CLI: `--profile boris_kluge`
or `--profile a_swarm_model`. The desktop dialog offers manual selection and saves assignments in its run configuration.

Source lists express ordered preferences; missing roles remain unavailable.
Empty `camera.topics` and `lidar.point_topics` use available profile roles.
Explicit selections are retained and checked against the recording. The common
client reuses the model-ship adapters for PX4 GPS, quaternions, Pixhawk IMU and
motor command 187. Recorded topics, raw data and exact timestamps are retained;
internal aliases serve existing calculations. IMU and IMU-raw may expose the
same stream. No new NED/ENU transformation or model-scale conversion is applied.

The general topic-table mapping lives in `src/utils/topic_utils.py`.
The Boris Kluge profile does not require an add-on for this mapping. Model-specific
adapters load only for the corresponding sources; those model features are not
included in the publication export without `addons/local_model_ship`.

A-SWARM also supports the older [PX4 SensorGps layout](https://docs.px4.io/v1.13/en/msg_docs/sensor_gps).
When no position passes validation, the quality report shows the rejection count
and raw samples remain available under `nav_sat_fix_rejected`. For pod recordings
the profile uses the first available NavSatFix receiver from `/a_swarm/vl_1/fix`
through `/a_swarm/vl_4/fix` after the standard sources. The propulsion and steering
plot shows fore and aft propeller speed and azimuth on separate axes in rpm and
radians. These readings do not measure thrust.

The `profile.resolve` result step records ID, source revision, selection and
bound roles. Calibration references belong to the profile; the model profile
does not inherit Boris camera calibrations. Recorded URDF/TF and explicit
overrides still determine mounting geometry. Selecting a profile is not
calibration acceptance. The geographic-placement API receives resolved KISS/
NavSatFix sources; missing sources are explicitly disabled. PX4 GPS is adapted
client-side for tables/maps; server-side point-cloud placement still requires
NavSatFix and a matching pose or two antennas. Older run files without
`recording_profile` retain the Boris topic contract; new configurations use `auto`.

## Defaults and preflight validation {#defaults-und-vorprufung}

“Required” means that the key must be supplied for the specified workflow.
Paths, bag identity and time windows are not invented automatically. Values in
the tracked configuration are editable presets and may contain local recording
contexts; they are not universal library defaults.

Preflight validation requires a YAML mapping without duplicate keys. Unknown
operations and HTTP options are rejected. Not every other key is already
checked against a complete schema; accepted YAML does not establish that the
API has the requested data.

## Backend {#backend}

This section connects the client to the ROSbag data service `db3_rest_api`.
`backend.base_url` is its reachable server address, such as
`http://api-server.local:5001`, without an `/api` suffix or wiki path. The
[request overview](../operations/http-client.en.md#genutzte-api-aufrufe)
shows which data are retrieved through it.

| Key | Default / requirement | Meaning |
| --- | --- | --- |
| `backend.base_url` | Required | HTTP(S) base address of `db3_rest_api`, without URL credentials, query or fragment |
| `backend.http.connect_timeout_s` | 5 seconds for the normal CLI client | Connection budget |
| `backend.http.request_timeout_s` | 300 seconds | Read-inactivity budget for general requests |
| `backend.http.metadata_timeout_s` | 300 seconds | Read-inactivity budget for metadata |
| `backend.http.export_timeout_s` | 1800 seconds | Read-inactivity budget for large exports |
| `backend.force_quit_token` | Legacy default `quit_process` | Explicitly invoked administration only; normal analyses do not use a global stop |

Timeout values must be finite and positive. A read timeout does not limit the
total duration of a download. Details and error codes:
[HTTP client](../operations/http-client.en.md).

## GNSS data scope and position subsampling {#gnss-datenumfang-und-positionsausdunnung}

```yaml
gnss:
  mode: positions  # auto | positions | full; Standard: auto
  sample_every: 1  # 1 | 2 | 5 | 10; Standard: alle Positionen
```

`positions` fetches only `/gnss_heck/nav_sat_fix`; `auto` reduces position-only
views, `full` retains the full profile. Incompatible sensor plots are rejected
before fetching. `sample_every` accepts 1, 2, 5, 10; local thinning before
cache/calculation retains endpoints and gap boundaries. The dialog offers the
same options. Effects: [GPS](gps-route.en.md).

## Local and server-side paths {#lokale-und-serverseitige-pfade}

| Key under `paths` | Context | Usage / default |
| --- | --- | --- |
| `cache_dir` | Local, required | Four metadata/time-range files; camera ZIPs are located relative to its parent directory |
| `preconditions_dir` | Local, required | Directory containing `preconditions.yaml`; normally `./config/preconditions` |
| `excel_path` | Local, optional | Excel destination; default `./Versuchsuebersicht.xlsx` |
| `rosbag_dir` | API filesystem | Full original-bag path; required for raw-data requests and raw exports |
| `post_process_rosbag_dir` | API filesystem, optional | Explicit bag for postprocessed odometry tables; defaults to `rosbag_dir`. For a separate result bag, use its identity from API metadata here |
| `sonar_export_dir`, `lidar_export_dir` | API filesystem | Server-side export roots of the corresponding LAZ jobs |
| `local_sonar_out_dir`, `local_lidar_out_dir`, `local_kiss_out_dir` | Local | Download/extraction destinations for the corresponding LAZ jobs; required when enabled |

Relative local paths currently resolve **from the working directory**, not the
configuration file. Server-side paths must be resolvable inside the API
process or container; a Windows client path is usually unsuitable there.
The client does not check their existence locally. Use separate cache and
output directories for each working copy; general isolation of concurrent
runs is not yet implemented. Details: [outputs](outputs.en.md).

Start the standalone client from the repository root. An absolute path passed
to `--config` does not change how relative paths inside the YAML are resolved.
The map subconfiguration is also currently looked up at
`./config/plot_sub_configs/plot_route_map.yaml` under the working directory.

## Time windows and bag assignment {#zeitfenster-und-bag-zuordnung}

| Key under `time_window` | Condition | Meaning |
| --- | --- | --- |
| `start_utc`, `stop_utc` | Enabled raw-data request or raw export | Start/end in recording time, inclusive |
| `post_start_utc`, `post_stop_utc` | Odometry request or KISS LAZ job | Separate window for postprocessing data |
| `bagfolder_name` | Calculation Excel output | Bag assignment to the existing row in `Berechnungen` |
| `post_bagfolder_name` | KISS LAZ job | Bag name for the corresponding API request |

Write times as **strings with a time zone**, preferably UTC with `Z`, such as
`"2026-01-01T12:00:00.000000001Z"`. At most nine decimal places; start must be
less than or equal to end. Use the actual recording times for the run.
Inactive postprocessing windows may remain empty. Bag selection and time
window do not replace end-to-end bag/split identity; the
[compatibility overview](../operations/api-compatibility.en.md) states the limits.

## Camera topics and playback {#kamera-topics-und-wiedergabe}

| Key under `camera` | Default / range | Effect |
| --- | --- | --- |
| `topics` | Explicit image-topic list for index/viewer | Dialog prefills per bag |
| `mode` | `first_frame` or `stream` | First frame per topic or continuous retrieval |
| `max_fps` | 10; above 0 to 60 | Shared redraw rate only |
| `source_rate` | `null` or `{count: 10, unit: "s"}` | Frames per topic/recording-time unit; `s`, `min`, `h` |
| `prefetch_pages` | 2; 1–4 | Queued ZIP pages |
| `page_max_frames` | 128; 1–512 | Images per page |
| `page_max_bytes` | 16777216; 4096–67108864 | Entire ZIP including manifest |
| `window_seconds` | 30; integer seconds 1–3600 | Local subwindows, not an API parameter |
| `lidar_overlay` | `false` | Requires both sensor acquisitions and camera viewer |
| `overlay_max_delta_ms` | 25; integer ms 0–1000 | Inclusive header-time tolerance |
| `overlay_matches_only` | `false` | Overlay only; confirmed pairs, other cameras time-matched |
| `detection.enabled`, `detection.model`, `detection.confidence` | `false`, `none`, 0.25 (above 0 to 1) | Requires camera viewer; registered model ID, no arbitrary paths/URLs |

Each subwindow is fully consumed; cursors are not stored in YAML. `first_frame`
remains the actual first frame. Source rate applies to stream/index/ZIP; redraw
rate applies only to display. Usage and limits: [camera](camera.en.md),
[source rate](source-rate.en.md), [overlay](camera-lidar-overlay.en.md). Topic pairs and
calibration are in `config/plot_sub_configs/camera_lidar_overlay.yaml`.

## Enable operations {#operationen-aktivieren}

Missing `aquisition`, `jobs`, `plots` sections are treated as empty; missing
switches as disabled. Boolean `true` enables a required step. A mapping also
allows optional processing:

```yaml
jobs:
  download_camera_images_zip:
    enabled: true
    required: false
    max_items: 20
```

In a mapping, `enabled` must explicitly be Boolean; `required` defaults to
`true`. An optional failure remains visible as a partial result. Only the
camera ZIP job additionally supports `items` and `max_items` as positive
integers; `items` takes precedence when both are given. Without a limit, all
index entries of the selected camera topic are requested.

### Acquisition {#akquisition}

| Key under `aquisition` | Result / prerequisite |
| --- | --- |
| `fetch_gps_data` | GNSS/pose/IMU data of the implemented sensor profile; also starts GNSS calculations afterwards |
| `post_process_odom_data` | Processed odometry in the postprocessing time window |
| `fetch_motors_data` | Motor data of the implemented profile |
| `fetch_anemometer_data` | Anemometer data of the implemented profile |
| `fetch_lidar_timestamps` | LiDAR index; not yet a file export |
| `fetch_camera_timestamps` | Explicit camera selection; prepares page requests when the viewer is active, otherwise a bag-specific image index |

### Jobs {#jobs}

| Key under `jobs` | Additional prerequisite |
| --- | --- |
| `write_message_counts_excel` | Existing Excel template, metadata; counts all bags in the cache |
| `write_calculation_results_excel` | `fetch_gps_data`, `bagfolder_name`, matching calculation row |
| `download_camera_images_zip` | Raw time window, original-bag metadata, supported camera topic |
| `download_sonar_laz_tiles` | Raw time window, bag path, sonar export root and local destination |
| `download_lidar_laz_tiles` | Raw time window, bag path, LiDAR export root and local destination; optional external URDF |
| `download_kiss_local_map_laz_tiles` | Postprocessing time window/bag name and local KISS destination |

### Plots and viewers {#plots-und-viewer}

All names listed here are keys under `plots`:

| Names | Required acquisition |
| --- | --- |
| `plot_gps_pose_over_time`, `plot_gps_pose_over_time_bug_vs_heck`, `plot_nav_sat_fix_over_time`, `plot_twist_over_time` | `fetch_gps_data` |
| `plot_imu_over_time`, `plot_imu_raw_over_time`, `plot_imu_and_imu_raw_over_time` | `fetch_gps_data` |
| `plot_magnetic_field_over_time`, `plot_barometric_pressure_over_time`, `plot_filter_status_over_time`, `plot_temperature_over_time` | `fetch_gps_data` |
| `plot_gnss_velocity_over_time`, `plot_gnss_acceleration_over_time` | `fetch_gps_data` and usable calculated series |
| `plot_route_map` | `fetch_gps_data` and valid GNSS fixes |
| `plot_route_map_all_odom` | Also `post_process_odom_data` |
| `plot_motor_over_time_propulsion_and_steering`, `plot_motor_over_time_powerconsumption` | `fetch_motors_data` |
| `plot_anemometer_data_over_time` | `fetch_anemometer_data` |
| `plot_pose_w_over_anemometer_compass` | `fetch_gps_data` and `fetch_anemometer_data` |
| `show_camera_viewer` | `fetch_camera_timestamps` |
| `show_lidar_viewer` | `fetch_lidar_timestamps` |

The specific topics/columns required by each consumer must also be present.
Enabling a request alone does not guarantee a plot can be displayed.

## Map and sensor profile {#karte-und-sensorprofil}

| Key | Default / condition | Usage |
| --- | --- | --- |
| `map.mapbox_token` | Optional string | Not required for the OpenStreetMap background; existing configurations remain readable |
| `map.datasource` | Historical value | No longer interpreted as a geometry profile by the LiDAR viewer |

The additional `config/plot_sub_configs/plot_route_map.yaml` file is currently
loaded from a fixed path relative to the repository root. Under `plot`, the
following settings apply:

| Key | Renderer fallback | Meaning |
| --- | --- | --- |
| `gnss_max_points` | 8000 | Maximum GNSS point count displayed |
| `display_gnss_markers` | `true` | Display individual points |
| `gnss_marker_size` | 5 | Marker size |
| `display_route_line` | `true` | Display route line; do not disable together with markers |
| `zoom` | Automatic | Explicit map zoom overrides automatic framing |
| `odom_max_points` | 8000 | Point limit for additional odometry tracks |

`display_boundaries`, `boundary_line_color` and `enable_depth` remain in the
subconfiguration but are not read by the current route renderers. LiDAR
geometry comes from the bag-specific API configuration.

## LiDAR configuration {#lidar-konfiguration}

| Key under `lidar` | Default | Meaning |
| --- | --- | --- |
| `point_topics` | `[]` | Explicit PointCloud2 topic list; an empty list uses candidates with `lidar` in their name |
| `target_frame` | `null` | Unique recorded root; otherwise explicitly set a shared target frame |
| `urdf_file` | `null` without override | Local UTF-8 file; the client sends its XML content in the POST body to diagnostics and LAZ |
| `robot_description_topics` | `[]` | Optional topic list for remapped robot descriptions; otherwise API detection |
| `tf_static_topics` | `[]` | Optional topic list for remapped static TFs; otherwise API detection |

Topic lists contain unique absolute topic names. `lidar.urdf_file: null` uses
the recorded configuration. A supplied recording-specific URDF is an optional
override; verify its bag assignment before use. `lidar.urdf_path` and
`paths.urdf_path` have been removed; do not blindly reuse old values as local
paths. Missing, empty, non-UTF-8 or larger-than-2-MiB local files are rejected
before the HTTP request. URDF/TF parsing remains the API's responsibility.
The UI provides topic selection, target frame and a local file dialog;
resolution always uses the current bag selection. Details and empty-frame
semantics: [display and export LiDAR](lidar.en.md).

## Additional preconditions {#zusatzliche-preconditions}

`paths.preconditions_dir/preconditions.yaml` must contain `plots` and `jobs`
as mappings. Each operation may have a nonempty `all` or `any` of `type`/`key`
conditions; the existing `_preconditions` nesting is supported. The file
supplements the fixed dependencies in `workflow_contract.py`. It introduces
neither new operations nor execution orders.
