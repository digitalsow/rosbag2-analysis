"""Select a recorded IMU stream and expose the columns used by existing plots."""
import numpy as np

IMU_TOPICS = {
    "unilidar_imu": "/unilidar/imu",
    "pixhawk_imu": "/fmu/out/sensor_combined",
}
IMU_ALIASES = ("/gnss_heck/imu", "/gnss_heck/imu_raw")


def selected_imu_topic(cfg):
    source = cfg.get("imu_source")
    if source is None:
        return None  # Preserve legacy GNSS topics/aliases for older configs.
    if not isinstance(source, str) or source not in IMU_TOPICS:
        raise ValueError("imu_source must be pixhawk_imu or unilidar_imu")
    return IMU_TOPICS[source]


def adapt_imu_frame(frame, topic):
    if topic != IMU_TOPICS["pixhawk_imu"] or frame.empty:
        return frame
    frame = frame.copy()
    for field, target in (("gyro_rad", "angular_velocity"),
                          ("accelerometer_m_s2", "linear_acceleration")):
        if field not in frame:
            raise ValueError(f"Pixhawk IMU export is missing {field}")

        def vector(value):
            if isinstance(value, str):
                value = np.fromstring(value[value.find("[") + 1:value.rfind("]")].replace(",", " "), sep=" ")
            value = np.asarray(value, dtype=float)
            if value.shape != (3,):
                raise ValueError(f"Pixhawk IMU {field} must contain three components")
            return value

        values = np.stack(frame[field].map(vector).to_numpy())
        for index, axis in enumerate("xyz"):
            frame[f"{target}.{axis}"] = values[:, index]
    # SensorCombined has no orientation estimate. Never fabricate a quaternion.
    for axis in "xyzw":
        frame[f"orientation.{axis}"] = np.nan
    return frame
