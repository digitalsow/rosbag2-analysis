"""Multi-camera desktop preview and best-effort playback of recorded frames."""
import logging
from queue import Empty
import time

import matplotlib.pyplot as plt

from src.core.camera_context import camera_options
from src.core.camera_pages import validate_request
from src.core.camera_stream import CameraFrameReader
from src.core.pipeline_result import OperationError

logger = logging.getLogger(__name__)


def show_camera(client, selection, options, *, pointcloud_timestamps=None):
    """First frame per topic or successive images with bounded pixel memory.

    Each subplot keeps its latest received frame and exact recording timestamp.
    Consume as fast as transport/decoding permit. max_fps caps redraws across panels;
    late display frames are counted while transport remains independently bounded.
    Only the worker performs frame HTTP calls; plotting stays on this thread.
    """
    from src.plots.camera_panels import CameraPanels

    options = camera_options({"camera": options}, require_topics=True)
    validate_request(selection)
    if selection.get("cursor") is not None:
        raise OperationError("invalid_config", "Start a new camera viewer without a previous cursor")
    topics = options["topics"]
    if set(selection["topics"]) != set(topics) or selection["mode"] != options["mode"]:
        raise OperationError("invalid_config", "Camera selection and viewer settings differ; start a new selection")
    if options["lidar_overlay"] and pointcloud_timestamps is None:
        raise OperationError("missing_data", "Plot Lidar over Camera requires the acquired LiDAR index")

    reader = CameraFrameReader(
        client.camera_reader, selection, window_seconds=options["window_seconds"],
        prefetch_pages=options["prefetch_pages"], overlay_options=options if options["lidar_overlay"] else None,
        pointcloud_timestamps=pointcloud_timestamps, detection_options=options["detection"],
    )
    panels = CameraPanels(plt, topics, options)
    last_display = 0.0
    try:
        plt.show(block=False)
        reader.start()
        while not panels.closed and plt.fignum_exists(panels.figure.number):
            # Bound work per tick so a full queue cannot starve window events.
            for _ in range(64):
                if panels.finished:
                    break
                try:
                    event = reader.events.get_nowait()
                except Empty:
                    break
                panels.accept(*event)
            if panels.ready and (panels.finished or options["mode"] == "first_frame"
                                 or time.monotonic() - last_display >= 1 / options["max_fps"]):
                last_display = time.monotonic()
                panels.redraw()
            plt.pause(.01)
        quality = panels.quality
        quality["closed_by_user"] = not panels.finished
        logger.info("Camera viewer: received=%d displayed=%d skipped=%d missing_topics=%d closed_by_user=%s",
                    quality["frames_received"], quality["frames_displayed"], quality["frames_skipped_for_display"],
                    len(quality["topics_without_frames"]), quality["closed_by_user"])
        return quality
    finally:
        try:
            if reader.thread.ident is not None:
                panels.quality["request_in_flight_on_close"] = reader.close()
        finally:
            plt.close(panels.figure)
