---
translation_of: docs/operations/diagnostics.md
translation_source_sha256: db1cfbf2c8f6288acabbeff1fe39a53ceca36a248441c7eee3cea33e72628101
---

# Run identifiers and diagnostic metrics {#laufkennungen-und-diagnosemetriken}

This reference explains measurements from an analysis run. Status and exit
codes are under [pipeline](pipeline.en.md), HTTP measurement boundaries in the
[transport contract](http-client.en.md#laufzuordnung-und-phasenmessungen).

The existing result schema additionally contains `run_id`, `started_at_utc`
and `metrics`. Each step adds `duration_s` and `diagnostics` with available
HTTP identifiers, method, endpoint and status. Skipped steps have an execution
duration of 0 seconds. These additions change neither status evaluation nor
exit codes.

`metrics` groups measurements by step, phase, unit and, where applicable,
topic and endpoint. Each entry contains `count`, `total`, `min`, `max`, `p50`,
`p95` and `percentile_sample_count`. Counters and totals cover all observations;
percentiles use at most the latest 512 values per group. Sample memory therefore
does not grow with frame count. Time values use a monotonic clock and seconds;
byte and queue values carry their own unit. Missing measurements remain missing.

In addition to [HTTP phases](http-client.en.md#laufzuordnung-und-phasenmessungen),
measurements cover total step duration, Parquet decoding, camera undistortion,
point transformation, overlay projection/drawing and local display updates.
`prefetch.producer_wait`, `prefetch.consumer_wait` and `prefetch.depth` describe
queue wait times and observed occupancy, respectively. Concurrent phases may
overlap; their totals are not total elapsed time. CPU work and network waiting
are not GPU measurements either. `camera.draw_latency` spans `draw_idle` to the
Matplotlib draw event; `lidar.render_update` measures submission of batched
scene/legend changes to Open3D.

The result contains the measurement state at return time. After local
cancellation, an HTTP request already running in a worker may end later; its
final log still carries the same run identifier but does not amend JSON already
emitted. No new HTTP endpoints or server measurements are assumed.
