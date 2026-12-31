"""Synchronous application pipeline with explicit outcomes and local preflight.

No HTTP or desktop modules are imported during configuration validation. The
client factory and optional UI/plot adapters make control flow testable without
real services. Job queues, manifests and deployment belong to later packages.
"""
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

from src.core.configuration import ConfigError, read_yaml, validate_config
from src.core.pipeline_result import (
    OperationCancelled, OperationError, PipelineResult, StepResult, StepValue, execute_step, require_data,
)
from src.core.workflow_contract import (
    JOB_DEPENDENCIES, PLOT_DEPENDENCIES,
    enabled, required, selected,
)
from src.core.observability import run_entry, current_run, RunContext
from src.core.metadata_cache import client_metadata_path


def _client_factory(cfg):
    from src.core.rosbag_backend_client import RosbagBackendClient
    return RosbagBackendClient(cfg)


def _ui_helper(**kwargs):
    from src.user_interface.config_ui_tk import open_config_helper
    return open_config_helper(**kwargs)


def _plot_runner(*args):
    import matplotlib.pyplot as plt
    if getattr(args[1], 'recording_profile', None) and args[1].recording_profile['plot_adapter'] == 'model_ship':
        from addons.local_model_ship.plotting import run_plots
    else:
        from src.core.run_plots import run_plots
    plt.ion()
    return run_plots(*args)


def _path(value, path):
    for part in path.split("."):
        value = getattr(value, part, None)
        if value is None:
            break
    if getattr(value, 'attrs', {}).get('position_error'):
        raise OperationError('no_valid_position', value.attrs['position_error'])
    return require_data(value, path)


def _check_plot_inputs(name, extracted, vectors):
    """Check the selected consumer's data, not merely its acquisition flag."""
    source = {
        "plot_gps_pose_over_time": "pose", "plot_nav_sat_fix_over_time": "nav_sat_fix",
        "plot_twist_over_time": "twist", "plot_imu_over_time": "imu",
        "plot_imu_raw_over_time": "imu_raw", "plot_magnetic_field_over_time": "magnetic_field",
        "plot_barometric_pressure_over_time": "barometric_pressure",
        "plot_filter_status_over_time": "filter_status", "plot_temperature_over_time": "temperature",
        "plot_route_map": "nav_sat_fix", "plot_route_map_all_odom": "nav_sat_fix",
    }
    if name in source:
        _path(extracted, "gps_data.gnss_heck." + source[name])
    elif name == "plot_gps_pose_over_time_bug_vs_heck":
        _path(extracted, "gps_data.gnss_heck.pose")
        _path(extracted, "gps_data.gnss_bug.pose")
    elif name == "plot_imu_and_imu_raw_over_time":
        _path(extracted, "gps_data.gnss_heck.imu")
        _path(extracted, "gps_data.gnss_heck.imu_raw")
    elif name.startswith("plot_gnss_"):
        prefix = "velocities" if "velocity" in name else "accelerations"
        _path(vectors, prefix + "_nav_sat_fix")
        _path(vectors, prefix + "_timestamps_nav_sat_fix")
    elif "motor" in name:
        if getattr(getattr(extracted, 'motors_data', None), 'model', None) is not None:
            if name == 'plot_motor_over_time_powerconsumption':
                raise OperationError('missing_data', 'The model recording has no measured power-consumption source')
            # A-SWARM pod telemetry and measured servo feedback can be
            # present without any PX4 actuator commands.
            _path(extracted, 'motors_data.model')
        else:
            _path(extracted, "motors_data.antrieb.istwerte")
    elif name == "plot_anemometer_data_over_time":
        _path(extracted, "anemometer_data.hd52_3d.data")
    elif name == "plot_pose_w_over_anemometer_compass":
        _path(extracted, "gps_data.gnss_heck.pose")
        _path(extracted, "anemometer_data.hd52_3d.data")
    elif name == "show_camera_viewer":
        _path(extracted, "image_timestamps")
    elif name == "show_lidar_viewer":
        _path(extracted, "pointcloud_timestamps")
    if name == "plot_route_map_all_odom":
        _path(extracted, "post_process_odom_data.gps.filtered_heck")
        _path(extracted, "post_process_odom_data.kiss.odometry")


def _execute(cfg, client, result, plot_runner, *, private_workbook=False):
    from src.core.run_aquisition import AcquisitionRunner
    from src.core.run_jobs import run_jobs, save_calculation_results
    from src.utils.topic_utils import get_topics_for_bag_from_metadata

    def metadata():
        client.load_or_fetch_time_ranges()
        if cfg.get("paths", {}).get("rosbag_dir"):
            topics = get_topics_for_bag_from_metadata(
                client_metadata_path(client, cfg['paths']['cache_dir']), cfg["paths"]["rosbag_dir"])
            raw = set(selected(cfg, "aquisition")) - {"post_process_odom_data"}
            raw_jobs = set(selected(cfg, "jobs")) & {
                "download_sonar_laz_tiles", "download_lidar_laz_tiles", "download_camera_images_zip"}
            if not topics and (raw or raw_jobs):
                raise OperationError("missing_metadata", "Selected bag has no usable topic metadata")
            return topics
        return []

    meta = execute_step(result, "metadata.refresh", metadata)
    topics = meta.value or []
    prerequisites = ("metadata.refresh",)
    if 'recording_profile' in cfg:
        def profile():
            import json
            inventory = json.loads(client_metadata_path(client, cfg['paths']['cache_dir']).read_text(encoding='utf-8'))
            post = json.loads(client_metadata_path(client, cfg['paths']['cache_dir'], 'post_process_metadata.json').read_text(encoding='utf-8'))
            details = client.configure_recording_profile(cfg, inventory.get(cfg['paths']['rosbag_dir'], {}),
                post.get(cfg['paths']['post_process_rosbag_dir'], {}) if cfg['paths'].get('post_process_rosbag_dir') else None)
            return StepValue(quality={'recording_profile': details})
        execute_step(result, 'profile.resolve', profile, dependencies=prerequisites)
        prerequisites += ('profile.resolve',)
    run_jobs(cfg, client, result, prerequisites, private_workbook=private_workbook)
    acquisition = AcquisitionRunner(cfg, client, result.extracted_data, topics)
    acquisition.run(result, prerequisites)

    acquisition_steps = tuple("aquisition." + name for name in selected(cfg, "aquisition"))
    if acquisition_steps:
        def store_extracted_data():
            from src.core.data_store import save_extracted_data
            path = save_extracted_data(cfg, result.extracted_data)
            return StepValue(artifacts={"extracted_data_store": str(path)})
        execute_step(result, "data_store.save", store_extracted_data,
                     required=False, dependencies=acquisition_steps)

    if enabled(cfg.get("aquisition", {}).get("fetch_gps_data", False)):
        def calculate():
            from src.core.calculations import run_gps_calculations
            run_gps_calculations(result.scalars, result.vectors, result.extracted_data.gps_data)
            quality = result.vectors.quality
            partial = bool(quality["missing_metrics"] or quality["partial_coverage"])
            return StepValue(quality=quality, partial=partial)
        execute_step(result, "calculations.gps", calculate,
                     required=required(cfg["aquisition"]["fetch_gps_data"]),
                     dependencies=("aquisition.fetch_gps_data",))

    job = cfg.get("jobs", {}).get("write_calculation_results_excel", False)
    if enabled(job):
        execute_step(result, "jobs.write_calculation_results_excel",
                     lambda: StepValue(artifacts=save_calculation_results(cfg, result.scalars, private_workbook=private_workbook)),
                     required=required(job), dependencies=JOB_DEPENDENCIES["write_calculation_results_excel"])

    for name in selected(cfg, "plots"):
        def render(name=name):
            _check_plot_inputs(name, result.extracted_data, result.vectors)
            # Existing renderers receive a bool-only, single-plot configuration.
            # One plot failure does not prevent independent plots from being run.
            plot_cfg = deepcopy(cfg)
            plot_cfg["plots"] = {key: key == name for key in PLOT_DEPENDENCIES}
            return plot_runner(plot_cfg, client, result.extracted_data, result.vectors, topics)
        dependencies = PLOT_DEPENDENCIES[name]
        if name == 'show_camera_viewer' and cfg.get('camera', {}).get('lidar_overlay', False):
            dependencies += ('aquisition.fetch_lidar_timestamps',)
        execute_step(result, "plots." + name, render,
                     required=required(cfg["plots"][name]), dependencies=dependencies)


@run_entry
def run_pipeline(cfg, client=None, args=None, *, client_factory=None, ui_helper=None, plot_runner=None,
                 private_workbook=False):
    """Return a PipelineResult; never wait for stdin or hide a selected failure.

    Supplied clients remain caller-owned. Clients created here are always closed.
    After a UI edit the final config is revalidated and a new client is built,
    including when URL or cache paths changed; no bootstrap client is reused.
    """
    result = PipelineResult()
    args = args or SimpleNamespace(ui=False, config=None)
    factory = client_factory or _client_factory
    cfg = deepcopy(cfg)
    if isinstance(getattr(client, 'run_context', None), RunContext):
        client.run_context = current_run()
    # The UI exists to choose camera topics. Only this initial bootstrap may
    # defer that choice; the saved configuration is validated strictly below.
    initial = execute_step(result, "configuration.initial", lambda: validate_config(cfg, allow_camera_selection=args.ui))
    if initial.status != "succeeded":
        return result
    try:
        if args.ui:
            if not getattr(args, "config", None):
                raise ConfigError("UI configuration requires an explicit config file")
            def edit():
                with nullcontext(client) if client is not None else factory(cfg) as bootstrap:
                    bootstrap.load_or_fetch_time_ranges()
                accepted = (ui_helper or _ui_helper)(
                    config_path=args.config, cache_dir=cfg["paths"]["cache_dir"],
                    preconditions_dir=cfg["paths"]["preconditions_dir"])
                if accepted is not True:
                    raise OperationCancelled("Configuration dialog cancelled; processing was not started")
                return validate_config(read_yaml(args.config))
            final = execute_step(result, "configuration.ui", edit)
            if final.status != "succeeded":
                return result
            cfg = final.value
            client = None
        # Constructor/import/context failures are visible too, rather than
        # escaping the result model and leaving a misleading empty success.
        with nullcontext(client) if client is not None else factory(cfg) as active:
            _execute(cfg, active, result, plot_runner or _plot_runner, private_workbook=private_workbook)
    except (KeyboardInterrupt, OperationCancelled):
        result.cancelled = True
    except Exception as error:
        result.steps.append(StepResult("pipeline.setup", "failed", True,
                                       getattr(error, "code", "execution_error"), str(error)))
    return result
