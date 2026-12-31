"""Dispatch export jobs and retain artifact references for the pipeline."""
from datetime import datetime, timezone
import io
import json
import logging
from pathlib import Path
from typing import Any, Dict
import zipfile

from src.core.api_formats import normalize_image_items
from src.core.metadata_cache import client_metadata_path
from src.core.pipeline_result import OperationError, PipelineResult, StepValue, execute_step
from src.core.workflow_contract import enabled, required
from src.exports import write_results
from src.exports.laz_export import kiss_local_map_laz_export, lidar_laz_export, sonar_laz_export
from src.utils import topic_utils

logger = logging.getLogger(__name__)


def _build_image_output_paths(cache_dir: Path, topic: str) -> tuple[Path, Path]:
    topic_slug = topic.strip("/").replace("/", "__") or "topic"
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base_dir = cache_dir.parent / "images"
    target_dir = base_dir / topic_slug / run_id
    target_dir.mkdir(parents=True, exist_ok=True)
    return target_dir, target_dir / "images_bundle.zip"


def _camera_topic_candidates(available_topics: list[str]) -> list[str]:
    """Preserve the historical left/right and raw/rectified preference order."""
    candidates = (f"/{side}/camera/{image}/compressed"
                  for side in ("left", "right") for image in ("image_raw", "image_rect"))
    return [topic for topic in candidates if topic in available_topics]


def _save_image_bundle(
    cache_dir: Path,
    topic: str,
    zip_bytes: bytes,
) -> dict[str, str | int]:
    _, zip_path = _build_image_output_paths(cache_dir, topic)
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as archive:
        members = archive.namelist()
        file_count = sum(not name.endswith("/") and name != "export_report.json" for name in members)
        report = json.loads(archive.read("export_report.json")) if "export_report.json" in members else {}
        complete = report.get("complete", True)
    if not file_count:
        raise OperationError('no_data', 'Camera bundle contains no image files')
    zip_path.write_bytes(zip_bytes)
    logger.log(logging.INFO if complete else logging.WARNING,
               "Camera ZIP: topic=%s files=%d complete=%s", topic, file_count, complete)

    return {
        "zip_path": str(zip_path),
        "file_count": file_count,
        "complete": complete,
    }


def download_camera_images_zip(cfg: Dict[str, Any], RosbagBackendClient) -> StepValue:
    """Export each selected camera with exact bag-scoped source references."""
    time_cfg = cfg.get('time_window', {})
    start, stop = time_cfg.get('start_utc'), time_cfg.get('stop_utc')
    if not start or not stop:
        raise OperationError('invalid_config', 'Camera ZIP requires a time window')
    cache = Path(cfg['paths']['cache_dir'])
    bag = cfg['paths']['rosbag_dir']
    available = topic_utils.get_topics_for_bag_from_metadata(client_metadata_path(RosbagBackendClient, cache), bag)
    requested = cfg.get('camera', {}).get('topics')
    topics = _camera_topic_candidates(available) if requested is None else requested
    if not topics or any(topic not in available for topic in topics):
        raise OperationError('unsupported_topic', 'Select camera topics from this recording for ZIP export')
    options = cfg.get('jobs', {}).get('download_camera_images_zip', {})
    options = options if isinstance(options, dict) else {}
    limit = options.get('items', options.get('max_items'))
    bundles, missing = [], []
    for topic in dict.fromkeys(topics):
        frame = RosbagBackendClient.get_camera_index(start, stop, [topic])
        if frame.empty:
            logger.warning("Camera ZIP: no frames in selected time window for topic=%s", topic)
            missing.append(topic)
            continue
        if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0:
            frame = frame.head(limit)
        items = normalize_image_items(frame.to_dict('records'))
        if any(item.get('directory') != bag or item.get('topic') != topic for item in items):
            raise OperationError('missing_identity', 'Camera ZIP index belongs to another bag or topic')
        payload = RosbagBackendClient.fetch_images_bundle(topic=topic, items=items, out_format='raw')
        if not payload:
            raise OperationError('no_data', 'Camera bundle returned no payload')
        bundle = _save_image_bundle(cache, topic, payload)
        bundles.append(dict(topic=topic, **bundle))
    if not bundles:
        raise OperationError('no_data', 'No images in the selected camera topics and time window')
    return StepValue(
        artifacts={"bundles": bundles, "file_count": sum(bundle["file_count"] for bundle in bundles)},
        quality={"topics_without_frames": missing},
        partial=bool(missing) or any(not bundle["complete"] for bundle in bundles),
    )


def _excel_path(cfg):
    return Path(cfg["paths"].get("excel_path", "./Versuchsuebersicht.xlsx"))


def _message_counts(cfg, client=None, *, private_workbook=False):
    report = write_results.write_message_counts_to_excel(
        excel_path=_excel_path(cfg),
        metadata_json_path=client_metadata_path(client, cfg['paths']['cache_dir']),
        sheet_name="Message_Counts",
        return_report=True,
        include_extra_topics=private_workbook,
    )
    if not report:
        detail = getattr(report, "error", None) or "No message counts or bag rows written"
        raise OperationError("write_failed", f"Could not write message counts: {detail}")
    return StepValue(artifacts={"excel_path": str(_excel_path(cfg))},
                     quality=report.to_dict(), partial=report.partial)


def run_jobs(cfg, RosbagBackendClient, result=None, dependencies=(), *, private_workbook=False):
    """Record each requested export; return step results for standalone callers."""
    result = PipelineResult() if result is None else result
    before = len(result.steps)
    operations = {
        "write_message_counts_excel": lambda: _message_counts(cfg, RosbagBackendClient, private_workbook=private_workbook),
        "download_sonar_laz_tiles": lambda: sonar_laz_export(cfg, RosbagBackendClient),
        "download_lidar_laz_tiles": lambda: lidar_laz_export(cfg, RosbagBackendClient),
        "download_kiss_local_map_laz_tiles": lambda: kiss_local_map_laz_export(cfg, RosbagBackendClient),
        "download_camera_images_zip": lambda: download_camera_images_zip(cfg, RosbagBackendClient),
    }
    for name, action in operations.items():
        option = cfg.get("jobs", {}).get(name, False)
        if not enabled(option):
            continue

        def export(action=action):
            paths = action()
            if isinstance(paths, StepValue):
                return paths
            if not isinstance(paths, dict) or not paths:
                raise OperationError("no_data", "Export returned no artifact references")
            return StepValue(artifacts=paths)

        execute_step(result, "jobs." + name, export, required=required(option),
                     dependencies=dependencies)
    return result.steps[before:]


def save_calculation_results(cfg, calculated_scalars, logger=logger, *, private_workbook=False):
    """A failed writer must not be logged as a successful requested job."""
    # Many recording folders are literally named "rosbag". A new job row
    # must be identified by its complete catalog path.
    name = (cfg.get("paths", {}).get("rosbag_dir") if private_workbook
            else cfg.get("time_window", {}).get("bagfolder_name"))
    if not name:
        raise OperationError("missing_identity", "Missing time_window.bagfolder_name")
    ok = write_results.write_calculation_summaries_to_excel(
        excel_path=_excel_path(cfg), calculated_scalars=calculated_scalars,
        bagfolder_name=name, sheet_name="Berechnungen",
        rosbag_col_header="Rosbag Foldername", append_missing=private_workbook,
    )
    if not ok:
        raise OperationError("write_failed", "Could not write calculation summaries")
    return {"excel_path": str(_excel_path(cfg))}
