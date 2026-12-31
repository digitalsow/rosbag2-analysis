"""Small offline regression cases. No vessel data or running service required."""
import json
from zipfile import ZipFile

import numpy as np
import pytest

from scripts.check_boris_pairing import nearest_pair
from scripts.check_boris_selection import selected_file, token
from scripts.check_boris_retrieval import check_payloads, export_images, sampled, single
from scripts.fetch_boris_retrieval import capture
from src.core.boris_retrieval import CAMERAS, LIDARS, identity, reference

T = 1_788_952_200_000_000_001


def ref(time=T, topic=CAMERAS[0], split="a.mcap"):
    return dict(directory="test", split=split, topic=topic, timestamp_ns=time,
                timestamp_ordinal=0, message_id=None)


def test_exact_keys_and_separate_splits():
    assert identity(ref(str(T))) == identity(ref())
    assert identity(ref()) != identity(ref(T + 1))
    assert identity(ref()) != identity(ref(split="b.mcap"))
    assert reference(identity(ref())) == ref()
    for bad in (float(T), True, None, "1.788e18"):
        with pytest.raises(ValueError):
            identity(ref(bad))


def test_keep_first_in_each_occupied_bin_per_topic():
    keys = [identity(ref(T)), identity(ref(T + 1)), identity(ref(T + 2, CAMERAS[1])),
            identity(ref(T + 500_000_000)), identity(ref(T + 2_000_000_000))]
    assert sampled(keys, T) == [keys[i] for i in (0, 2, 3, 4)]


def test_equal_length_swap_detected():
    a, b = identity(ref()), identity(ref(T + 1))
    with pytest.raises(ValueError, match="Payload mismatch"):
        check_payloads({a: b"aa", b: b"bb"}, {a: b"bb", b: b"aa"})


def test_time_field_can_change_nearest_scan_with_fixed_candidates():
    image = identity(ref())
    left, right = [identity(ref(T + dt, LIDARS[0])) for dt in (-2, 8)]
    stamps = {image: T, left: T - 8, right: T + 2}
    assert nearest_pair(image, [right, left], stamps) == (left, right)


@pytest.mark.parametrize("offsets", [(-4, 4), (0, 3), (-9, -5), (1, 2)])
def test_exclude_tie_and_unbracketed_image_on_either_axis(offsets):
    image = identity(ref())
    for rec, head in [(offsets, (-2, 3)), ((-2, 3), offsets)]:
        scans = [identity(ref(T + dt, LIDARS[0])) for dt in rec]
        stamps = {image: T, scans[0]: T + head[0], scans[1]: T + head[1]}
        assert nearest_pair(image, scans, stamps) is None


def test_export_matches_by_reference_not_filename_order(tmp_path):
    a, b = ref(), ref(T + 1)
    expected = {identity(a): b"aa", identity(b): b"bb"}
    path = tmp_path / "response.zip"
    for repeated in (False, True):
        with ZipFile(path, "w") as z:
            z.writestr("a", b"aa")
            z.writestr("b", b"bb")
            rows = [dict(b, file="b"), dict(b if repeated else a, file="a")]
            z.writestr("export_report.json", json.dumps(dict(complete=True, requested=2,
                                                              unique_references=2, images=rows)))
        if repeated:
            with pytest.raises(ValueError, match="Duplicate"):
                export_images(path, CAMERAS[0], expected)
        else:
            export_images(path, CAMERAS[0], expected)


def test_wrong_single_message_fails_despite_same_bytes(tmp_path):
    path = tmp_path / "frame.npz"
    meta = dict(reference=ref(T + 1), topic=CAMERAS[0], recording_timestamp_ns=T + 1, search_diff_ms=0)
    np.savez(path, data=np.array([1], dtype=np.uint8), meta=json.dumps(meta))
    with pytest.raises(ValueError, match="reference"):
        single(path, identity(ref()), bytes([1]))


def test_invalid_url_rejected_before_collection(tmp_path):
    with pytest.raises(ValueError, match="base URL"):
        capture("file:///data", tmp_path, tmp_path, tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_browser_reference_includes_split_topic_and_exact_time():
    keys = [identity(r) for r in (ref(), ref(T + 1), ref(split="b.mcap"), ref(topic=CAMERAS[1]))]
    assert len(set(map(token, keys))) == 4
    assert token(identity(ref(str(T)))) == token(keys[0])


def test_browser_rejects_mismatched_download(tmp_path):
    p = tmp_path / "page.zip"
    with ZipFile(p, "w") as page:
        page.writestr("photo.jpg", b"unexpected")
    with pytest.raises(ValueError, match="Payload differs"):
        selected_file(p, {"file": "photo.jpg"}, "0" * 64)
