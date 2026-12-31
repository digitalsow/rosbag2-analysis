"""Stable plot exports; import optional desktop dependencies only when selected."""
from importlib import import_module

_EXPORTS = {'plot_gps_pose_over_time_bug_vs_heck': ('over_time_plots', 'plot_gps_pose_over_time_bug_vs_heck'),
 'plot_gps_pose_over_time': ('over_time_plots', 'plot_gps_pose_over_time'),
 'plot_nav_sat_fix_over_time': ('over_time_plots', 'plot_nav_sat_fix_over_time'),
 'plot_twist_over_time': ('over_time_plots', 'plot_twist_over_time'),
 'plot_imu_over_time': ('over_time_plots', 'plot_imu_over_time'),
 'plot_imu_raw_over_time': ('over_time_plots', 'plot_imu_raw_over_time'),
 'plot_magnetic_field_over_time': ('over_time_plots', 'plot_magnetic_field_over_time'),
 'plot_barometric_pressure_over_time': ('over_time_plots', 'plot_barometric_pressure_over_time'),
 'plot_filter_status_over_time': ('over_time_plots', 'plot_filter_status_over_time'),
 'plot_temperature_over_time': ('over_time_plots', 'plot_temperature_over_time'),
 'plot_motor_over_time_propulsion_and_steering': ('over_time_plots',
                                                  'plot_motor_over_time_propulsion_and_steering'),
 'plot_motor_over_time_powerconsumption': ('over_time_plots',
                                           'plot_motor_over_time_powerconsumption'),
 'plot_anemometer_data_over_time': ('over_time_plots', 'plot_anemometer_data_over_time'),
 'plot_imu_and_imu_raw_over_time': ('over_time_plots', 'plot_imu_and_imu_raw_over_time'),
 'plot_gnss_velocity_over_time': ('over_time_plots', 'plot_gnss_velocity_over_time'),
 'plot_gnss_acceleration_over_time': ('over_time_plots', 'plot_gnss_acceleration_over_time'),
 'plot_pose_w_over_anemometer_compass': ('mixed_plots', 'plot_pose_w_over_anemometer_compass'),
 'plot_route_map': ('map_plots', 'plot_route_map'),
 'plot_route_map_all_odom': ('map_plots', 'plot_route_map_all_odom'),
 'show_camera': ('image_plots', 'show_camera'),
 'show_lidar': ('lidar_plots', 'show_lidar')}
__all__ = ['plot_gps_pose_over_time',
 'plot_gps_pose_over_time_bug_vs_heck',
 'plot_nav_sat_fix_over_time',
 'plot_twist_over_time',
 'plot_imu_over_time',
 'plot_imu_raw_over_time',
 'plot_imu_and_imu_raw_over_time',
 'plot_magnetic_field_over_time',
 'plot_barometric_pressure_over_time',
 'plot_filter_status_over_time',
 'plot_temperature_over_time',
 'plot_anemometer_data_over_time',
 'plot_motor_over_time_propulsion_and_steering',
 'plot_motor_over_time_powerconsumption',
 'plot_gnss_velocity_over_time',
 'plot_gnss_acceleration_over_time',
 'show_camera',
 'show_lidar',
 'plot_pose_w_over_anemometer_compass',
 'plot_route_map',
 'plot_route_map_all_odom']


def __getattr__(name):
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute = _EXPORTS[name]
    value = getattr(import_module("." + module_name, __name__), attribute)
    globals()[name] = value
    return value
