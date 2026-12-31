"""Validate the selected work before creating a Session or downloading data."""
from datetime import datetime, timezone
import math
from pathlib import Path
import re
from urllib.parse import urlsplit

import yaml

from src.core.pipeline_result import OperationError
from src.core.workflow_contract import (
    ACQUISITIONS, JOBS, JOB_DEPENDENCIES, PLOT_DEPENDENCIES,
    enabled, operation_enabled, selected,
)


class ConfigError(OperationError):
    def __init__(self, message):
        super().__init__("invalid_config", message)


class UniqueSafeLoader(yaml.SafeLoader):
    """Silent duplicate-key overrides would make a job/config hard to review."""


def _mapping(loader, node):
    loader.flatten_mapping(node)
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node)
        try:
            duplicate = key in result
        except TypeError as error:
            raise ConfigError("YAML mapping keys must be scalar") from error
        if duplicate:
            # Do not echo values: configuration can contain secrets.
            raise ConfigError(f"Duplicate YAML key at line {key_node.start_mark.line + 1}")
        result[key] = loader.construct_object(value_node)
    return result


UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def read_yaml(path):
    try:
        value = yaml.load(Path(path).read_text(encoding="utf-8-sig"), Loader=UniqueSafeLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as error:
        # PyYAML exceptions include source lines; never print those secret values.
        raise ConfigError(f"Cannot read a valid YAML mapping: {Path(path).name}") from error
    if not isinstance(value, dict):
        raise ConfigError(f"YAML root must be a mapping: {Path(path).name}")
    return value


def _section(cfg, name, mandatory=False):
    if mandatory and name not in cfg:
        raise ConfigError(f"Missing configuration section: {name}")
    value = cfg.get(name, {})
    if not isinstance(value, dict):
        raise ConfigError(f"{name} must be a mapping")
    return value


def _text(section, key, prefix):
    if not isinstance(section.get(key), str) or not section[key].strip():
        raise ConfigError(f"{prefix}.{key} must be a non-empty string")


def _timestamp_ns(value, name):
    if not isinstance(value, str):
        raise ConfigError(f"{name} must be an ISO timestamp string with timezone")
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})", value)
    if not match:
        raise ConfigError(f"{name} must be an ISO timestamp with timezone and at most 9 fractional digits")
    try:
        # Python 3.10 cannot parse arbitrary fractional precision; keep ns as integers.
        stamp = datetime.fromisoformat(match[1] + match[3].replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError as error:
        raise ConfigError(f"Invalid ISO timestamp: {name}") from error
    delta = stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 10**9 + int((match[2] or "").ljust(9, "0"))


def _window(cfg, start, stop):
    time = _section(cfg, "time_window", mandatory=True)
    first = _timestamp_ns(time.get(start), f"time_window.{start}")
    last = _timestamp_ns(time.get(stop), f"time_window.{stop}")
    if first > last:
        raise ConfigError(f"time_window.{start} must not be after {stop}")


def _validate_backend(cfg):
    backend = _section(cfg, "backend", mandatory=True)
    _text(backend, "base_url", "backend")
    try:
        parsed = urlsplit(backend["base_url"])
    except ValueError as error:
        raise ConfigError("Invalid backend.base_url") from error
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment):
        raise ConfigError("backend.base_url must be HTTP(S) without URL credentials, query or fragment")
    try:
        parsed.port
    except ValueError as error:
        raise ConfigError("Invalid port in backend.base_url") from error
    http = _section(backend, "http")
    allowed_http = {"connect_timeout_s", "request_timeout_s", "metadata_timeout_s", "export_timeout_s"}
    if set(http) - allowed_http:
        raise ConfigError("Unknown backend.http setting")
    for key, value in http.items():
        try:
            valid = (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(float(value)) and value > 0)
        except OverflowError:
            valid = False
        if not valid:
            raise ConfigError(f"backend.http.{key} must be a finite positive number")


def _validate_operations(cfg):
    """Check both boolean flags and enabled/required option mappings."""
    for section, known in (("aquisition", ACQUISITIONS), ("jobs", JOBS), ("plots", PLOT_DEPENDENCIES)):
        for key, value in _section(cfg, section).items():
            if key not in known:
                raise ConfigError(f"Unknown operation: {section}.{key}")
            if isinstance(value, dict):
                allowed = {"enabled", "required"}
                if key == "download_camera_images_zip":
                    allowed |= {"items", "max_items"}
                if set(value) - allowed or type(value.get("enabled")) is not bool:
                    raise ConfigError(f"{section}.{key} requires enabled: true/false and known options")
                if type(value.get("required", True)) is not bool:
                    raise ConfigError(f"{section}.{key}.required must be true/false")
                for limit in ("items", "max_items"):
                    if limit in value and (type(value[limit]) is not int or value[limit] <= 0):
                        raise ConfigError(f"{section}.{key}.{limit} must be a positive integer")
            elif type(value) is not bool:
                raise ConfigError(f"{section}.{key} must be a boolean or enabled/required mapping")


def _validate_camera(cfg, allow_camera_selection):
    from src.core.camera_context import camera_options
    camera_active = (operation_enabled(cfg, "aquisition.fetch_camera_timestamps")
                     or operation_enabled(cfg, "plots.show_camera_viewer"))
    require_topics = camera_active and not allow_camera_selection and 'recording_profile' not in cfg
    camera = camera_options(cfg, require_topics=require_topics)
    if camera['detection']['enabled'] and not operation_enabled(cfg, 'plots.show_camera_viewer'):
        raise ConfigError('camera.detection requires plots.show_camera_viewer')
    if camera['lidar_overlay']:
        for dependency in ('aquisition.fetch_camera_timestamps', 'aquisition.fetch_lidar_timestamps', 'plots.show_camera_viewer'):
            if not operation_enabled(cfg, dependency):
                raise ConfigError(f'camera.lidar_overlay requires {dependency}')


def _validate_lidar(cfg, paths):
    lidar = _section(cfg, "lidar")
    from src.core.sensor_controls import LIDAR_TRANSPORT_LIMITS, lidar_transport_options, source_rate
    try:
        lidar_transport_options(cfg)
        source_rate(lidar.get('source_rate'))
    except OperationError as exc:
        raise ConfigError(str(exc)) from exc
    transport_keys = set(LIDAR_TRANSPORT_LIMITS) | {'playback_rate', 'adaptive_playback', 'source_rate'}
    list_options = {"point_topics", "robot_description_topics", "tf_static_topics"}
    if "urdf_path" in lidar or paths.get("urdf_path"):
        raise ConfigError("urdf_path was removed; use lidar.urdf_file with a client-local file")
    if set(lidar) - (list_options | {"target_frame", "urdf_file"} | transport_keys):
        raise ConfigError("Unknown lidar option")
    for key, value in lidar.items():
        if key in transport_keys:
            continue
        if key in list_options:
            if (not isinstance(value, list) or any(not isinstance(t, str) or not t.startswith("/")
                    or not t.strip() or "," in t for t in value) or len(value) != len(set(value))):
                raise ConfigError(f"lidar.{key} must be a list of unique absolute topic names")
        elif value is not None and (not isinstance(value, str) or not value.strip()):
            raise ConfigError(f"lidar.{key} must be null or nonempty text")
    if lidar.get("urdf_file"):
        from src.core.lidar_context import lidar_options
        try:
            lidar_options(cfg)
        except OperationError as exc:
            raise ConfigError(str(exc)) from exc


def _validate_workflow(cfg, paths):
    """Require only the windows and output paths used by selected operations."""
    for section, dependencies in (("jobs", JOB_DEPENDENCIES), ("plots", PLOT_DEPENDENCIES)):
        for name in selected(cfg, section):
            for dependency in dependencies.get(name, ()):
                if not operation_enabled(cfg, dependency):
                    raise ConfigError(f"{section}.{name} requires {dependency}")
    raw = set(selected(cfg, "aquisition")) - {"post_process_odom_data"}
    raw_jobs = set(selected(cfg, "jobs")) & {"download_sonar_laz_tiles", "download_lidar_laz_tiles", "download_camera_images_zip"}
    if raw or raw_jobs:
        _window(cfg, "start_utc", "stop_utc")
        _text(paths, "rosbag_dir", "paths")
    if operation_enabled(cfg, "aquisition.post_process_odom_data") or enabled(cfg.get("jobs", {}).get("download_kiss_local_map_laz_tiles")):
        _window(cfg, "post_start_utc", "post_stop_utc")
    extra_paths = {"download_sonar_laz_tiles": ("sonar_export_dir", "local_sonar_out_dir"),
                   "download_lidar_laz_tiles": ("lidar_export_dir", "local_lidar_out_dir"),
                   "download_kiss_local_map_laz_tiles": ("local_kiss_out_dir",)}
    for job in selected(cfg, "jobs"):
        for key in extra_paths.get(job, ()):
            _text(paths, key, "paths")
        if job in ("write_calculation_results_excel", "download_kiss_local_map_laz_tiles"):
            key = "bagfolder_name" if job.startswith("write") else "post_bagfolder_name"
            _text(cfg.get("time_window", {}), key, "time_window")


def _validate_preconditions(cfg, paths):
    # Keep the editable rule file, but never let missing/broken rules disable
    # validation. The built-in catalog above protects baseline dependencies too.
    from src.core.check_preconditions import load_preconditions, _eval_block
    pre = load_preconditions(paths["preconditions_dir"])
    for section, rules in pre.items():
        for name in selected(cfg, section):
            if name in rules:
                ok, _ = _eval_block(rules[name], cfg)
                if not ok:
                    raise ConfigError(f"Preconditions not met for {section}.{name}")


def validate_config(cfg, *, allow_camera_selection=False):
    """Check shape, known flags, static dependencies and operation-specific inputs.

    Bag/export directories still use the remote API contract. An optional URDF
    file is client-local and is uploaded as XML. Empty inactive postprocessing windows remain valid defaults.
    The existing CWD-relative path semantics remain until the packaging slice.
    """
    if not isinstance(cfg, dict):
        raise ConfigError("Config root must be a mapping")
    from src.core.recording_profiles import validate_selection
    try:
        validate_selection(cfg)
    except (ValueError, TypeError) as error:
        raise ConfigError(str(error)) from error
    _validate_backend(cfg)
    paths = _section(cfg, "paths", mandatory=True)
    from src.core.gnss_options import gnss_options, POSITION_PLOTS
    from src.core.workflow_contract import GPS_PLOTS
    gnss = gnss_options(cfg)
    if gnss['mode'] == 'positions':
        incompatible = set(selected(cfg, 'plots')) & (set(GPS_PLOTS) | {'plot_pose_w_over_anemometer_compass'}) - POSITION_PLOTS
        if incompatible:
            raise ConfigError('Reduced GNSS fetch does not supply these plots: '+', '.join(sorted(incompatible)))
    for key in ("cache_dir", "preconditions_dir"):
        _text(paths, key, "paths")
    _validate_operations(cfg)
    _section(cfg, "time_window")
    map_cfg = _section(cfg, "map")
    _validate_camera(cfg, allow_camera_selection)
    _validate_lidar(cfg, paths)
    _validate_workflow(cfg, paths)
    if map_cfg.get('mapbox_token') is not None and not isinstance(map_cfg['mapbox_token'], str):
        raise ConfigError('map.mapbox_token must be a string when supplied')
    _validate_preconditions(cfg, paths)
    return cfg
