"""Maintain camera panel state on the UI thread, independently of HTTP reads."""
from math import ceil, sqrt
from textwrap import fill
from time import perf_counter

from src.core.lidar_observations import recording_time
from src.core.observability import measure, observe


class CameraPanels:
    """Keep only the latest image per topic and one incomplete synchronized group."""

    def __init__(self, plotting, topics, options):
        self.quality = {
            "mode": options["mode"], "frames_displayed": 0, "frames_received": 0,
            "frames_skipped_for_display": 0, "frames_by_topic": dict.fromkeys(topics, 0),
            "topics_without_frames": [], "pages_read": 0, "windows_read": 0,
            "window_splits": 0, "closed_by_user": False,
        }
        self.panels = {}
        self.artists = {}
        self.annotations = {}
        self.ready = {}
        self.group = {}
        self.closed = False
        self.finished = False
        self.draw_requested = None

        columns = ceil(sqrt(len(topics)))
        rows = ceil(len(topics) / columns)
        self.figure, axes = plotting.subplots(rows, columns, squeeze=False, figsize=(6 * columns, 4 * rows))
        title = "Kamera – erster Frame" if options["mode"] == "first_frame" else "Kamera – Stream"
        self.figure.canvas.manager.set_window_title(title)
        self.figure.canvas.mpl_connect("close_event", self._on_close)
        self.figure.canvas.mpl_connect("draw_event", self._on_draw)
        for position, axis in enumerate(axes.flat):
            axis.set_axis_off()
            if position < len(topics):
                topic = topics[position]
                self.panels[topic] = axis
                axis.set_title(topic + "\nWarte auf erstes Bild …")
        self.overlay_footer = None
        if options["lidar_overlay"]:
            self.overlay_footer = self.figure.text(.02, .02, 'LiDAR-Zuordnung wird vorbereitet …', fontsize=8, va='bottom')
            self.figure.suptitle('Kamera/LiDAR: E14 Heck · R03 rechts')
            self.figure.tight_layout(rect=(0, .24, 1, .92))
        else:
            self.figure.tight_layout()

    def _on_close(self, event):
        self.closed = True

    def _on_draw(self, event):
        if self.draw_requested is not None:
            observe("camera.draw_latency", perf_counter() - self.draw_requested)
            self.draw_requested = None

    def _update_overlay(self, summary):
        self.quality['lidar_overlay'] = summary
        lines = ['E14 Heckkamera/Heck-LiDAR · R03 rechte Kamera/Front-LiDAR; eigene Headerzeit-Matches je Paar.']
        if summary.get('companion_cameras'):
            lines.append('Weitere Kameras: nächstes Bild innerhalb ±100 ms; keine LiDAR-Projektion.')
        lines.extend(f"{pair['lidar_topic']} → {camera}: {pair['matched']} Paare, {pair['dropped']} Zwischenframes verworfen"
                     for camera, pair in summary['pairs'].items())
        lines.append('LiDARs ohne gezeigtes Paar: ' + (', '.join(summary['unmatched_lidars']) or 'keine'))
        lines.append(f"Gegenseitig nächster Frame, maximal ±{summary['max_delta_ms']} ms. Δt = LiDAR − Bild.")
        width = max(60, int(self.figure.get_figwidth() * 13))
        self.overlay_footer.set_text('\n'.join(fill(line, width=width) for line in lines))

    def _display(self, value, pixels):
        topic = value["topic"]
        if topic in self.artists:
            self.artists[topic].set_data(pixels)
            # Image resolution may change within a recording.
            self.artists[topic].set_extent((-0.5, pixels.shape[1]-0.5, pixels.shape[0]-0.5, -0.5))
            self.panels[topic].set_xlim(-0.5, pixels.shape[1]-0.5)
            self.panels[topic].set_ylim(pixels.shape[0]-0.5, -0.5)
        else:
            self.artists[topic] = self.panels[topic].imshow(pixels, cmap="gray", vmin=0, vmax=255)
        self.panels[topic].set_title(topic + "\n" + recording_time(value["timestamp_ns"]))
        if 'overlay' in value:
            self._update_overlay(value['overlay_summary'])
            label = value['overlay']['annotation']
            if topic not in self.annotations:
                self.annotations[topic] = self.panels[topic].text(.01, .99, label, transform=self.panels[topic].transAxes,
                    va='top', ha='left', fontsize=8, color='white',
                    bbox=dict(facecolor='black', alpha=.75, edgecolor='none'))
            else:
                self.annotations[topic].set_text(label)
            self.quality.setdefault('last_overlay_by_topic', {})[topic] = value['overlay']
        self.quality["frames_by_topic"][topic] += 1
        self.quality["frames_displayed"] += 1

    def _queue(self, value, pixels):
        self.quality["frames_received"] += 1
        topic = value["topic"]
        sync = value.get("synchronization")
        if not sync:
            self.quality["frames_skipped_for_display"] += int(topic in self.ready)
            self.ready[topic] = (value, pixels)
            return

        # Publish a synchronized group atomically even if a redraw falls between frames.
        self.group[topic] = (value, pixels)
        if sync.get("last_in_group"):
            for name, item in self.group.items():
                self.quality["frames_skipped_for_display"] += int(name in self.ready)
                self.ready[name] = item
            for name in sync["missing_topics"]:
                self.ready[name] = (None, None)
            self.group.clear()

    def accept(self, kind, value, pixels):
        """Apply one worker event without waiting for the next page."""
        if kind == "error":
            raise value
        if kind == "overlay":
            self._update_overlay(value)
            for camera in value["pairs"]:
                self.panels[camera].set_title(camera + "\nWarte auf zeitlich passendes LiDAR-Paar …")
        elif kind == "page":
            self.quality["pages_read"] += 1
            for field in ("source_signature", "windows_read", "window_splits"):
                self.quality[field] = value[field]
            for topic in value["window_topics_without_frames"]:
                if not self.quality["frames_by_topic"][topic]:
                    self.panels[topic].set_title(topic + "\nKeine Frames in diesem Teilfenster – suche weiter …")
        elif kind == "done":
            self.finished = True
            self.quality.update(value)
            if self.overlay_footer is not None:
                self._update_overlay(value["lidar_overlay"])
            for topic in self.quality["topics_without_frames"]:
                self.panels[topic].set_title(topic + "\nKeine Frames im gewählten Zeitfenster")
            self.figure.suptitle("Wiedergabe beendet – letzte Frames je Topic")
        else:
            self._queue(value, pixels)

    def redraw(self):
        """Clear unmatched companions so a stale image cannot suggest a match."""
        for topic, (value, pixels) in self.ready.items():
            if value is None:
                for elements in (self.artists, self.annotations):
                    if topic in elements:
                        elements.pop(topic).remove()
                self.panels[topic].set_title(topic + '\nKein zeitlich zugeordnetes Bild (±100 ms)')
            else:
                with measure("camera.artist_update", topic=topic):
                    self._display(value, pixels)
        self.ready.clear()
        if self.draw_requested is None:
            self.draw_requested = perf_counter()
        self.figure.canvas.draw_idle()
