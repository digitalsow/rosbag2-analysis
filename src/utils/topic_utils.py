from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import json
from src.core.metadata_cache import resolve_metadata_path


def set_topic_frame(root: SimpleNamespace, topic: str, frame: Any) -> None:
    """Assign a decoded topic table to its slash-separated namespace."""
    parts = [part for part in topic.strip("/").split("/") if part]
    current = root
    for part in parts[:-1]:
        if not hasattr(current, part):
            setattr(current, part, SimpleNamespace())
        current = getattr(current, part)
    setattr(current, parts[-1], frame)


def get_topics_for_bag_from_metadata(
    metadata_path: Path,
    rosbag_dir: str,
) -> List[str]:
    """
    Load metadata.json and extract topic names for a given rosbag directory.
    """

    # Metadata is data access, not a Tk dependency. Bad files must fail loudly
    # so an unavailable bag does not look like an empty, successful analysis.
    with resolve_metadata_path(metadata_path).open(encoding="utf-8") as stream:
        metadata = json.load(stream)
    if not isinstance(metadata, dict):
        raise ValueError("Metadata cache must be a mapping")

    bag = metadata.get(rosbag_dir)
    if not isinstance(bag, dict):
        return []

    twmc = bag.get("topics_with_message_count")
    if not isinstance(twmc, list):
        return []

    topics: List[str] = []

    for item in twmc:
        if not isinstance(item, dict):
            continue
        tm = item.get("topic_metadata")
        if not isinstance(tm, dict):
            continue
        name = tm.get("name")
        if isinstance(name, str):
            topics.append(name)

    return sorted(set(topics))
