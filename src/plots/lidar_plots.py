"""Display bag-scoped PointCloud2 frames using the API's resolved geometry."""
import logging

import numpy as np
import open3d as o3d

from src.core.api_formats import pointcloud_reference
from src.core.lidar_context import transform_for_frame, validate_sensor_configuration
from src.core.lidar_observations import topic_colors
from src.core.pipeline_result import OperationError, require_data
from src.plots.lidar_viewer import LidarViewer

logger = logging.getLogger(__name__)


def show_lidar(client, pointcloud_timestamps, configuration=None):
    """Empty clouds are valid observations; clear stale geometry and continue.

    There is one geometry per topic, with no fixed sensor count. The API owns
    frame-graph resolution; recording time selects its applicable epoch. No
    calibration is guessed from a topic name or the legacy map.datasource.
    """
    from src.core.observability import measure
    require_data(pointcloud_timestamps, "LiDAR index")
    configuration = validate_sensor_configuration(
        configuration if configuration is not None
        else pointcloud_timestamps.attrs.get("sensor_configuration")
        or client.lidar_configuration_for_index(pointcloud_timestamps))
    quality = {"frames_read": 0, "frames_empty": 0, "frames_nonempty": 0,
               "frames_without_finite_points": 0, "frames_by_topic": {}, "warnings": [],
               "configuration_revision": configuration["revision"],
               "bag_id": configuration["bag"]["bag_id"]}
    # Include selected topics with no index rows. An absent observation must
    # remain distinguishable from a received cloud containing zero points.
    topics = list(dict.fromkeys(pointcloud_timestamps.attrs.get(
        "selected_point_topics", pointcloud_timestamps["topic"].tolist())))
    counts = pointcloud_timestamps["topic"].value_counts()
    colors = topic_colors(topics)
    vis = LidarViewer(o3d, {topic: int(counts.get(topic, 0)) for topic in topics})
    geometries = {}
    window_open, target_frame, closed_by_user = False, None, False
    def references():
        for row in pointcloud_timestamps.itertuples(index=False, name=None):
            ref = pointcloud_reference(dict(zip(pointcloud_timestamps.columns, row)))
            if ref["directory"] != configuration["bag"]["directory"]:
                raise OperationError("missing_identity", "LiDAR index does not belong to this configuration")
            yield ref
    def pump():
        nonlocal closed_by_user
        if window_open:
            if vis.poll_events() is False:
                closed_by_user = True
                return False
        return True
    stream = client.iter_pointcloud_frames(references(), on_wait=pump)
    try:
        if not vis.create_window():
            raise OperationError('render_unavailable', 'Could not open LiDAR viewer window')
        window_open = True
        for ref, points, meta in stream:
            if ref["directory"] != configuration["bag"]["directory"]:
                raise OperationError("missing_identity", "LiDAR index does not belong to this configuration")
            topic = ref["topic"]
            stats = quality["frames_by_topic"].setdefault(topic, {
                "frames_read": 0, "frames_empty": 0, "frames_nonempty": 0,
                "frames_without_finite_points": 0})
            quality["frames_read"] += 1
            stats["frames_read"] += 1
            if points is None or points.ndim != 2 or points.shape[1] != 3:
                raise OperationError("invalid_data", "Pointcloud decoder did not return Nx3 XYZ")
            point_count = len(points)
            visible_points = 0
            if len(points) == 0:
                quality["frames_empty"] += 1
                stats["frames_empty"] += 1
                if topic in geometries:
                    vis.remove_geometry(geometries.pop(topic), reset_bounding_box=False)
            else:
                quality["frames_nonempty"] += 1
                stats["frames_nonempty"] += 1
                points = points[np.isfinite(points).all(axis=1)]
                if not len(points):
                    quality["frames_without_finite_points"] += 1
                    stats["frames_without_finite_points"] += 1
                    if topic in geometries:
                        vis.remove_geometry(geometries.pop(topic), reset_bounding_box=False)
                else:
                    visible_points = len(points)
                    matrix, current_target = transform_for_frame(
                        configuration, topic, meta.get("frame_id"), ref["timestamp_ns"])
                    if target_frame is not None and current_target != target_frame:
                        raise OperationError("target_frame_required", "Selected sensors resolve to different target frames; set lidar.target_frame")
                    target_frame = current_target
                    with measure('lidar.transform', topic=topic):
                        points = points @ matrix[:3, :3].T + matrix[:3, 3]
                    if topic not in geometries:
                        geometry = o3d.geometry.PointCloud()
                        geometry.points = o3d.utility.Vector3dVector(points)
                        geometry.paint_uniform_color(colors[topic])
                        geometries[topic] = geometry
                        vis.add_geometry(geometry, reset_bounding_box=True)
                    else:
                        geometries[topic].points = o3d.utility.Vector3dVector(points)
                        geometries[topic].paint_uniform_color(colors[topic])
                        vis.update_geometry(geometries[topic])
            # Empty frames retain their observation without requiring geometry.
            vis.update_sensor(ref, point_count, visible_points, target_frame)
            if window_open:
                if vis.poll_events() is False:
                    closed_by_user = True
                    break  # The user closed the viewer; do not keep fetching.
                vis.update_renderer()
        if quality["frames_read"] == quality["frames_empty"]:
            quality["warnings"].append({"code": "all_frames_empty", "message": "All received LiDAR frames are empty"})
        elif not geometries:
            quality["warnings"].append({"code": "no_visible_points", "message": "No visible points remain in the current frames"})
        for warning in quality["warnings"]:
            logger.warning("%s: %s", warning["code"], warning["message"])
        if window_open and not closed_by_user:
            vis.update_renderer(force=True)
            vis.run()
        if isinstance(getattr(vis, 'metrics', None), dict):
            quality['render'] = dict(vis.metrics)
        return quality
    finally:
        stream.close()
        # Also covers partially constructed native windows after init errors.
        vis.destroy_window()
