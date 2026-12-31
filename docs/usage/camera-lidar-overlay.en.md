---
translation_of: docs/usage/camera-lidar-overlay.md
translation_source_sha256: 4572ef163b2863436ca02290ceb5f8286209de586d09924dc3fdf83851e5636b
---

# Project LiDAR onto camera images {#lidar-auf-kamerabilder-projizieren}

An overlay draws spatial LiDAR measurements at their expected positions in a
camera image. Each camera/LiDAR pair needs suitable calibration and temporally
corresponding recordings. Optional object detection independently adds classes
and 2D boxes.

## Public export scope {#umfang-des-veroffentlichungsexports}

`rosbag2-analysis` includes projection and pairing code. Optional detections
come from your own detector. Supply an approved calibration for each pair.
Calibration files and the calibration procedure are reserved for a separate
publication. The [study guide](../research/reproducibility.en.md)
explains how to check the geometry with separately supplied inputs.

## Basic principle {#grundprinzip}

1. Match image and point cloud using **sensor header times**. Keep the exact
   recording reference for data retrieval.
2. Transform LiDAR points into camera coordinates with the determined overlay matrix.
3. Project points to pixels using camera intrinsics and distortion parameters.
   Discard invalid points, points behind the camera and outside the image.
4. Optionally detect objects in the original image, then display points, boxes
   and labels together.

Temporal matching and spatial calibration solve different problems. A matching
timestamp does not confirm spatial accuracy. Missing calibration is never
replaced with another camera's matrix.

## Use in the standalone viewer {#im-standalone-viewer-verwenden}

Enable camera/LiDAR acquisition and `plots.show_camera_viewer`. Adjust the following example to your own
registered sensor pairs.

```yaml
camera:
  topics: [/aft/camera/image_raw/compressed, /right/camera/image_raw/compressed]
  mode: stream
  lidar_overlay: true
  overlay_matches_only: true
  overlay_max_delta_ms: 25
lidar:
  point_topics: [/lidar_aft/points_raw, /lidar_front/points_raw]
```

`overlay_max_delta_ms` is the inclusive header-time tolerance (default 25 ms,
integers 0–1000). `overlay_matches_only` shows confirmed pairs only; without
filtering, unmatched originals remain visible with a notice. Other cameras may
follow in time but receive no projection without their own profile.
Topic selection, startup and source rate: [camera](camera.en.md),
[LiDAR](lidar.en.md), [configuration](configuration.en.md).

## Result {#ergebnis}

The viewer shows the original image, projected points and optional model
predictions. `quality.lidar_overlay` reports pairings and rejected matches;
each image retains calibration ID, LiDAR reference and time offset. Empty
clouds are valid pairs. 2D boxes establish neither reliable 3D object boundaries
nor collision distances. Model selection:
[your own detector](camera.en.md#detector-plugin).
