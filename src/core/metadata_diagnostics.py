"""Validate the metadata wire format and identify the offending bag in logs."""
from __future__ import annotations

import datetime
import logging
from src.core.configuration import _timestamp_ns


def validate_time_ranges(time_ranges, label: str, logger: logging.Logger) -> set:
    if not isinstance(time_ranges, dict):
        logger.error("Metadata %s: expected dict, got %s, value=%r",
                     label, type(time_ranges).__name__, repr(time_ranges)[:300])
        raise ValueError(f"Metadata {label}: expected a dictionary")
    days = set()
    invalid = []
    for bag, entry in time_ranges.items():
        try:
            if not (isinstance(entry, (list, tuple)) and len(entry) == 2
                    and all(isinstance(value, str) for value in entry)):
                raise ValueError("expected [ISO start string, ISO end string]")
            first, last = [_timestamp_ns(value, f'Metadata {label}') for value in entry]
            if first > last:
                raise ValueError('start must not be after end')
            # The full timestamp is already validated; retain its local calendar day.
            days.add(datetime.date.fromisoformat(entry[0][:10]))
        except (ValueError, TypeError) as exc:
            types = [type(value).__name__ for value in entry] if isinstance(entry, (list, tuple)) else type(entry).__name__
            logger.error("Metadata %s: invalid time range bag=%s value=%r types=%s reason=%s; "
                         "MCAP fallback may be returning nanoseconds instead of ISO strings",
                         label, bag, repr(entry)[:300], types, exc)
            invalid.append(bag)
    logger.info("Metadata %s: bags=%d valid=%d invalid=%d",
                label, len(time_ranges), len(time_ranges) - len(invalid), len(invalid))
    if invalid:
        raise ValueError(f"Metadata {label}: {len(invalid)} invalid time range(s); "
                         f"first bag={invalid[0]}. See logs for values and types; "
                         "check the backend MCAP fallback's timestamp format.")
    return days
