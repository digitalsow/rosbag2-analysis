"""Offline content checks for a specified set of ROS sensor references.

The caller supplies the previously retained digest of the evidence file.
Neither a response nor a digest delivered with it is a trusted baseline.
"""
from hashlib import sha256
import json
import re

SCHEMA = "ros-sensor-evidence/1"
FIELDS = ("directory", "split", "topic", "timestamp_ns", "timestamp_ordinal", "message_id")


def encode(value):
    """Deterministic UTF-8 for our integer/string/boolean JSON subset."""
    def check(v):
        if type(v) is dict:
            for k, item in v.items():
                if type(k) is not str:
                    raise ValueError("Non-string property")
                check(item)
        elif type(v) is list:
            for item in v:
                check(item)
        elif v is not None and type(v) not in (str, int, bool):
            raise ValueError("Unsupported evidence value")
    check(value)
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def decimal(value, lower):
    if type(value) is str and re.fullmatch(r"0|-?[1-9][0-9]{0,18}", value):
        value = int(value)
    if type(value) is not int or not lower <= value < 2**63:
        raise ValueError("Inexact or invalid reference number")
    return str(value)


def locator(ref):
    if set(ref) != set(FIELDS):
        raise ValueError("Expected the six source fields")
    row = dict(ref)
    if not all(type(row[k]) is str and row[k] for k in FIELDS[:3]):
        raise ValueError("Missing source name")
    row["timestamp_ns"] = decimal(row["timestamp_ns"], -2**63)
    row["timestamp_ordinal"] = decimal(row["timestamp_ordinal"], 0)
    if row["split"].lower().endswith(".db3"):
        row["message_id"] = decimal(row["message_id"], 1)
    elif not row["split"].lower().endswith(".mcap") or row["message_id"] is not None:
        raise ValueError("Invalid split or message ID")
    return sha256(encode(row)).hexdigest()


def entry(ref, kind, layout, payload):
    """Hash the unwrapped sensor bytes and their declared interpretation separately."""
    if type(kind) is not str or not kind or type(layout) is not dict or type(payload) is not bytes:
        raise ValueError("Invalid sensor record")
    return locator(ref), dict(payload=sha256(payload).hexdigest(),
                              layout=sha256(encode(dict(kind=kind, layout=layout))).hexdigest())


def evidence(context, entries):
    """Create a deterministic, whole-selection snapshot. Never silently collapse duplicates."""
    if set(context) != {"archive", "version", "origin"} or not all(
            type(s) is str and s.strip() for s in context.values()):
        raise ValueError("Missing archive, version or provenance")
    records = {}
    for key, values in entries:
        if key in records:
            raise ValueError("Repeated reference")
        if set(values) != {"payload", "layout"} or not all(
                re.fullmatch("[0-9a-f]{64}", s) for s in (key, *values.values())):
            raise ValueError("Malformed digest")
        records[key] = values
    if not records:
        raise ValueError("Empty selection")
    return encode(dict(schema=SCHEMA, context=context, records=records))


def compare(baseline, trusted_sha256, context, entries):
    """Return mutually explicit differences. A missing or untrusted baseline is fatal."""
    if sha256(baseline).hexdigest() != trusted_sha256:
        raise ValueError("Evidence differs from the separately retained digest")
    old = json.loads(baseline)
    current = json.loads(evidence(context, entries))
    if old["schema"] != SCHEMA or old["context"] != current["context"]:
        raise ValueError("Evidence schema, archive, version or provenance changed")
    left, right = old["records"], current["records"]
    common = left.keys() & right.keys()
    return dict(matched=sum(left[k] == right[k] for k in common),
                missing=sorted(left.keys() - right.keys()), extra=sorted(right.keys() - left.keys()),
                payload=sorted(k for k in common if left[k]["payload"] != right[k]["payload"]),
                layout=sorted(k for k in common if left[k]["layout"] != right[k]["layout"]))
