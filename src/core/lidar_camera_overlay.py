"""Streaming, one-to-one camera/LiDAR matching on exact ROS header time.

A camera candidate is finalized only when its next camera frame is known. Its
closest LiDAR must also prefer this camera over its neighbours (mutual nearest,
earlier frame wins ties). Nonmatching images stay original unless matches-only
filtering is selected; LiDAR matches are never reused. One lazy frame per paired
camera survives page/time-window boundaries; a whole stream is never decoded.
"""
from bisect import bisect_left
from numbers import Integral

from src.core.pointcloud_batches import key

from src.core.api_formats import pointcloud_reference
from src.core.lidar_observations import recording_time
from src.core.pipeline_result import OperationError
from src.core.lidar_camera_projection import load_profiles, LidarCameraProjection


class CameraLidarOverlay:
    def __init__(self, index, selection, max_delta_ms, stop, detector=None, *, matches_only=False):
        if index is None:
            raise OperationError('missing_data', 'Camera overlay needs the acquired LiDAR index')
        self.profiles = {camera: profile for camera, profile in load_profiles().items() if camera in selection['topics']}
        self.projections = {camera: LidarCameraProjection(profile) for camera, profile in self.profiles.items()}
        self.pairs = {camera: profile['pairs'][camera] for camera, profile in self.profiles.items()}
        self.limit = max_delta_ms * 1_000_000
        self.stop = stop
        self.detector = detector
        self.matches_only = matches_only
        self.original_frames = 0
        self.pending, self.before, self.last_used = {}, {}, {}
        self._plan = []
        self._batch = None
        self._source_signature = None
        self.rows = {topic: [] for topic in self.pairs.values()}
        self.header_times = {}
        # itertuples preserves nullable integer identities; iterrows can turn
        # nanoseconds/SQLite IDs into floats when constructing mixed rows.
        for values in index.itertuples(index=False, name=None):
            raw = dict(zip(index.columns, values))
            row = pointcloud_reference(raw)
            if row['directory'] != selection['bag_directory']:
                raise OperationError('missing_identity', 'Overlay LiDAR index belongs to another bag')
            if row['topic'] in self.rows:
                stamp = raw.get('header_timestamp_ns')
                if isinstance(stamp, bool) or not isinstance(stamp, Integral) or stamp <= 0:
                    raise OperationError('missing_header_time', 'Camera/LiDAR matching requires exact LiDAR header_timestamp_ns; update the API and refresh the index')
                self.header_times[key(row)] = int(stamp)
                self.rows[row['topic']].append(row)
        for rows in self.rows.values():
            rows.sort(key=lambda r: (self.header_times[key(r)], r['timestamp_ns'], r['split'], r['timestamp_ordinal'], r.get('message_id', -1)))
        self.times = {topic: [self.header_times[key(r)] for r in rows] for topic, rows in self.rows.items()}
        inventory = set(index.attrs.get('selected_point_topics', []))
        inventory.update(index['topic'].tolist() if 'topic' in index else [])
        inventory.update(p['topic'] for p in index.attrs.get('sensor_configuration', {}).get('pointcloud_topics', [])
                         if 'lidar' in p.get('topic', '').lower())
        self.inventory = inventory
        self.unmapped = sorted(inventory - set(self.pairs.values()))
        self.stats = {camera: dict(calibration=self.profiles[camera]['calibration'],lidar_topic=lidar, matched=0, dropped=0, empty_clouds=0,
                                  max_abs_delta_ns=0, last_delta_ns=None)
                      for camera, lidar in self.pairs.items()}

    def summary(self):
        return dict(calibration=', '.join(dict.fromkeys(p['calibration'] for p in self.profiles.values())),
                    matching_clock='header', max_delta_ms=self.limit // 1_000_000,
                    matches_only=self.matches_only, original_frames=self.original_frames,
                    pairs={camera: dict(value) for camera, value in self.stats.items()},
                    unassigned_lidars=self.unmapped,
                    unmatched_lidars=sorted(set(self.unmapped) | {
                        value['lidar_topic'] for value in self.stats.values()
                        if not value['matched'] and value['lidar_topic'] in self.inventory}))

    def prepare_page(self, page, client):
        """Plan nearest candidates without retaining extra pixels or all clouds."""
        candidates = [frame for _, frame in self.pending.values()] + list(page.frames)
        self._plan = []
        seen = set()
        for frame in candidates:
            lidar = self.pairs.get(frame["topic"])
            if lidar is None or not self.times[lidar]:
                continue
            times = self.times[lidar]
            stamp = self._stamp(frame)
            position = bisect_left(times, stamp)
            choices = [n for n in (position - 1, position) if 0 <= n < len(times)]
            best = min(choices, key=lambda n: (abs(times[n] - stamp), times[n], n))
            best = bisect_left(times, times[best])
            if abs(times[best] - stamp) <= self.limit:
                ref = self.rows[lidar][best]
                if key(ref) not in seen:
                    seen.add(key(ref))
                    self._plan.append(ref)

    def _cloud(self, client, reference):
        if self._batch is None or not self._batch.contains(reference):
            position = next((n for n, ref in enumerate(self._plan) if key(ref) == key(reference)), None)
            group = [reference] if position is None else self._plan[position:position + 8]
            while True:
                try:
                    batch = client.get_pointcloud_batch(group, max_bytes=33554432,
                                                        source_signature=self._source_signature)
                    break
                except Exception as exc:
                    if getattr(exc, "code", None) != "pointcloud_batch_too_large" or len(group) == 1:
                        raise
                    group = group[:max(1, len(group) // 2)]
            if self._source_signature is not None and batch.source_signature != self._source_signature:
                raise OperationError("pointcloud_source_changed", "Overlay pointcloud source changed")
            self._source_signature = batch.source_signature
            self._batch = batch
        return self._batch.decode(reference)

    def push(self, page, frame, client):
        topic = frame['topic']
        if topic not in self.pairs:
            return self._original(page, frame, 'Kein LiDAR zugeordnet; Originalbild')
        previous = self.pending.get(topic)
        stamp = self._stamp(frame)
        if previous and stamp < self._stamp(previous[1]):
            raise OperationError('invalid_header_time', 'Camera header timestamps move backwards; streaming matching cannot reorder the recording')
        result = self._finish(topic, previous, stamp, client) if previous else None
        if previous:
            self.before[topic] = self._stamp(previous[1])
        self.pending[topic] = (page.detached(frame), frame)
        return result

    @staticmethod
    def _stamp(frame):
        value = frame.get('metadata', {}).get('header_timestamp_ns')
        if isinstance(value, bool) or not isinstance(value, Integral) or value <= 0:
            raise OperationError('missing_header_time', 'Camera/LiDAR matching requires an exact positive camera header timestamp')
        return int(value)

    def _original(self, page, frame, annotation):
        if self.matches_only:
            return None
        self.original_frames += 1
        return dict(frame['reference'], overlay=dict(matched=False, annotation=annotation)), page.decode(frame)

    def flush(self, client, exclude=()):
        """Only at the end of the whole selection, never at a page/window edge."""
        for topic in list(self.pending):
            if topic in exclude:
                self.pending.pop(topic)
                continue
            if self.stop.is_set():
                return
            result = self._finish(topic, self.pending.pop(topic), None, client)
            if result is not None:
                yield result

    def _finish(self, topic, candidate, next_stamp, client):
        page, frame = candidate
        stamp = self._stamp(frame)
        lidar = self.pairs[topic]
        times = self.times[lidar]
        position = bisect_left(times, stamp)
        choices = [i for i in (position-1, position) if 0 <= i < len(times)]
        best = min(choices, key=lambda i: (abs(times[i]-stamp), times[i], i)) if choices else None
        # Pick the first physical frame among equal LiDAR timestamps.
        if best is not None:
            best = bisect_left(times, times[best])
        delta = times[best]-stamp if best is not None else None
        before = self.before.get(topic)
        matched = (best is not None and abs(delta) <= self.limit
                   and best > self.last_used.get(topic, -1)
                   and (before is None or abs(times[best]-before) > abs(delta))
                   and (next_stamp is None or abs(times[best]-next_stamp) >= abs(delta)))
        stats = self.stats[topic]
        if not matched:
            stats['dropped'] += 1
            return self._original(page, frame, 'Kein zeitliches LiDAR-Match; Originalbild')
        if self.stop.is_set():
            return None
        reference = self.rows[lidar][best]
        xyz, _meta = self._cloud(client, reference)
        if self.stop.is_set():
            return None
        original = page.decode(frame)
        detection = None
        if self.detector is not None:
            original, detection = self.detector.render(original, annotate=False)
        pixels, counts = self.projections[topic].render(original, xyz)
        if detection is not None:
            from src.core.camera_detection import draw_detections
            pixels = draw_detections(pixels, detection['detections'])
        self.last_used[topic] = best
        stats['matched'] += 1
        stats['empty_clouds'] += int(counts['empty'])
        stats['max_abs_delta_ns'] = max(stats['max_abs_delta_ns'], abs(delta))
        stats['last_delta_ns'] = delta
        points = '0 (leer)' if counts['empty'] else str(counts['input_points'])
        annotation = (f"{self.profiles[topic]['calibration']}: {lidar} → {topic}\nLiDAR UTC: {recording_time(reference['timestamp_ns'])}\n"
                      f"Δt Header (LiDAR − Bild): {delta / 1_000_000:+.6f} ms\n"
                      f"Punkte: {points}; im Bild: {counts['projected_points']}")
        return (dict(frame['reference'], **({'detection': detection} if detection is not None else {}),
                     overlay=dict(matched=True, calibration=self.profiles[topic]['calibration'],lidar_reference=dict(reference), delta_ns=delta,
                     matching_clock='header', camera_header_timestamp_ns=stamp,
                     lidar_header_timestamp_ns=self.header_times[key(reference)],
                     annotation=annotation, **counts)), pixels)
