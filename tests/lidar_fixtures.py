"""Small in-memory API 1.0 fixtures, unrelated to published example datasets."""
import numpy as np

STAMP = 1778584097728297199


def reference(topic="/lidar_front/points", stamp=STAMP, directory="/bags/run", split="run_0.mcap", ordinal=0):
    return dict(directory=directory, split=split, topic=topic, timestamp_ns=stamp,
                timestamp_ordinal=ordinal, storage_id="mcap", message_id=None)


def configuration(topics=("/lidar_front/points",), directory="/bags/run", revision="revision-a"):
    candidates = []
    for number, topic in enumerate(topics):
        matrix = np.eye(4)
        matrix[0, 3] = number + 1
        candidates.append(dict(topic=topic, ros_type="sensor_msgs/msg/PointCloud2", sensor_role="unknown",
            role_selection="unclassified_candidate", activity="active", frame_observations=[dict(
                frame_id=f"sensor_{number}", messages_in_window=3,
                first_reference=reference(topic, directory=directory),
                last_reference=reference(topic, stamp=STAMP+100, directory=directory),
                resolution=[dict(status="resolved", timestamp_ns=STAMP, source_frame=f"sensor_{number}",
                    target_frame="base_link", matrix=matrix.tolist(), chain=[])])]))
    return dict(schema_version="1.0", bag=dict(bag_id="bag-id", directory=directory,
                storage_id="mcap", source_signature=[]), revision=revision,
                requested_target_frame="base_link", time_range=dict(start_ns=STAMP, end_ns=STAMP+100),
                override=None, configuration_events=[], pointcloud_topics=candidates, availability={},
                warnings=[], conflicts=[], frame_observation_scope="analysis_window")
