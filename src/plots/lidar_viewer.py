"""Open3D window with a 3D scene and an integrated, scrollable sensor legend.

The adapter owns native widgets only. Frame acquisition, quality counters and
transform policy remain in lidar_plots / lidar_context. Open3D is supplied by
the caller so importing this module does not initialize a native GUI.
"""
from src.core.lidar_observations import SensorObservation, topic_colors
from src.core.observability import measure
from time import perf_counter, sleep

_application_initialized = False


class LidarViewer:
    """Small window adapter; all methods must be called on the desktop thread."""

    def __init__(self, o3d, topic_counts, *, max_fps=30, clock=perf_counter):
        self.o3d = o3d
        self.colors = topic_colors(topic_counts)
        self.observations = {topic: SensorObservation(topic, count, rgb=self.colors[topic])
                             for topic, count in topic_counts.items()}
        self._labels = {}
        self._names = {}
        self._closed = False
        self._window = None
        self._clock, self._interval, self._last_flush = clock, 1/max_fps, None
        self._pending_geometry, self._pending_observations = {}, set()
        self._rendered, self._removed = set(), set()
        self._reset_bounds = False
        self._next_target = None
        self.metrics = dict(scene_updates=0, frames_coalesced=0, rendered_sensor_updates=0)

    def create_window(self):
        global _application_initialized
        gui = self.o3d.visualization.gui
        self._app = gui.Application.instance
        if not _application_initialized:
            self._app.initialize()
            _application_initialized = True
        self._window = self._app.create_window("LiDAR – Sensorübersicht", 1400, 850)
        self._window.set_on_close(self._on_close)
        em = self._window.theme.font_size
        self._scene = gui.SceneWidget()
        self._scene.scene = self.o3d.visualization.rendering.Open3DScene(self._window.renderer)
        self._scene.scene.set_background([0.07, 0.08, 0.10, 1])
        self._panel = gui.ScrollableVert(0.6 * em, gui.Margins(em, em, em, em))
        self._panel.add_child(gui.Label("Sensoren / Farblegende"))
        self._panel.add_child(gui.Label("Je Topic der zuletzt empfangene Frame.\nKeine zeitliche Synchronisierung."))
        self._target = gui.Label("Zielframe: —")
        self._panel.add_child(self._target)
        for topic, observation in self.observations.items():
            heading = gui.Label(topic)
            heading.text_color = gui.Color(*observation.color)
            self._panel.add_child(heading)
            label = gui.Label(observation.text)
            self._labels[topic] = label
            self._panel.add_child(label)
        self._window.add_child(self._scene)
        self._window.add_child(self._panel)
        self._window.set_on_layout(self._on_layout)
        # Give the renderer a usable viewport before its first event tick.
        self._on_layout(None)
        self._window.set_needs_layout()
        self._window.post_redraw()
        return True

    def _on_close(self):
        # Widgets are invalid after a native close. Cleanup must not reuse them.
        self._closed = True
        return True

    def _on_layout(self, context):
        gui = self.o3d.visualization.gui
        rect = self._window.content_rect
        # Reserve enough room for the full nanosecond timestamp at normal DPI.
        panel_width = min(33 * self._window.theme.font_size, int(rect.width * 0.5))
        self._scene.frame = gui.Rect(rect.x, rect.y, rect.width - panel_width, rect.height)
        self._panel.frame = gui.Rect(rect.get_right() - panel_width, rect.y, panel_width, rect.height)

    def update_sensor(self, reference, point_count, visible_points, target_frame):
        topic = reference["topic"]
        observation = self.observations[topic].received(reference["timestamp_ns"], point_count, visible_points)
        self.observations[topic] = observation
        if topic in self._pending_observations:
            self.metrics['frames_coalesced'] += 1
        self._pending_observations.add(topic)
        if target_frame:
            self._next_target = f"Zielframe: {target_frame}"

    def add_geometry(self, geometry, reset_bounding_box=False):
        name = f"sensor-{id(geometry)}"
        self._names[id(geometry)] = name
        self._pending_geometry[id(geometry)] = geometry
        self._reset_bounds |= reset_bounding_box

    def remove_geometry(self, geometry, reset_bounding_box=False):
        identifier = id(geometry)
        name = self._names.pop(identifier)
        self._pending_geometry.pop(identifier, None)
        if identifier in self._rendered:
            self._removed.add(name)
            self._rendered.remove(identifier)

    def update_geometry(self, geometry):
        # Legacy PointCloud has no dynamic-buffer update in Open3DScene. Replace
        # its render resource while retaining the camera and the sensor color.
        if id(geometry) not in self._names:
            raise ValueError('Geometry was not added to this viewer')
        self._pending_geometry[id(geometry)] = geometry

    def flush(self, *, force=False):
        """Upload each changed sensor at most once per redraw, keeping its latest state.

        All frames are still decoded/validated/counted by the consumer. This
        coalesces display updates only, without changing source-rate selection.
        """
        if self._closed:
            return False
        now = self._clock()
        if not force and self._last_flush is not None and now-self._last_flush < self._interval:
            return False
        if not (self._pending_geometry or self._removed or self._pending_observations):
            return False
        with measure('lidar.render_update'):
            geometry_changed = bool(self._pending_geometry or self._removed)
            for name in self._removed:
                self._scene.scene.remove_geometry(name)
            for identifier, geometry in self._pending_geometry.items():
                name = self._names[identifier]
                if identifier in self._rendered:
                    self._scene.scene.remove_geometry(name)
                material = self.o3d.visualization.rendering.MaterialRecord()
                material.shader, material.point_size = 'defaultUnlit', 3.0
                self._scene.scene.add_geometry(name, geometry, material)
                self._rendered.add(identifier)
            if self._reset_bounds and self._rendered:
                bounds = self._scene.scene.bounding_box
                self._scene.setup_camera(60, bounds, bounds.get_center())
            layout_changed = False
            for topic in self._pending_observations:
                text = self.observations[topic].text
                layout_changed |= self._labels[topic].text.count('\n') != text.count('\n')
                self._labels[topic].text = text
            if self._next_target is not None and self._target.text != self._next_target:
                self._target.text = self._next_target
            if layout_changed:
                self._window.set_needs_layout()
            if geometry_changed:
                self._scene.force_redraw()
            self._window.post_redraw()
        self.metrics['scene_updates'] += 1
        self.metrics['rendered_sensor_updates'] += len(self._pending_observations)
        self._pending_geometry.clear()
        self._pending_observations.clear()
        self._removed.clear()
        self._reset_bounds, self._last_flush = False, now
        return True

    def poll_events(self):
        if self._closed:
            return False
        self.flush()
        if not self._app.run_one_tick():
            self._closed = True
        return not self._closed

    def update_renderer(self, *, force=False):
        return self.flush(force=force)

    def run(self):
        # Keep the final legend visible even if all frames were empty. Reuse the
        # same tick loop as acquisition; never touch widgets after app shutdown.
        self.flush(force=True)
        while self.poll_events():
            sleep(.005)

    def destroy_window(self):
        if self._window is not None and not self._closed:
            self._window.close()
            self._app.run_one_tick()
