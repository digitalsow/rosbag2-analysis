"""Submit LAZ jobs using the time window of the corresponding bag collection."""
import json
import logging
from pathlib import Path
import zipfile

from src.core.pipeline_result import StepValue, OperationError

logger = logging.getLogger(__name__)


def sonar_laz_export(cfg, RosbagBackendClient):
    paths = cfg["paths"]
    window = cfg["time_window"]

    return RosbagBackendClient.get_sonar_laz_tiles(
        paths["rosbag_dir"],
        paths["sonar_export_dir"],
        window["start_utc"],
        window["stop_utc"],
        local_out_dir=Path(paths["local_sonar_out_dir"]),
    )


def lidar_laz_export(cfg, RosbagBackendClient):
    paths = cfg["paths"]
    window = cfg["time_window"]

    result = RosbagBackendClient.get_lidar_laz_tiles(
        paths["rosbag_dir"],
        paths["lidar_export_dir"],
        start_utc=window["start_utc"],
        end_utc=window["stop_utc"],
        local_out_dir=Path(paths["local_lidar_out_dir"]),
    )
    # Read metadata from THIS response ZIP: an old extraction directory may
    # contain leftovers. A manifest-only export is valid and still informative.
    with zipfile.ZipFile(result["zip_path"]) as archive:
        if "metadata.json" not in archive.namelist():
            raise OperationError("invalid_response", "LiDAR export has no metadata.json")
        manifest = json.loads(archive.read("metadata.json"))
    if manifest.get("complete") is not True or not isinstance(manifest.get("stats"), dict):
        raise OperationError("invalid_response", "LiDAR export manifest is incomplete")
    warnings = manifest.get("warnings", [])
    for warning in warnings:
        logger.warning("LiDAR export %s: %s", warning["code"], warning["message"])
    stats = manifest["stats"]
    logger.info("LiDAR export: frames=%s points=%s files=%s warnings=%d",
                stats.get("frames_read", "-"), stats.get("points_processed_total", "-"),
                stats.get("files_written", "-"), len(warnings))
    return StepValue(
        artifacts=result,
        quality={"stats": stats, "warnings": warnings,
                 "configuration_revision": (manifest.get("sensor_configuration") or {}).get("revision")},
    )


def kiss_local_map_laz_export(cfg, RosbagBackendClient):
    paths = cfg["paths"]
    window = cfg["time_window"]
    return RosbagBackendClient.get_kiss_local_map_laz_tiles(
        window["post_bagfolder_name"],
        window["post_start_utc"],
        window["post_stop_utc"],
        local_out_dir=Path(paths["local_kiss_out_dir"]),
    )
