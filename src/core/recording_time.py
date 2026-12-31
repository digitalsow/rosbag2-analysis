"""Exact API recording times; never reconstruct nanoseconds through floats."""
from numbers import Integral
import re

import pandas as pd

from src.core.pipeline_result import OperationError


def recording_timestamps(frame):
    if "bag_timestamp_ns" not in frame:
        if "bag_timestamp" not in frame:
            raise OperationError("missing_columns", "GNSS requires an exact recording time or bag_timestamp")
        return pd.to_datetime(frame["bag_timestamp"], errors="coerce", utc=True)
    values = frame["bag_timestamp_ns"]
    if pd.api.types.is_integer_dtype(values.dtype):
        if ((values > 2**63 - 1) | (values <= -(2**63))).fillna(False).any():
            raise OperationError("invalid_time", "bag_timestamp_ns exceeds the datetime int64 range")
    else:
        def exact(value):
            if value is None or value is pd.NA:
                return pd.NA
            if isinstance(value, str) and re.fullmatch(r"-?[0-9]+", value, flags=re.ASCII):
                value = int(value)
            if isinstance(value, bool) or not isinstance(value, Integral) or not -(2**63) < value < 2**63:
                raise OperationError("invalid_time", "bag_timestamp_ns requires exact int64 nanoseconds, never floats")
            return int(value)
        values = pd.Series(pd.array([exact(value) for value in values], dtype="Int64"), index=frame.index)
    return pd.to_datetime(values, unit="ns", errors="coerce", utc=True)
