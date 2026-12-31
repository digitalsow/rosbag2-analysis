"""Small offline checks for the study's independent evidence file."""
from hashlib import sha256
import json

import pytest

from src.core.recording_evidence import compare, entry, evidence, locator

SOURCE = dict(archive="trial", version="v1", origin="inputs")
REF = dict(directory="a", split="test.mcap", topic="/lidar", timestamp_ns=1788952200018299198,
           timestamp_ordinal=0, message_id=None)
OTHER = dict(REF, timestamp_ordinal=1)
TYPE = "sensor_msgs/msg/PointCloud2"


def scan(ref, data, header="123"):
    return entry(ref, TYPE, {"header_timestamp_ns": header, "fields": [{"name": "x", "offset": 0}]}, data)


A, B = scan(REF, b"aa"), scan(OTHER, b"bb")
BASE = evidence(SOURCE, [A, B])
PIN = sha256(BASE).hexdigest()


def test_reference_encoding_never_rounds():
    assert locator(REF) == locator(dict(REF, timestamp_ns=str(REF["timestamp_ns"])))
    assert locator(REF) != locator(dict(REF, timestamp_ns=REF["timestamp_ns"] + 1))
    row = dict(REF, split="test.db3", message_id=1)
    assert locator(row) != locator(dict(row, message_id=2))
    assert locator(row) == locator(dict(row, message_id="1"))


@pytest.mark.parametrize("change", [
    {"timestamp_ns": float(REF["timestamp_ns"])}, {"timestamp_ns": "0123"}, {"message_id": 1},
    {"timestamp_ordinal": True}, {"timestamp_ordinal": -1}, {"split": "test.db3"},
    {"directory": ""}, {"topic": None}, {"timestamp_ns": 2**63}, {"extra": "value"},
])
def test_bad_keys(change):
    with pytest.raises(ValueError):
        locator(dict(REF, **change))


def test_a_selection_can_be_reordered_but_not_swapped():
    assert BASE == evidence(SOURCE, [B, A])
    assert compare(BASE, PIN, SOURCE, [B, A])["matched"] == 2
    diff = compare(BASE, PIN, SOURCE, [scan(REF, b"bb"), scan(OTHER, b"aa")])
    assert set(diff["payload"]) == {A[0], B[0]} and not diff["layout"] and not diff["matched"]


def test_same_bytes_changed_header_and_different_type():
    diff = compare(BASE, PIN, SOURCE, [scan(REF, b"aa", "124"), B])
    assert diff["layout"] == [A[0]] and not diff["payload"] and diff["matched"] == 1
    assert entry(REF, "other", {}, b"aa")[1]["layout"] != entry(REF, TYPE, {}, b"aa")[1]["layout"]


def test_keys_missing_or_changed_even_when_contents_match():
    assert compare(BASE, PIN, SOURCE, [B])["missing"] == [A[0]]
    renamed = scan(dict(REF, split="renamed.mcap"), b"aa")
    diff = compare(BASE, PIN, SOURCE, [renamed, B])
    assert diff["missing"] == [A[0]] and diff["extra"] == [renamed[0]]
    assert diff["matched"] == 1 and not diff["payload"]


@pytest.mark.parametrize("property_name", list(SOURCE))
def test_requires_pinned_context(property_name):
    with pytest.raises(ValueError, match="changed"):
        compare(BASE, PIN, dict(SOURCE, **{property_name: "other"}), [A, B])


def test_replacing_manifest_and_data_together_fails_against_old_pin():
    altered = [scan(REF, b"cc"), B]
    with pytest.raises(ValueError, match="separately"):
        compare(evidence(SOURCE, altered), PIN, SOURCE, altered)
    with pytest.raises(ValueError):
        compare(BASE, "", SOURCE, [A, B])


def test_canonical_manifest_has_no_raw_path_or_timestamp():
    assert str(REF["timestamp_ns"]).encode() not in BASE and b"test.mcap" not in BASE
    assert len(json.loads(BASE)["records"]) == 2


@pytest.mark.parametrize("items", [[], [A, A]])
def test_invalid_selection(items):
    with pytest.raises(ValueError):
        evidence(SOURCE, items)
