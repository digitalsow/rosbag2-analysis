"""Bounded frame fetching with an independently owned HTTP client.

Closing the viewer prevents new requests. An in-flight request may finish under
its finite HTTP timeout; its worker eventually closes its own Session. There is
no global API cancellation, and the GUI thread never waits for network IO.
"""
from queue import Full, Queue
from threading import Event, Lock, Thread
from copy import deepcopy
from contextlib import nullcontext

from src.core.prefetch import Prefetch
import logging

from src.core.camera_context import camera_options
from src.core.camera_pages import CameraPageSequence, validate_request
from src.core.camera_windows import recording_windows, window_request, can_split_window
from src.core.pipeline_result import OperationError
from src.core.observability import worker_target

logger = logging.getLogger(__name__)


class CameraFrameReader:
    def __init__(self, client_factory, selection, *, window_seconds=30, overlay_options=None, pointcloud_timestamps=None, prefetch_pages=2, detection_options=None):
        validate_request(selection)
        if selection.get("cursor") is not None:
            raise OperationError("invalid_config", "A new camera viewer must start without a cursor")
        # Validate even for direct callers, before starting a background thread.
        self._window_seconds = camera_options({"camera": {"window_seconds": window_seconds}})["window_seconds"]
        if type(prefetch_pages) is not int or not 1 <= prefetch_pages <= 4:
            raise OperationError("invalid_config", "camera.prefetch_pages must be from 1 to 4")
        self._prefetch_pages = prefetch_pages
        self.events = Queue(maxsize=2)
        self._transport = None
        self.stop = Event()
        self._camera_request_lock = Lock()
        self._factory = client_factory
        self._selection = deepcopy(selection)
        if self._selection.get('source_rate') is not None:
            self._selection.setdefault('sampling_origin_utc', self._selection['start_utc'])
        self._source = None
        self._seen = set()
        self._windows_read = 0
        self._window_splits = 0
        self._overlay_options = overlay_options
        self._pointcloud_timestamps = pointcloud_timestamps
        self._overlay = None
        self._companions = None
        self._first_group = False
        self._first_group_ready = False
        self._detection_options = detection_options
        self._detector = None
        self.thread = Thread(target=worker_target(self._run), name="camera-frame-reader", daemon=True)

    def start(self):
        self.thread.start()

    def _send(self, event):
        while not self.stop.is_set():
            try:
                self.events.put(event, timeout=0.05)
                return True
            except Full:
                continue
        return False

    def _camera_page(self, client, request, *, stopped=None):
        # The API admits one camera-page build at a time. Coordinate this
        # reader's prefetch and targeted companion requests, without retries
        # or sharing HTTP Sessions across their owning threads.
        stopped = stopped or self.stop.is_set
        while not stopped():
            if self._camera_request_lock.acquire(timeout=.05):
                try:
                    return None if stopped() else client.get_camera_page(request)
                finally:
                    self._camera_request_lock.release()
        return None

    def _run(self):
        try:
            if self._detection_options and self._detection_options.get('enabled'):
                from src.core.camera_detection import CameraDetector
                self._detector = CameraDetector(self._detection_options)
            # Construct and use the Session exclusively in this thread.
            with (self._factory() if self._overlay_options is not None else nullcontext(None)) as client:
                if self._overlay_options is not None:
                    from src.core.lidar_camera_overlay import CameraLidarOverlay
                    self._overlay = CameraLidarOverlay(self._pointcloud_timestamps, self._selection,
                                                       self._overlay_options['overlay_max_delta_ms'], self.stop,
                                                       detector=self._detector,
                                                       matches_only=self._overlay_options.get('overlay_matches_only', False))
                    if self._overlay.matches_only and self._overlay.pairs and any(topic not in self._overlay.pairs for topic in self._selection['topics']):
                        from src.core.camera_companions import CameraCompanions
                        self._companions = CameraCompanions(self._overlay, self._selection['topics'],
                                                            selection=self._selection, page_loader=self._camera_page)
                    if not self._send(('overlay', self._overlay_summary(), None)):
                        return
                targets = ([topic for topic in self._selection['topics'] if topic in self._overlay.pairs]
                           if self._overlay is not None and self._overlay.matches_only and self._companions is None else self._selection['topics'])
                for first, last in recording_windows(self._selection, self._window_seconds):
                    if not targets:
                        break
                    # At most nine ranges pending: split depth is bounded, and
                    # future base windows are generated lazily, never catalogued.
                    pending = [(first, last, 0)]
                    while pending and not self.stop.is_set():
                        first, last, depth = pending.pop()
                        topics = targets
                        if self._selection["mode"] == "first_frame":
                            topics = [topic for topic in topics if topic not in self._seen]
                        request = window_request(self._selection, first, last, topics)
                        complete = self._read_window(client, request, first, last, depth)
                        if complete is False:
                            return
                        if complete is None:
                            # No page has been accepted. Replace this interval
                            # with two disjoint selections, in recording order.
                            middle = (first + last) // 2
                            pending.extend(((middle + 1, last, depth + 1), (first, middle, depth + 1)))
                            self._window_splits += 1
                            logger.warning("Camera MCAP chunk limit: subdividing window %s to %s (depth=%d)",
                                           request["start_utc"], request["end_utc"], depth + 1)
                        if self._first_group or self._selection["mode"] == "first_frame" and len(self._seen) == len(targets):
                            pending.clear()
                    if self.stop.is_set():
                        return
                    if self._first_group or self._selection["mode"] == "first_frame" and len(self._seen) == len(targets):
                        break
                if self._overlay is not None and not self._first_group:
                    exclude = self._seen if self._selection['mode'] == 'first_frame' else ()
                    finisher = self._companions or self._overlay
                    for value, pixels in finisher.flush(client, exclude):
                        if not self._deliver(value, pixels):
                            return
                        if self._first_preview_complete(value):
                            break
                summary = dict(windows_read=self._windows_read, window_splits=self._window_splits,
                    topics_without_frames=[t for t in self._selection["topics"] if t not in self._seen])
                if self._overlay is not None:
                    summary['lidar_overlay'] = self._overlay_summary()
                if self._detector is not None:
                    summary['detection'] = self._detector.summary()
                self._send(("done", summary, None))
        except Exception as exc:
            self._send(("error", exc, None))

    def _read_window(self, client, request, first, last, depth):
        """Fully consume one selection; cursors and missing topics are local.

        A bag's source inventory must stay identical across *all* windows. Only
        the window-specific ordering/missing-topic checks restart here.
        Return True on completion, False on close, None for a safe subdivision
        before receiving the first page. All other failures propagate intact.
        """
        if self._overlay is not None:
            request = dict(request, mode='stream')

        def pages(stopped):
            sequence = CameraPageSequence()
            current_request = request
            with self._factory() as transport:
                while not stopped():
                    page = self._camera_page(transport, current_request, stopped=stopped)
                    if stopped():
                        return
                    if self._source is not None and page.manifest["source"] != self._source:
                        raise OperationError("camera_source_changed", "Camera source changed between recording windows")
                    state = sequence.check(page)
                    if self._source is None:
                        self._source = deepcopy(page.manifest["source"])
                    sequence.commit(page, state)
                    yield page
                    if page.manifest["complete"]:
                        return
                    current_request = dict(current_request, cursor=page.manifest["next_cursor"])

        received = False
        transport = Prefetch(pages, capacity=self._prefetch_pages, stop=self.stop)
        self._transport = transport
        with transport:
            try:
                for page in transport:
                    received = True
                    summary = dict(window_topics_without_frames=page.manifest["topics_without_frames"],
                        windows_read=self._windows_read, window_splits=self._window_splits,
                        source_signature=page.manifest["source"]["signature"],
                        page_frames=len(page.frames), complete=page.manifest["complete"])
                    if not self._send(("page", summary, None)):
                        return False
                    if self._overlay is not None:
                        self._overlay.prepare_page(page, client)
                    for frame in page.frames:
                        if self.stop.is_set():
                            return False
                        if self._selection['mode'] == 'first_frame' and frame['topic'] in self._seen:
                            continue
                        if self._companions is not None:
                            results = self._companions.push(page, frame, client)
                        elif self._overlay is not None:
                            result = self._overlay.push(page, frame, client)
                            results = [] if result is None else [result]
                        else:
                            results = [(frame['reference'], page.decode(frame))]
                        for value, pixels in results:
                            if not self._deliver(value, pixels):
                                return False
                            if self._first_preview_complete(value):
                                self._first_group = True
                                return True
                        if self._overlay is not None and self._selection['mode'] == 'first_frame' and len(self._seen) == len(self._selection['topics']):
                            return True
                    if page.manifest["complete"]:
                        self._windows_read += 1
                        return True
            except Exception as exc:
                if not received and can_split_window(exc, first, last, depth):
                    return None
                raise
        return False

    def _overlay_summary(self):
        summary = self._overlay.summary()
        if self._companions:
            summary['companion_cameras'] = self._companions.summary()
        return summary

    def _first_preview_complete(self, value):
        if not self._companions or self._selection['mode'] != 'first_frame':
            return False
        self._first_group_ready |= bool(value.get('synchronization', {}).get('last_in_group'))
        return self._first_group_ready and set(self._overlay.pairs).issubset(self._seen)

    def _deliver(self, value, pixels):
        if self._detector is not None and 'detection' not in value:
            pixels, detection = self._detector.render(pixels)
            value = dict(value, detection=detection)
        if self._overlay is not None:
            value = dict(value, overlay_summary=self._overlay_summary())
        if not self._send(('frame', value, pixels)):
            return False
        self._seen.add(value['topic'])
        return True

    def close(self):
        self.stop.set()
        transport = self._transport
        in_flight = transport.close() if transport is not None else False
        # Do not freeze the desktop on a blocked HTTP read. The context manager
        # above closes that worker's Session when the finite request returns.
        self.thread.join(timeout=0.1)
        return self.thread.is_alive() or in_flight
