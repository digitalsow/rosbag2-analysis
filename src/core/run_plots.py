"""Dispatch selected plots while keeping desktop imports out of validation."""
from importlib import import_module
from pathlib import Path

import yaml

from src.core.pipeline_result import StepValue
from src.core.workflow_contract import GPS_PLOTS, enabled


def _load_subconfig_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as stream:
        data = yaml.safe_load(stream)
    return data if isinstance(data, dict) else {}


def _plot_series(plots, selected, data, vectors):
    for name in GPS_PLOTS:
        if name == "plot_route_map" or name not in selected:
            continue
        options = {"target": 1000} if name == "plot_gps_pose_over_time_bug_vs_heck" else {}
        getattr(plots, name)(data.gps_data, **options)

    for name, column in (("plot_gnss_velocity_over_time", "speed_mps"),
                         ("plot_gnss_acceleration_over_time", "acceleration_mps2")):
        if name in selected:
            motion = vectors.gnss_motion.dropna(subset=[column])
            derivation = getattr(vectors, 'gnss_derivation', None)
            getattr(plots, name)(motion.timestamp, motion[column], motion.segment,
                                 vectors.quality["motion_time_source"],
                                 steps=derivation.steps if derivation else None)

    if "plot_motor_over_time_propulsion_and_steering" in selected:
        plots.plot_motor_over_time_propulsion_and_steering(data.motors_data)
    if "plot_motor_over_time_powerconsumption" in selected:
        plots.plot_motor_over_time_powerconsumption(data.motors_data)
    if "plot_anemometer_data_over_time" in selected:
        plots.plot_anemometer_data_over_time(data.anemometer_data)
    if "plot_pose_w_over_anemometer_compass" in selected:
        plots.plot_pose_w_over_anemometer_compass(data.gps_data, data.anemometer_data)


def _plot_map(plots, name, cfg, data):
    settings = _load_subconfig_yaml(Path("config/plot_sub_configs/plot_route_map.yaml"))
    options = {
        "mapbox_token": cfg.get("map", {}).get("mapbox_token"),
        "gnss_fix_df": data.gps_data.gnss_heck.nav_sat_fix,
        "plot_cfg": settings["plot"] if isinstance(settings.get("plot"), dict) else {},
    }
    if name == "plot_route_map_all_odom":
        post = data.post_process_odom_data
        options.update(
            gps_filtered_heck_df=post.gps.filtered_heck,
            kiss_odom_df=post.kiss.odometry,
            odom_local_df=getattr(post.odometry, "local", None),
            odom_global_df=getattr(post.odometry, "global", None),
            odom_gps_heck_df=getattr(post.odometry, "gps_heck", None),
            cols={source: {"x": "pose.pose.position.x", "y": "pose.pose.position.y"}
                  for source in ("kiss", "odom_local", "odom_global", "odom_gps_heck")},
        )
    figure = getattr(plots, name)(**options)
    return figure.layout.meta or {}


def run_plots(cfg, RosbagBackendClient, extracted_data, calculated_vectors, available_topics):
    """Render a pipeline step. Keep the legacy arguments for standalone callers."""
    plots = import_module("src.plots")
    selected = {name for name, flag in cfg.get("plots", {}).items() if enabled(flag)}
    _plot_series(plots, selected, extracted_data, calculated_vectors)

    quality = {}
    for name in ("plot_route_map", "plot_route_map_all_odom"):
        if name in selected:
            quality = _plot_map(plots, name, cfg, extracted_data)
    if "show_camera_viewer" in selected:
        camera = cfg.get("camera", {})
        extra = {"pointcloud_timestamps": extracted_data.pointcloud_timestamps} if camera.get("lidar_overlay") else {}
        quality = plots.show_camera(RosbagBackendClient, extracted_data.image_timestamps, camera, **extra)
    if "show_lidar_viewer" in selected:
        quality = plots.show_lidar(RosbagBackendClient, extracted_data.pointcloud_timestamps)

    partial = bool(quality.get("dropped_samples") or quality.get("topics_without_frames"))
    return StepValue(quality=quality, partial=partial)
