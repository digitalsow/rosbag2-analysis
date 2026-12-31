"""Translate editable UTC fields without rounding recording nanoseconds.

    UI:    09.09.2026 09:52:33.696711362
    YAML:  2026-09-09T09:52:33.696711362+00:00

ISO timestamps remain valid pasted input. Display formatting and duration
calculation use integer nanoseconds, never floating-point seconds.
"""
from datetime import datetime, timedelta, timezone
import re

from src.core.configuration import ConfigError, _timestamp_ns
from src.core.pipeline_result import OperationError

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _parse(value):
    text = value.strip()
    match = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})[ ]+(\d{2}:\d{2}:\d{2})(\.\d{1,9})?", text)
    if match:
        day, month, year, clock, fraction = match.groups()
        text = f"{year}-{month}-{day}T{clock}{fraction or ''}+00:00"
    return _timestamp_ns(text, "Zeitfeld")


def _date_parts(stamp):
    seconds, nanos = divmod(stamp, 1_000_000_000)
    return EPOCH + timedelta(seconds=seconds), (f".{nanos:09d}".rstrip("0") if nanos else "")


def display_utc(value):
    """Leave malformed source text visible so it can be corrected in the UI."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        date, fraction = _date_parts(_parse(text))
        return date.strftime("%d.%m.%Y %H:%M:%S") + fraction
    except (ConfigError, ValueError, OverflowError):
        return text


def config_window(start, stop, *, optional=False):
    """Validate a complete window before changing configuration or writing YAML."""
    if optional and not start.strip() and not stop.strip():
        return "", ""
    try:
        first, last = _parse(start), _parse(stop)
    except (ConfigError, ValueError, OverflowError) as exc:
        raise OperationError("invalid_config", "Start und Ende benötigen gültige UTC-Zeiten: "
                             "TT.MM.JJJJ HH:MM:SS (optional mit Nachkommastellen).") from exc
    if first > last:
        raise OperationError("invalid_config", "Das Ende des Zeitfensters liegt vor dem Start.")
    result = []
    for stamp in (first, last):
        try:
            date, fraction = _date_parts(stamp)
        except OverflowError as exc:
            raise OperationError("invalid_config", "Zeitfeld liegt außerhalb des unterstützten Datumsbereichs.") from exc
        result.append(date.strftime("%Y-%m-%dT%H:%M:%S") + fraction + "+00:00")
    return tuple(result)


def duration_text(start, stop):
    """A derived label, including explicit empty/invalid states while editing."""
    if not start.strip() and not stop.strip():
        return "—"
    try:
        elapsed = _parse(stop) - _parse(start)
    except (ConfigError, ValueError, OverflowError):
        return "Zeiten unvollständig oder ungültig"
    if elapsed < 0:
        return "Ende liegt vor Start"
    seconds, nanos = divmod(elapsed, 1_000_000_000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    fraction = f".{nanos:09d}".rstrip("0") if nanos else ""
    return f"{hours} h {minutes:02d} min {seconds:02d}{fraction} s"
