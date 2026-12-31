---
translation_of: docs/usage/gps-route.md
translation_source_sha256: 5657611f6f8663fd6e4c25fca2d2f4ad12cc175abb3972332ddad2ff09a8de07
---

# GPS data and route maps {#gps-daten-und-routenkarte}

Complete the [quickstart](quickstart.en.md), then verify the original bag and UTC
window. The ROSbag data API `db3_rest_api` supplies the selected GNSS/IMU topic
tables through `GET /download_topic_data`. Quality checks, motion calculations
and route maps are then produced in this client; the API does not provide a finished map. Position views need `/gnss_heck/nav_sat_fix` in the selected bag; the
full profile is in `RosbagBackendClient.get_pose_gnss_imu_data`.

![GNSS request, quality checks and schematic route map; calculations and the map plot produce separate results.](../assets/illustrations/gnss-route-flow.svg)

## Workflow {#ablauf}

1. Set `aquisition.fetch_gps_data: true` and `plots.plot_route_map: true`;
   disable unused operations.
2. Choose `gnss.mode`: `auto` reduces position-only views, `positions` fetches
   only NavSatFix and rejects incompatible sensor plots, `full` fetches the
   complete GNSS/IMU/pose profile.
3. Optionally set `gnss.sample_every` to 2, 5 or 10 (default 1). Local thinning
   before cache/calculation retains endpoints, invalid fixes and their neighbours;
   it does not save transferred bytes and may change derived metrics.
4. Run from the repository:

```bash
python scripts/main.py --config var/config.local.yaml --json
```

For odometry comparisons, use `plot_route_map_all_odom`,
`aquisition.post_process_odom_data` and the separate postprocessing window.

## How are speed and acceleration calculated? {#wie-werden-geschwindigkeit-und-beschleunigung-berechnet}

Keep both ROS header fields and all position samples (`gnss.sample_every: 1`)
for the stern receiver `gnss_heck.nav_sat_fix`. The positions-only request
suffices. Neither Twist nor IMU is required for motion. Recording time selects
the interval. Header time determines elapsed measurement time. Equal headers
keep the first valid message. Reversed time and incomplete header columns are
errors. Streams without headers use recording time, preferably `bag_timestamp_ns`.

Horizontal distances use EPSG:32633 within UTM zone 33N and WGS84 geodesics
elsewhere. Distance sums valid position increments before speed filtering.
Position jumps can inflate this sum. Acceleration describes the rate of change
of speed along the track and excludes lateral acceleration.

For full-rate 50 Hz data (median interval of 18 to 22 ms) the steps are as follows.

1. Divide distance by the exact header interval. Invalid fixes and gaps of
   at least 100 ms separate segments.
2. Use the local experiment's Hampel variant. A centred 3 s running median
   of speed is followed by a centred 3 s median of absolute residuals from
   their respective local medians. Reject deviations above the greater of
   0.05 m/s and 3 × 1.4826 times this second series.
3. Linearly interpolate at 20 ms from the first surviving speed timestamp in
   each segment. Gaps of 100 ms or more stay open. Fragments shorter than
   151 grid samples have no fit.
4. Fit a degree-two Savitzky-Golay polynomial over 151 interpolated samples.
   Both speed and the first derivative use the same fit. One-sided fits
   can affect extrema at the edges.

Both motion plots show raw values above the teal fit or its derivative on
a separate scale. Orange crosses mark speeds rejected by the Hampel test,
blue dots the remaining speeds. For acceleration, crosses mark raw differences
Δv/Δt involving at least one rejected speed. There is no separate outlier
test for acceleration.

Headerless streams, different rates and explicitly thinned data use native
intervals (`native_intervals`). A single interval below 0.5 s yields distance
only in this mode. Quality includes the clock, method, duplicates, exclusions
and gaps. `partial_coverage` indicates limited coverage. The web export includes
the segmented time series as `calculated-gnss_motion-*.csv.gz`.

### Recompute selected recordings locally {#ausgewaehlte-aufzeichnungen-lokal-nachrechnen}

```bash
python scripts/main_local.py --store var/cache/extracted_data_all.sqlite3 --bag rosbag_20260313_105309 --figures rosbag_20260313_105309 --output var/gnss-study
```

Repeat `--bag` for each selected recording. Alternatively, use `--parquet-dir`
instead of `--store` to read one stern NavSatFix table named `<bag>.parquet`
per selection. A new output directory receives `summary.csv`, `quality.json`
and motion time series in Parquet format. For one valid 50 Hz run, `--figures`
adds intermediate values, plots comparing windows 25, 51, 151 and 301, and
PNG and PDF graphics. `timing.csv` separates historical millisecond formatting
and floating-point comparison from strict deviations exceeding 1 ms.
`steps.csv` also provides a comparison mask using a single median per window
without a minimum threshold.
