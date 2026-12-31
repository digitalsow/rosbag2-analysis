"""Resolve acquisition requests and attach usable results to the shared namespace."""
from __future__ import annotations

from functools import partial
import json

from src.core.camera_context import camera_options, camera_request, validate_camera_selection
from src.core.metadata_cache import client_metadata_path
from src.core.pipeline_result import OperationError, PipelineResult, StepValue, execute_step, require_data
from src.core.workflow_contract import ACQUISITIONS, enabled, gnss_position_only, required


class AcquisitionRunner:
    """Keep independent sources runnable when another fetch fails."""

    def __init__(self, cfg: dict, RosbagBackendClient, extracted_data: object, available_topics: list):
        self.cfg = cfg
        self.client = RosbagBackendClient
        self.extracted_data = extracted_data
        self.available_topics = available_topics
        window = cfg.get("time_window", {})
        self.start_utc = window.get("start_utc")
        self.stop_utc = window.get("stop_utc")
        self.post_start_utc = window.get("post_start_utc")
        self.post_stop_utc = window.get("post_stop_utc")

    def fetch_gps_data(self):
        profile = getattr(self.client, 'recording_profile', None)
        if (gnss_position_only(self.cfg) and not isinstance(profile, dict)
                and '/gnss_heck/nav_sat_fix' not in self.available_topics):
            bag = self.cfg.get('paths', {}).get('rosbag_dir', '')
            raise OperationError('missing_gnss_topic',
                f'Selected bag {bag} has no /gnss_heck/nav_sat_fix; select a recording with GNSS positions')
        return self.client.get_pose_gnss_imu_data(self.start_utc, self.stop_utc)

    def fetch_post_process_odom_data(self):
        return self.client.get_post_process_odom_data(self.post_start_utc, self.post_stop_utc)

    def fetch_motors_data(self):
        return self.client.get_motors_data(self.start_utc, self.stop_utc)

    def fetch_anemometer_data(self):
        return self.client.get_anemometer_data(self.start_utc, self.stop_utc)

    def lidar_timestamps_and_viewer(self):
        """The legacy method name denotes index acquisition only."""
        return self.client.get_lidar_timestamps(self.start_utc, self.stop_utc)

    def fetch_camera_timestamps(self):
        """Resolve explicit image topics against the refreshed bag inventory."""
        options = camera_options(self.cfg, require_topics=True)
        metadata_path = client_metadata_path(self.client, self.cfg["paths"]["cache_dir"])
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        validate_camera_selection(options["topics"], metadata, self.cfg["paths"]["rosbag_dir"])
        if enabled(self.cfg.get("plots", {}).get("show_camera_viewer", False)):
            # Preserve the legacy acquisition flag/namespace, but the viewer
            # now receives a selection descriptor instead of a complete index.
            # Its own worker fetches pages, so opening/closing stays responsive.
            return camera_request(self.cfg)
        return self.client.get_camera_index(
            self.start_utc, self.stop_utc, options["topics"])

    def _acquire(self, method, attribute):
        value = require_data(getattr(self, method)(), attribute)
        setattr(self.extracted_data, attribute, value)
        if attribute != "gps_data":
            return value

        samples = {}
        for sensor in ("gnss_heck", "gnss_bug"):
            frame = getattr(getattr(value, sensor, None), "nav_sat_fix", None)
            if "gnss_fetch" in getattr(frame, "attrs", {}):
                samples[sensor] = frame.attrs["gnss_fetch"]
        if not samples:
            return value
        return StepValue(value=value, quality={"gnss_fetch": samples},
                         partial=any("position_error" in sample for sample in samples.values()))


    def run(self, result=None, dependencies=()):
        """Return the legacy namespace and expose every selected fetch in steps.

        Failures are outcomes rather than swallowed log messages. Independent
        sources continue; dependent calculations/plots inspect the shared result.
        """
        result = PipelineResult() if result is None else result
        before = len(result.steps)
        for name, (method, attribute) in ACQUISITIONS.items():
            option = self.cfg.get("aquisition", {}).get(name, False)
            if not enabled(option):
                continue

            execute_step(result, "aquisition." + name, partial(self._acquire, method, attribute),
                         required=required(option), dependencies=dependencies)
        self.steps = result.steps[before:]
        return self.extracted_data
