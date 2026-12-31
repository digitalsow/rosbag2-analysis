---
translation_of: docs/usage/quickstart.md
translation_source_sha256: f671e9087ac9845d4b8921af353ecde150e148ab489de04d22d096e3cc9b95fd
---

# Quickstart {#schnellstart}

This workflow takes you from a configured data source to an initial metadata
request and then to your own analysis. It uses the existing project virtual
environment. Example datasets and ready-made example results are not yet
included; the steps below use your own bags available on the server.

![Quickstart in five steps: API and client, local configuration, metadata, bag and UTC interval, then a targeted analysis.](../assets/illustrations/quickstart-flow.svg)

## 1. Prepare the API and client {#1-api-und-client-vorbereiten}

This workflow uses two separately configured programs: the
[`db3_rest_api`](https://github.com/digitalsow/rosbag2-api) server reads
ROS 2 recordings; this Python client retrieves their data over HTTP and analyses
it locally. Installing the client below does not start an API server.

If no server is available yet, have the
[db3_rest_api quickstart](https://github.com/digitalsow/rosbag2-api/blob/main/docs/usage/quickstart.en.md)
completed on the machine with bag access. For an existing installation, ask its
operator for an HTTP address reachable from the client, such as
`http://api-server.local:5001`. This later becomes `backend.base_url`; the API
port may differ from the default, 5000. The wiki address and port do not provide
sensor data. API endpoints have no `/api` prefix.

A bag is a recording on the server with named message channels (topics) and
recording times. Step 3 discovers the available full bag paths, topics and time
ranges through `GET /metadata`; local client file paths cannot replace those
server paths.

Clone the client and change into the repository:

```bash
git clone https://github.com/digitalsow/rosbag2-analysis.git
cd rosbag2-analysis
python -m venv .venv
```

The pinned desktop profile supports Python 3.10–3.12; use Python 3.12 for a new
environment. Earlier local checks used Python 3.11;
the Windows offline environment now recorded uses CPython 3.12.16.
The environment and limits of its evidence are documented in the
[reproduction protocol](../research/reproducibility.en.md).
Native package availability depends on the platform and Python version.
In Windows PowerShell, activate the environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

On Linux/macOS, use:

```bash
source .venv/bin/activate
```

If the project environment is already active, skip creation and activation.
Install the dependencies in this environment once:

```bash
python -m pip install -r requirements.txt
```

The installation includes the wiki packages. Normal startup requires neither
a second virtual environment nor a separate Docker build.

`requirements.txt` pins direct desktop dependencies, including NumPy and
Open3D. It is not a full lockfile of transitive packages. The desktop environment
uses `opencv-python`; the headless profile uses `opencv-python-headless`.
Do not install both OpenCV variants into one environment. The public export supports
[custom detectors](camera.en.md#detector-plugin) as an optional extension.

## 2. Select your own configuration {#2-eigene-konfiguration-auswahlen}

A local copy keeps personal settings from replacing the tracked defaults.
You can use the ignored `var/` directory. In PowerShell:

```powershell
New-Item -ItemType Directory -Force var
Copy-Item config/config.yaml var/config.local.yaml
```

On Linux/macOS:

```bash
mkdir -p var
cp config/config.yaml var/config.local.yaml
```

Open `var/config.local.yaml` in a text editor. Suppose the API runs on the same
machine at `http://127.0.0.1:5001`: Change the **existing** entries as shown in
this excerpt. Keep the other entries; do not append duplicate sections to the
end of the file.

```yaml
backend:
  base_url: http://127.0.0.1:5001
paths:
  cache_dir: ./var/cache
  preconditions_dir: ./config/preconditions
  rosbag_dir: ""
aquisition:
  fetch_lidar_timestamps: false
plots:
  show_lidar_viewer: false
```

- **API address:** If the API runs on another machine or port, replace the
  address and port in `base_url`. Use the API port here, not the wiki port.
- **Local files:** Retrieved metadata is stored on the client under
  `./var/cache`. `preconditions_dir` still points to the supplied validation
  rules; keep those files.
- **No bag selection yet:** Leave `rosbag_dir: ""` empty for this initial run.
  Afterwards, take the full server-side bag path from the metadata.

The two LiDAR switches shown above are enabled in the current template; set
them to `false`. All other switches under `aquisition`, `jobs` and `plots` must
also remain `false`. For a mapping such as
`write_message_counts_excel: {enabled: true, required: true}`, change only
`enabled` to `false`. Keep the configuration spelling `aquisition`.

For the metadata-only run, also temporarily remove the line
`recording_profile: auto`. A recording profile is resolved only after selecting
a bag and is enabled again in step 4.

Relative runtime paths currently refer to the working directory even when the
configuration is stored in `var/`. Therefore, run all commands below from the
repository root. Details: [configuration reference](configuration.en.md).

## 3. Check metadata {#3-metadaten-prufen}

```bash
python scripts/main.py --config var/config.local.yaml --json
```

The application requests metadata even when no processing is enabled.
The JSON summary goes to stdout and logs to stderr. A successful run returns
`status: succeeded`, `exit_code: 0` and a successful `metadata.refresh` step.
A validated metadata snapshot is created in the selected cache. This checks
reachability and the metadata format; it does not yet analyse sensor data.

Within the active [snapshot generation](outputs.en.md#metadaten-snapshots),
`metadata.json` contains full bag paths and topics, and `time_ranges.json`
contains their recording intervals. The two `post_process_…` files describe
result bags. If errors occur, use the step code and message to consult
[troubleshooting](troubleshooting.en.md).

## 4. Enable the analysis you need {#4-gewunschte-analyse-aktivieren}

Enter the discovered path as `paths.rosbag_dir` and a valid UTC time window
as `time_window.start_utc`/`stop_utc`. Restore `recording_profile: auto` at the
top YAML level. Then follow the guide for
[GPS maps](gps-route.en.md), [Excel](excel.en.md), [camera](camera.en.md) or
[LiDAR](lidar.en.md), enabling only the switches required there.
The commands process real data and may change output files.

For desktop selection, open the same local configuration:

```bash
python scripts/main.py --config var/config.local.yaml --ui
```

The dialog edits the same YAML configuration. Select the original and result
bag separately; time fields use UTC. Sensor topics and available options
depend on the selected bag and enabled data requests. Selection rules,
defaults and units are covered by the [configuration reference](configuration.en.md),
and sensor workflows by [camera](camera.en.md) and [LiDAR](lidar.en.md).

Check success using step status, data quality and the
[documented outputs](outputs.en.md). Missing data is reported explicitly:
camera topics without frames produce a partial viewer result; valid empty
LiDAR frames can be processed successfully. An unknown topic or unsuitable
source remains an error.

## Optional flags {#optional-verfugbare-flags}

The default invocation uses `config/config.yaml` and needs no flags:

```bash
python scripts/main.py
```

| Optional flag | Effect |
| --- | --- |
| `--config <pfad>` | Use another YAML configuration instead of `config/config.yaml` |
| `--ui` | Open the desktop configuration helper before processing; can be used on its own |
| `--json` | Structured summary on stdout; no final wait for terminal input |
| `--no-wait` | Skip final terminal input; windows and viewers may still open |

Flags can be combined. Standalone plot switches may still open windows.
