"""Boris acquisitions and its headless route must work without any add-on."""
import builtins
import json
from types import SimpleNamespace as NS
from unittest.mock import patch

import pandas as pd
import pytest

from src.core.rosbag_backend_client import RosbagBackendClient
from test_rosbag_backend_client import response, zip_bytes


BAG = "/recordings/boris"
POST_BAG = "/recordings/processed"
START = "2026-09-09T09:52:33.000000001Z"
STOP = "2026-09-09T09:53:33.000000001Z"


@pytest.fixture
def without_addons(monkeypatch):
    original = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "addons" or name.startswith("addons."):
            raise ModuleNotFoundError("Add-ons are excluded from this test", name="addons")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", blocked)


@pytest.fixture
def recorded():
    stamps = pd.date_range(START, periods=20, freq="s")
    gps = pd.DataFrame({"bag_timestamp_ns": stamps.as_unit("ns").asi8,
                        "latitude": [52 + i * .00001 for i in range(20)],
                        "longitude": [13.] * 20, "altitude": [30.] * 20,
                        "status.status": [0] * 20})
    table = pd.DataFrame({"bag_timestamp_ns": [stamps.as_unit("ns").asi8[0]], "value": [17.]})
    raw = NS(gnss_heck=NS(nav_sat_fix=gps, pose=table.copy(), imu=table.copy()),
             gnss_bug=NS(nav_sat_fix=gps.copy()), antrieb=NS(istwerte=table.copy()),
             hd52_3d=NS(data=table.copy()), kiss=NS(odometry=table.copy()),
             gps=NS(filtered_heck=gps.copy()))
    original = [
        ("/gnss_heck/nav_sat_fix", "sensor_msgs/msg/NavSatFix"),
        ("/gnss_bug/nav_sat_fix", "sensor_msgs/msg/NavSatFix"),
        ("/gnss_heck/pose", "geometry_msgs/msg/PoseStamped"),
        ("/gnss_heck/imu", "sensor_msgs/msg/Imu"),
        ("/antrieb/istwerte", "imp_bridge/msg/MotorFeedback"),
        ("/hd52_3d/data", "anemometer_msg/msg/Anemometer"),
    ]
    processed = [("/kiss/odometry", "nav_msgs/msg/Odometry"),
                 ("/gps/filtered_heck", "sensor_msgs/msg/NavSatFix")]

    def inventory(items):
        return [dict(name=name, type=kind, count=20) for name, kind in items]

    return raw, inventory(original), inventory(processed)


def config(tmp_path):
    return dict(recording_profile="boris_kluge", backend={"base_url": "http://offline.invalid"},
                paths={"rosbag_dir": BAG, "post_process_rosbag_dir": POST_BAG,
                       "cache_dir": str(tmp_path / "cache")},
                gnss={"mode": "full", "sample_every": 1})


@pytest.mark.parametrize("method, topic, namespace, post", [
    ("get_pose_gnss_imu_data", "/gnss_heck/nav_sat_fix", ("gnss_heck", "nav_sat_fix"), False),
    ("get_motors_data", "/antrieb/istwerte", ("antrieb", "istwerte"), False),
    ("get_anemometer_data", "/hd52_3d/data", ("hd52_3d", "data"), False),
    ("get_post_process_odom_data", "/kiss/odometry", ("kiss", "odometry"), True),
])
def test_standard_boris_groups_do_not_import_addons(tmp_path, recorded, without_addons,
                                                 method, topic, namespace, post):
    raw, inventory, post_inventory = recorded
    cfg = config(tmp_path)
    source = getattr(getattr(raw, namespace[0]), namespace[1])
    before = source.copy(deep=True)
    with RosbagBackendClient(cfg) as client:
        client.configure_recording_profile(cfg, inventory, post_inventory)
        with patch.object(client, "_get_topic_tables", return_value=raw) as fetch:
            result = getattr(client, method)(START, STOP)
        params = fetch.call_args.kwargs["params"]
        assert params["bag_directory"] == (POST_BAG if post else BAG)
        assert topic in params["topics"].split(",")
        assert params.get("post_processed") == ("True" if post else None)
        frame = getattr(getattr(result, namespace[0]), namespace[1])
        assert frame["bag_timestamp_ns"].iloc[0] == before["bag_timestamp_ns"].iloc[0]
        assert len(frame) == len(before)
        if method == "get_pose_gnss_imu_data":
            assert len(result.gnss_bug.nav_sat_fix) == len(raw.gnss_bug.nav_sat_fix)
            assert result.gnss_heck.pose.value.iloc[0] == 17
            assert result.gnss_heck.imu.value.iloc[0] == 17
    # Timestamp normalisation may add columns; recorded values remain intact.
    pd.testing.assert_frame_equal(source[before.columns], before)


def test_reduced_boris_positions_keep_exact_time_and_thinning_without_addons(tmp_path, recorded, without_addons):
    raw, inventory, _ = recorded
    cfg = config(tmp_path)
    cfg["gnss"] = {"mode": "positions", "sample_every": 5}
    with RosbagBackendClient(cfg) as client:
        client.configure_recording_profile(cfg, inventory)
        with patch.object(client, "_get_topic_tables", return_value=raw) as fetch:
            data = client.get_pose_gnss_imu_data(START, STOP)
        assert fetch.call_args.kwargs["params"]["topics"] == "/gnss_heck/nav_sat_fix"
        assert data.gnss_heck.nav_sat_fix.bag_timestamp_ns.tolist() == raw.gnss_heck.nav_sat_fix.bag_timestamp_ns.iloc[[0, 5, 10, 15, 19]].tolist()
        assert not hasattr(data.gnss_heck, "pose")


def test_headless_boris_route_uses_real_client_and_exporters_without_addons(tmp_path, recorded, without_addons):
    from src.core.web_analysis import run_web_analysis

    raw, _, _ = recorded
    gps = raw.gnss_heck.nav_sat_fix
    metadata = {BAG: {"storage_identifier": "sqlite3", "relative_file_paths": ["bag.db3"],
                      "topics_with_message_count": [{
                          "topic_metadata": {"name": "/gnss_heck/nav_sat_fix", "type": "sensor_msgs/msg/NavSatFix"},
                          "message_count": len(gps)}]}}
    payload = [metadata, {BAG: [START, STOP]}, {}, {}]
    cfg = config(tmp_path)
    cfg["paths"].pop("post_process_rosbag_dir")
    cfg["paths"]["preconditions_dir"] = str(tmp_path)
    (tmp_path / "preconditions.yaml").write_text("plots: {}\njobs: {}\n", encoding="utf-8")
    cfg.update(time_window={"bagfolder_name": "boris", "start_utc": START, "stop_utc": STOP},
               gnss={"mode": "positions", "sample_every": 1},
               aquisition={"fetch_gps_data": True}, jobs={}, plots={"plot_route_map": True})
    calls = []

    def request(method, url, **kwargs):
        calls.append(url)
        if url.endswith("/metadata"):
            return response(json.dumps(payload).encode())
        assert url.endswith("/download_topic_data"), url
        assert kwargs["params"]["bag_directory"] == BAG
        return response(zip_bytes({"gnss_heck.nav_sat_fix.parquet": gps.to_parquet(index=False)}))

    with patch("requests.Session.request", side_effect=request), RosbagBackendClient(cfg) as client:
        result = run_web_analysis(cfg, tmp_path / "output", client=client, work_dir=tmp_path)
    assert result.status == "succeeded", result.to_dict()
    manifest = json.loads((tmp_path / "output/manifest.json").read_text())
    assert any(item["path"].endswith("plot_route_map.html") for item in manifest["artifacts"])
    assert any(item["path"].endswith(".csv.gz") for item in manifest["artifacts"])
    assert any(url.endswith("/download_topic_data") for url in calls)
