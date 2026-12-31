"""Shared operation names and dependencies, without network or GUI imports.

Legacy YAML spelling (aquisition) is deliberately preserved. Both configuration
validation and execution use this catalog so enabled work cannot be ignored.
"""
ACQUISITIONS = {
    "fetch_gps_data": ("fetch_gps_data", "gps_data"),
    "post_process_odom_data": ("fetch_post_process_odom_data", "post_process_odom_data"),
    "fetch_motors_data": ("fetch_motors_data", "motors_data"),
    "fetch_anemometer_data": ("fetch_anemometer_data", "anemometer_data"),
    "fetch_lidar_timestamps": ("lidar_timestamps_and_viewer", "pointcloud_timestamps"),
    "fetch_camera_timestamps": ("fetch_camera_timestamps", "image_timestamps"),
}
JOBS = (
    "write_message_counts_excel", "write_calculation_results_excel",
    "download_sonar_laz_tiles", "download_lidar_laz_tiles",
    "download_kiss_local_map_laz_tiles", "download_camera_images_zip",
)
GPS_PLOTS = (
    "plot_gps_pose_over_time_bug_vs_heck", "plot_gps_pose_over_time",
    "plot_nav_sat_fix_over_time", "plot_twist_over_time", "plot_imu_over_time",
    "plot_imu_raw_over_time", "plot_imu_and_imu_raw_over_time",
    "plot_magnetic_field_over_time", "plot_barometric_pressure_over_time",
    "plot_filter_status_over_time", "plot_temperature_over_time", "plot_route_map",
)
PLOT_DEPENDENCIES = {key: ("aquisition.fetch_gps_data",) for key in GPS_PLOTS}
PLOT_DEPENDENCIES.update({
    "plot_gnss_velocity_over_time": ("calculations.gps",),
    "plot_gnss_acceleration_over_time": ("calculations.gps",),
    "plot_motor_over_time_propulsion_and_steering": ("aquisition.fetch_motors_data",),
    "plot_motor_over_time_powerconsumption": ("aquisition.fetch_motors_data",),
    "plot_anemometer_data_over_time": ("aquisition.fetch_anemometer_data",),
    "plot_pose_w_over_anemometer_compass": ("aquisition.fetch_gps_data", "aquisition.fetch_anemometer_data"),
    "plot_route_map_all_odom": ("aquisition.fetch_gps_data", "aquisition.post_process_odom_data"),
    "show_camera_viewer": ("aquisition.fetch_camera_timestamps",),
    "show_lidar_viewer": ("aquisition.fetch_lidar_timestamps",),
})
JOB_DEPENDENCIES = {"write_calculation_results_excel": ("calculations.gps",)}


def gnss_position_only(cfg):
    """Position views need no unrelated IMU/pose tables in their export/cache."""
    from src.core.gnss_options import gnss_options, POSITION_PLOTS
    mode = gnss_options(cfg)['mode']
    if mode != 'auto':
        return mode == 'positions'
    consumers = {name for name in selected(cfg, 'plots')
                 if any(dependency in ('aquisition.fetch_gps_data', 'calculations.gps')
                        for dependency in PLOT_DEPENDENCIES.get(name, ()))}
    return bool(consumers) and consumers <= POSITION_PLOTS


def enabled(value):
    """Booleans remain valid; mappings support enabled/required and job options."""
    return value is True or isinstance(value, dict) and value.get("enabled") is True


def required(value):
    return not isinstance(value, dict) or value.get("required", True) is True


def set_enabled(value, flag):
    """UI toggles must preserve required/options of mapping-shaped operations."""
    return {**value, "enabled": bool(flag)} if isinstance(value, dict) else bool(flag)


def selected(cfg, section):
    return [name for name, value in cfg.get(section, {}).items() if enabled(value)]


def operation_enabled(cfg, identifier):
    if identifier == "calculations.gps":
        return enabled(cfg.get("aquisition", {}).get("fetch_gps_data", False))
    section, name = identifier.split(".", 1)
    return enabled(cfg.get(section, {}).get(name, False))
