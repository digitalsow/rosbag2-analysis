"""Bounded camera-only companions for confirmed camera/LiDAR anchors.

Header time selects the nearest companion within 100 ms. Original references
stay intact; a separate playback timestamp groups the output atomically.
Only the current raw anchor, one completed anchor and a bounded encoded history
survive between pages. History is capped at 32 MiB and 128 frames per selected
companion in total, so a delayed publisher cannot cause whole-stream buffering.
"""
from collections import deque
from copy import deepcopy

from src.core.camera_pages import CameraPageSequence, validate_request
from src.core.camera_windows import window_request
from src.core.pipeline_result import OperationError


def identity(frame):
    return tuple(frame.get(name) for name in ('directory', 'topic', 'split', 'timestamp_ns',
                                              'timestamp_ordinal', 'message_id'))


class CameraCompanions:
    limit_ns = 100_000_000

    def __init__(self, overlay, topics, *, selection=None, page_loader=None):
        self.overlay = overlay
        self.anchor = next(iter(overlay.pairs))
        self.topics = [topic for topic in topics if topic not in overlay.pairs]
        self.latest, self.states, self.rendered = {}, {}, {}
        self.history, self.history_bytes = deque(), 0
        self.completed = deque()
        self.selection = None
        self.source = None
        self.page_loader = page_loader or (lambda client, request: client.get_camera_page(request))
        if selection is not None and selection.get('source_rate') is not None:
            self.bounds = validate_request(selection)
            self.selection = deepcopy(selection)
            self.selection.pop('source_rate', None)
            self.selection.pop('sampling_origin_utc', None)
            self.selection.pop('cursor', None)
            self.selection['mode'] = 'stream'
        self.stats = {topic: dict(frames_read=0, displayed_frames=0, missing=0,
                                  reused_frames=0, max_abs_delta_ns=0,
                                  lookup_requests=0, lookup_frames_read=0) for topic in self.topics}

    def summary(self):
        return dict(anchor_topic=self.anchor, matching_clock='header', max_delta_ms=100,
                    sampled_companion_lookup=self.selection is not None,
                    topics={topic: dict(stats) for topic, stats in self.stats.items()})

    def _choose(self, state, topic, packet):
        distance = abs(packet['stamp'] - state['stamp'])
        if distance > self.limit_ns:
            return
        previous = state['best'].get(topic)
        if previous is None or (distance, packet['stamp']) < (abs(previous['stamp'] - state['stamp']), previous['stamp']):
            state['best'][topic] = packet

    def _complete(self, value):
        key = identity(value[0])
        self.states[key]['result'] = value
        self.completed.append(key)

    def push(self, page, frame, client):
        if self.overlay.stop.is_set():
            return []
        if self.source is None:
            self.source = deepcopy(page.manifest['source'])
        topic = frame['topic']
        if topic in self.topics:
            stamp = self.overlay._stamp(frame)
            if topic in self.latest and stamp < self.latest[topic]['stamp']:
                raise OperationError('invalid_header_time', 'Companion camera header timestamps move backwards')
            packet = dict(page=page.detached(frame), frame=frame, stamp=stamp)
            self.latest[topic] = packet
            self.history.append(packet)
            self.history_bytes += len(packet['page'].data)
            while len(self.history) > 128*len(self.topics) or self.history_bytes > 32*1024*1024:
                self.history_bytes -= len(self.history.popleft()['page'].data)
            self.stats[topic]['frames_read'] += 1
            for state in self.states.values():
                self._choose(state, topic, packet)
        elif topic == self.anchor:
            previous = self.overlay.pending.get(topic)
            result = self.overlay.push(page, frame, client)
            if previous:
                if result is None:
                    self.states.pop(identity(previous[1]['reference']), None)
                else:
                    self._complete(result)
            state = dict(stamp=self.overlay._stamp(frame), best={})
            for packet in self.history:
                self._choose(state, packet['frame']['topic'], packet)
            for side, packet in self.latest.items():
                self._choose(state, side, packet)
            self.states[identity(frame['reference'])] = state
        else:
            result = self.overlay.push(page, frame, client)
            return [] if result is None else [result]
        return list(self._drain(client))

    def _lookup(self, state, topic, client):
        """Recover an unsampled companion, preserving the 100 ms header limit.

        Sampling independently per topic can discard every suitable side image.
        Use an observed side-camera recording/header offset only to locate a
        small candidate window; actual header times still decide the match.
        If publisher jitter leaves no candidate, expand once by one second.
        Keep only the best encoded frame, never a decoded candidate stream.
        """
        packets = [packet for packet in self.history if packet['frame']['topic'] == topic]
        if topic in self.latest:
            packets.append(self.latest[topic])
        hint = min(packets, key=lambda packet: (abs(packet['stamp'] - state['stamp']), packet['stamp'])) if packets else None
        offset = (int(hint['frame']['reference']['timestamp_ns']) - hint['stamp'] if hint
                  else int(state['result'][0]['timestamp_ns']) - state['stamp'])
        center = state['stamp'] + offset
        for padding in (0, 1_000_000_000):
            if self.overlay.stop.is_set():
                return
            first = max(self.bounds[0], center - self.limit_ns - padding)
            last = min(self.bounds[1], center + self.limit_ns + padding)
            if first > last:
                continue
            request = window_request(self.selection, first, last, [topic])
            sequence = CameraPageSequence()
            while not self.overlay.stop.is_set():
                self.stats[topic]['lookup_requests'] += 1
                page = self.page_loader(client, request)
                if self.overlay.stop.is_set():
                    return
                if page.manifest['source'] != self.source:
                    raise OperationError('camera_source_changed', 'Companion lookup camera source changed')
                sequence.commit(page, sequence.check(page))
                for frame in page.frames:
                    if self.overlay.stop.is_set():
                        return
                    self.stats[topic]['lookup_frames_read'] += 1
                    stamp = self.overlay._stamp(frame)
                    previous = state['best'].get(topic)
                    candidate = (abs(stamp - state['stamp']), stamp)
                    if candidate[0] <= self.limit_ns and (previous is None or candidate <
                            (abs(previous['stamp'] - state['stamp']), previous['stamp'])):
                        self._choose(state, topic, dict(page=page.detached(frame), frame=frame, stamp=stamp))
                if page.manifest['complete']:
                    break
                request = dict(request, cursor=page.manifest['next_cursor'])
            if topic in state['best']:
                return

    def _drain(self, client, *, force=False):
        while self.completed and not self.overlay.stop.is_set():
            state = self.states[self.completed[0]]
            ready = all(topic in self.latest and self.latest[topic]['stamp'] >= state['stamp'] for topic in self.topics)
            if not (force or ready or len(self.completed) > 1):
                return
            key = self.completed.popleft()
            if self.selection is not None:
                for topic in self.topics:
                    self._lookup(state, topic, client)
            if self.overlay.stop.is_set():
                return
            value, pixels = state['result']
            anchor_reference = {name: value[name] for name in ('directory', 'topic', 'split', 'timestamp_ns', 'timestamp_ordinal', 'message_id') if name in value}
            group_id = '|'.join(map(str, key))
            missing = [topic for topic in self.topics if topic not in state['best']]
            common = dict(group_id=group_id, playback_timestamp_ns=value['timestamp_ns'],
                          anchor_reference=anchor_reference, anchor_header_timestamp_ns=state['stamp'],
                          max_delta_ns=self.limit_ns, missing_topics=missing)
            output = [(dict(value, synchronization=dict(common, role='anchor')), pixels)]
            for topic in self.topics:
                packet = state['best'].get(topic)
                stats = self.stats[topic]
                if packet is None:
                    stats['missing'] += 1
                    continue
                cached = self.rendered.get(topic)
                if cached is None or identity(cached[0]['frame']['reference']) != identity(packet['frame']['reference']):
                    image = packet['page'].decode(packet['frame'])
                    detection = None
                    if self.overlay.detector is not None:
                        image, detection = self.overlay.detector.render(image)
                    # Keep only one decoded image per companion, never decoded
                    # images for the entire encoded history.
                    self.rendered[topic] = (packet, (image, detection))
                else:
                    stats['reused_frames'] += 1
                image, detection = self.rendered[topic][1]
                delta = packet['stamp'] - state['stamp']
                stats['displayed_frames'] += 1
                stats['max_abs_delta_ns'] = max(stats['max_abs_delta_ns'], abs(delta))
                ref = dict(packet['frame']['reference'],
                    synchronization=dict(common, role='companion', camera_header_timestamp_ns=packet['stamp'], delta_ns=delta),
                    overlay=dict(matched=False, annotation=f'Zeitlich zu {self.anchor}: Δt Header {delta/1_000_000:+.6f} ms; ohne LiDAR-Mapping'))
                if detection is not None:
                    ref['detection'] = detection
                output.append((ref, image))
            output[-1][0]['synchronization']['last_in_group'] = True
            del self.states[key]
            yield from output

    def flush(self, client, exclude=()):
        for result in self.overlay.flush(client, exclude):
            if result[0]['topic'] == self.anchor:
                self._complete(result)
            else:
                yield result
        yield from self._drain(client, force=True)
        self.states.clear()
        self.latest.clear()
        self.rendered.clear()
        self.history.clear()
        self.history_bytes = 0
