"""Exact, bounded camera selections; independent of HTTP and desktop state."""
from src.core.camera_pages import validate_request
from src.core.lidar_observations import recording_time


def recording_windows(selection, window_seconds):
    """Yield inclusive intervals lazily, with no overlap or nanosecond gaps."""
    first, last = validate_request(selection)
    width = window_seconds * 1_000_000_000
    while first <= last:
        end = min(first + width - 1, last)
        yield first, end
        first = end + 1


def window_request(selection, first, last, topics):
    """A new interval is a new selection, never a continuation of the old one."""
    request = dict(selection, topics=list(topics),
                   start_utc=recording_time(first).replace(" ", "T"),
                   end_utc=recording_time(last).replace(" ", "T"))
    request.pop("cursor", None)
    return request


def can_split_window(error, first, last, depth):
    """Recognize only the API's overlapping-chunk limit, with finite depth.

    camera_source_limit also covers static split/schema limits. Narrowing time
    cannot fix those. If this diagnostic changes, propagate it conservatively.
    """
    return (depth < 8 and first < last
            and getattr(error, "status_code", None) == 413
            and getattr(error, "code", None) == "camera_source_limit"
            and "Window covers more than" in str(error) and "MCAP chunks" in str(error))
