"""Display values shared by LiDAR diagnostics and the desktop viewer.

No GUI or ROS imports: timestamps retain their integer nanoseconds. Sensor
colors use a shared categorical palette instead of independent random hues.
"""
from colorsys import hsv_to_rgb
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
from numbers import Integral

from src.core.pipeline_result import OperationError

# Bright categorical colors on the dark scene/background. The five established
# sensor names have reserved colors, so switching bags or hiding a sensor does
# not change their identity. Additional sensors are allocated unused colors.
SENSOR_PALETTE = tuple(tuple(channel / 255 for channel in rgb) for rgb in (
    (255, 48, 48),    # red: aft
    (64, 140, 255),   # blue: front (light enough for legend text)
    (48, 240, 64),    # green: left
    (255, 232, 0),    # yellow: long-range left
    (255, 48, 240),   # magenta: right
    (0, 235, 255),   # cyan
    (255, 144, 0),   # orange
    (176, 112, 255),  # violet
    (245, 245, 245),  # white
))
SENSOR_COLOR_SLOTS = {name: index for index, name in enumerate((
    "lidar_aft", "lidar_front", "lidar_left", "lidar_long_range_left", "lidar_right"))}


def recording_time(timestamp_ns):
    """Format recording time in UTC without a float/microsecond round trip."""
    if isinstance(timestamp_ns, bool) or not isinstance(timestamp_ns, Integral):
        raise OperationError("invalid_response", "Recording timestamp must contain exact integer nanoseconds")
    seconds, nanoseconds = divmod(int(timestamp_ns), 1_000_000_000)
    try:
        date = datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError) as exc:
        raise OperationError("invalid_response", "Recording timestamp is outside the supported UTC date range") from exc
    return f"{date}.{nanoseconds:09d}Z"


def _sensor_slot(topic):
    """Recognize a sensor's parent segment while retaining optional namespaces."""
    segments = topic.rstrip("/").split("/")
    return SENSOR_COLOR_SLOTS.get(segments[-2]) if len(segments) >= 2 else None


def topic_color(topic):
    """Preferred color; use topic_colors for a collision-free viewer selection."""
    slot = _sensor_slot(topic)
    if slot is not None:
        return SENSOR_PALETTE[slot]
    # SHA256 (rather than randomized Python hash) keeps unknown names stable.
    digest = sha256(topic.encode("utf-8")).digest()
    return SENSOR_PALETTE[int.from_bytes(digest[:4], "big") % len(SENSOR_PALETTE)]


def topic_colors(topics):
    """Allocate strong, distinct colors once for the complete sensor selection.

    Reserve familiar sensor colors first. For other names, choose the unused
    palette color furthest from the colors already in use (or seed the palette
    with their preferred color when none are assigned). Sorting makes allocation
    independent of frame arrival and selection order. Additional unfamiliar topics can change those
    fallback assignments; the five reserved sensor identities remain stable.
    """
    ordered = sorted(set(topics))
    colors, used = {}, set()
    known = [topic for topic in ordered if _sensor_slot(topic) is not None]
    for topic in known + [topic for topic in ordered if topic not in known]:
        preferred = topic_color(topic)
        if preferred not in used and (topic in known or not used):
            color = preferred
        else:
            candidates = [color for color in SENSOR_PALETTE if color not in used]
            if not candidates:
                # Beyond the small categorical palette, spread saturated hues
                # as far apart as possible instead of cycling identical colors.
                sample_count = max(360, 4 * len(used))
                candidates = [hsv_to_rgb(i / sample_count, 0.85, 1.0) for i in range(sample_count)
                              if hsv_to_rgb(i / sample_count, 0.85, 1.0) not in used]
            color = max(candidates, key=lambda candidate: min(
                sum((a-b)**2 for a, b in zip(candidate, previous)) for previous in used))
        colors[topic] = color
        used.add(color)
    return colors


@dataclass(frozen=True)
class SensorObservation:
    """Latest received frame for one topic, distinct from absent index entries."""

    topic: str
    index_frames: int
    timestamp_ns: int | None = None
    point_count: int | None = None
    visible_points: int | None = None
    rgb: tuple | None = None

    def received(self, timestamp_ns, point_count, visible_points):
        return replace(self, timestamp_ns=int(timestamp_ns), point_count=point_count,
                       visible_points=visible_points)

    @property
    def color(self):
        return self.rgb if self.rgb is not None else topic_color(self.topic)

    @property
    def text(self):
        if self.timestamp_ns is None:
            state = "noch kein Frame" if self.index_frames else "keine Indexeinträge im Zeitfenster"
            return f"Aufnahmezeit (UTC): —\nPunkte: unbekannt ({state})"
        points = "0 (leer)" if self.point_count == 0 else str(self.point_count)
        if self.visible_points != self.point_count:
            points += f" ({self.visible_points} endliche XYZ sichtbar)"
        return f"Aufnahmezeit (UTC):\n{recording_time(self.timestamp_ns)}\nPunkte: {points}"
